"""Generate each English word and example, or verify the existing Ryan MP3s offline."""
import argparse
import array
import asyncio
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
VERSION = "7.3.1"
PROFILE = {
    "schema": 1,
    "provider": "Microsoft Edge TTS",
    "engine": f"edge-tts/{VERSION}",
    "voice": "en-GB-RyanNeural",
    "rate": "-5%",
    "pitch": "+0Hz",
    "volume": "+0%",
}


def expected_clips(root):
    groups = json.loads((root / "data/groups.json").read_text(encoding="utf-8"))
    if not isinstance(groups, list) or not groups:
        raise ValueError("Expected a nonempty group list in data/groups.json")
    clips = {}
    seen = set()
    for group in groups:
        key = group["id"]
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", key) or key in seen:
            raise ValueError(f"Invalid or duplicate group ID: {key}")
        seen.add(key)
        if not isinstance(group["words"], list) or not group["words"]:
            raise ValueError(f"Empty word group: {key}")
        for index, word in enumerate(group["words"]):
            for field, suffix in (("en", "word"), ("example", "example")):
                text = word[field]
                if not isinstance(text, str) or not text.strip():
                    raise ValueError(f"Missing text in {key}/{index}/{field}")
                clips[f"{key}-{index}-{suffix}.mp3"] = text
    return clips


def recording_plan(root, *, write=False):
    """Validate or regenerate the input for synthesis. No audio or network is needed."""
    clips = expected_clips(root)
    path = root / "data/ryan-plan.json"
    plan = {**PROFILE, "kind": "synthesis-plan", "directory": "audio",
            "clips": dict(sorted(clips.items()))}
    if write:
        save_json(path, plan)
    elif not path.is_file() or json.loads(path.read_text(encoding="utf-8")) != plan:
        raise ValueError("Missing or stale data/ryan-plan.json. "
                         "Regenerate it with python tools/ryan_audio.py --write-plan")
    return clips


def inspect_mp3(path):
    """Require the actual mono MP3 stream that Edge emits, and decode it to the end."""
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,channels,sample_rate",
         "-of", "json", str(path)], capture_output=True, check=True, timeout=30)
    streams = json.loads(probe.stdout)["streams"]
    if (len(streams) != 1 or streams[0].get("codec_name") != "mp3"
            or streams[0].get("channels") != 1 or streams[0].get("sample_rate") != "24000"):
        raise ValueError(f"Expected a mono 24 kHz MP3: {path.name}")
    pcm = subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(path),
         "-map", "0:a:0", "-f", "s16le", "-ac", "1", "-ar", "24000", "-"],
        capture_output=True, check=True, timeout=30)
    samples = array.array("h", pcm.stdout)
    if sys.byteorder == "big":
        samples.byteswap()
    if len(samples) < 2400 or max(map(abs, samples), default=0) < 128:
        raise ValueError(f"Silent or empty recording: {path.name}")
    return round(len(samples) / 24000, 3)


def matches(path, text, record):
    if not isinstance(record, dict) or record.get("text") != text or not path.is_file():
        return False
    if hashlib.sha256(path.read_bytes()).hexdigest() != record.get("sha256"):
        return False
    try:
        return inspect_mp3(path) == record.get("duration")
    except (ValueError, subprocess.SubprocessError):
        return False


def save_json(path, value):
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     prefix=".manifest-", delete=False) as saved:
        try:
            json.dump(value, saved, ensure_ascii=False, indent=2)
            saved.write("\n")
            saved.flush()
            os.fsync(saved.fileno())
        except BaseException:
            Path(saved.name).unlink(missing_ok=True)
            raise
    os.replace(saved.name, path)


def save_manifest(path, records):
    save_json(path, {**PROFILE, "clips": dict(sorted(records.items()))})


async def synthesize(pending, audio, records, checkpoint):
    import aiohttp
    import edge_tts

    if edge_tts.__version__ != VERSION:
        raise ValueError(f"Install tools/requirements-audio.txt (edge-tts {VERSION})")
    proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
    semaphore = asyncio.Semaphore(4)

    async def one(name, text, stage):
        async with semaphore:
            temp = stage / name
            for attempt in range(3):
                try:
                    voice = edge_tts.Communicate(
                        text, PROFILE["voice"], rate=PROFILE["rate"], pitch=PROFILE["pitch"],
                        volume=PROFILE["volume"], proxy=proxy, connect_timeout=15, receive_timeout=45)
                    await voice.save(str(temp))
                    duration = await asyncio.to_thread(inspect_mp3, temp)
                    break
                except Exception as error:
                    status = getattr(error, "status", None)
                    if status in (401, 403) or attempt == 2:
                        # Some client errors contain a signed WebSocket URL. Keep it out of logs.
                        detail = f"HTTP {status}" if status else type(error).__name__
                        raise RuntimeError(f"Ryan generation failed for {name} ({detail})") from None
                    if isinstance(error, aiohttp.ClientConnectorError) and error.os_error:
                        print(f"Ryan connection failed for {name}, retrying", flush=True)
                    await asyncio.sleep(2 ** (attempt + 1))
            sha = hashlib.sha256(temp.read_bytes()).hexdigest()
            temp.replace(audio / name)
            records[name] = {"text": text, "sha256": sha, "duration": duration}
            save_manifest(checkpoint, records)
            print(f"Verified {name} ({duration:.3f}s)", flush=True)

    with tempfile.TemporaryDirectory(prefix=".ryan-", dir=audio) as folder:
        tasks = [asyncio.create_task(one(name, text, Path(folder))) for name, text in pending]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


def run(root, check=False):
    clips = recording_plan(root)
    audio = root / "audio"
    if not check:
        audio.mkdir(exist_ok=True)
    if not audio.is_dir():
        raise ValueError(f"Missing audio directory ({len(clips)} recordings required)")
    directory = os.open(audio, os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_SH if check else fcntl.LOCK_EX)
        manifest = audio / "manifest.json"
        saved = json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else {}
        profile_ok = all(saved.get(key) == value for key, value in PROFILE.items())
        records = saved.get("clips", {}) if profile_ok else {}
        if not isinstance(records, dict):
            raise ValueError("Invalid audio manifest records")
        verified = {name: records[name] for name, text in clips.items()
                    if matches(audio / name, text, records.get(name))}
        pending = [(name, text) for name, text in clips.items() if name not in verified]
        if check:
            if pending or set(records) != set(clips):
                missing = ", ".join(name for name, _ in pending[:5])
                raise ValueError(f"Audio coverage {len(verified)}/{len(clips)}. "
                                 f"Missing or stale: {missing or 'manifest entries'}")
        elif pending:
            asyncio.run(synthesize(pending, audio, verified, manifest))
        elif set(verified) != set(records):
            save_manifest(manifest, verified)
    finally:
        os.close(directory)
    print(f"Verified {len(clips)} Ryan recordings for {len(clips) // 2} words and examples.")
    return clips


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify every clip without network access")
    mode.add_argument("--write-plan", action="store_true",
                      help="regenerate data/ryan-plan.json from the catalog and voice profile")
    mode.add_argument("--check-plan", action="store_true",
                      help="verify data/ryan-plan.json without recordings or network access")
    parser.add_argument("--root", type=Path, default=ROOT, help="application root")
    args = parser.parse_args()
    try:
        if args.write_plan or args.check_plan:
            clips = recording_plan(args.root, write=args.write_plan)
            action = "Wrote" if args.write_plan else "Verified"
            print(f"{action} data/ryan-plan.json: {len(clips)} planned recordings.")
        else:
            run(args.root, args.check)
    except (ValueError, RuntimeError, KeyError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")
