"""Build a self-contained GitHub Pages release in dist/."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile

import ryan_audio

ROOT = Path(__file__).resolve().parents[1]
SHELL = ("index.html", "styles.css", "app.js", "offline.js", "data/groups.json",
         "manifest.webmanifest", "assets/paths.webp", "assets/apple-touch-icon.png",
         "assets/icon-192.png", "assets/icon-512.png")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":")) + "\n").encode()


def build(root, preview_without_audio=False):
    # Production validates the synthesis plan, provenance and decoded MP3s before staging.
    clips = (ryan_audio.expected_clips(root) if preview_without_audio
             else ryan_audio.run(root, check=True))
    assets = {name: (root / name).read_bytes() for name in SHELL}
    if not preview_without_audio:
        audio_manifest = (root / "audio/manifest.json").read_bytes()
        provenance = json.loads(audio_manifest)
        if provenance["voice"] != "en-GB-RyanNeural" or set(provenance["clips"]) != set(clips):
            raise ValueError("Ryan manifest does not cover this catalog")
        for filename, text in clips.items():
            data = (root / "audio" / filename).read_bytes()
            entry = provenance["clips"][filename]
            if (not data or entry["text"] != text or entry["sha256"] != digest(data)
                    or entry["duration"] <= 0):
                raise ValueError(f"Unverified Ryan clip: {filename}")
            assets["audio/" + filename] = data
        assets["audio/manifest.json"] = audio_manifest

    worker = (root / "sw.js").read_bytes()
    inputs = {name: digest(data) for name, data in assets.items()}
    inputs["sw.js"] = digest(worker)
    inputs["tools/build.py"] = digest(Path(__file__).read_bytes())
    version = digest(encode(inputs))[:20]
    path = f"_releases/{version}/"
    index, count = re.subn(r"(<head(?:\s[^>]*)?>)", rf'\1<base href="./{path}">',
                           assets["index.html"].decode(), count=1, flags=re.I)
    if count != 1:
        raise ValueError("The application needs a head element")
    if len(re.findall(r"<base\b", index, flags=re.I)) != 1:
        raise ValueError("Unexpected base element")
    assets["index.html"] = index.encode()
    manifest = json.loads(assets["manifest.webmanifest"])
    # Omit id so browsers derive it from start_url (relative id resolves at the origin root).
    pinned_manifest = dict(manifest, scope="../../", start_url="../../")
    assets["manifest.webmanifest"] = encode(pinned_manifest)
    for icon in manifest["icons"]:
        icon["src"] = path + icon["src"]
    catalog = encode({"version": version, "expectedClips": len(clips),
                      "files": {k: {"bytes": len(v), "sha256": digest(v)}
                                for k, v in assets.items()}})
    worker = worker.replace(b"__RELEASE_ID__", version.encode()).replace(
        b"__CATALOG_HASH__", digest(catalog).encode())
    dest = root / "dist"
    if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
        raise ValueError("dist must be a directory")
    with tempfile.TemporaryDirectory(prefix=".englex-build-", dir=root) as temp:
        previous = Path(temp) / "previous"
        stage = Path(temp) / "stage"
        release = stage / path
        release.mkdir(parents=True)
        for name, data in assets.items():
            target = release / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        (release / "catalog.json").write_bytes(catalog)
        (stage / "index.html").write_bytes(assets["index.html"])
        (stage / "manifest.webmanifest").write_bytes(encode(manifest))
        (stage / "sw.js").write_bytes(worker)
        (stage / ".nojekyll").touch()
        if dest.exists():
            dest.rename(previous)
        try:
            stage.rename(dest)
        except OSError:
            if previous.exists():
                previous.rename(dest)
            raise
    print(f"Built {version}, {0 if preview_without_audio else len(clips)}/{len(clips)} Ryan clips")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview-without-audio", action="store_true",
                        help="Create a development preview with no audio and an incomplete offline status")
    args = parser.parse_args()
    build(ROOT, args.preview_without_audio)
