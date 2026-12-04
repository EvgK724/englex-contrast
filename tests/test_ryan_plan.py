import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import build
import ryan_audio


class RyanPlanTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "data").mkdir()
        self.groups = [{"id": "decrease-decline", "words": [
            {"en": "decrease", "example": "They decreased the price."},
            {"en": "decline", "example": "She declined the offer."},
        ]}]
        self.save_groups()
        self.clips = ryan_audio.recording_plan(self.root, write=True)
        self.plan = self.root / "data/ryan-plan.json"

    def save_groups(self):
        (self.root / "data/groups.json").write_text(json.dumps(self.groups), encoding="utf-8")

    def test_plan_contains_profile_filenames_and_exact_text_and_is_reproducible(self):
        original = self.plan.read_bytes()
        ryan_audio.recording_plan(self.root, write=True)
        self.assertEqual(self.plan.read_bytes(), original)
        self.assertEqual(json.loads(original), {
            **ryan_audio.PROFILE, "kind": "synthesis-plan", "directory": "audio", "clips": {
                "decrease-decline-0-word.mp3": "decrease",
                "decrease-decline-0-example.mp3": "They decreased the price.",
                "decrease-decline-1-word.mp3": "decline",
                "decrease-decline-1-example.mp3": "She declined the offer.",
            }})
        self.assertEqual(ryan_audio.recording_plan(self.root), self.clips)

    def test_missing_or_stale_plan_stops_synthesis_and_production_before_staging(self):
        self.plan.unlink()
        with patch.object(ryan_audio, "synthesize") as synth:
            for cause in ("missing", "text", "profile", "file name"):
                with self.subTest(cause=cause):
                    if cause != "missing":
                        ryan_audio.recording_plan(self.root, write=True)
                        plan = json.loads(self.plan.read_bytes())
                        name = "decrease-decline-0-word.mp3"
                        if cause == "text":
                            plan["clips"][name] += "!"
                        elif cause == "profile":
                            plan["rate"] = "+0%"
                        else:
                            plan["clips"]["wrong.mp3"] = plan["clips"].pop(name)
                        self.plan.write_text(json.dumps(plan), encoding="utf-8")
                    for operation in (ryan_audio.run, build.build):
                        with self.assertRaisesRegex(ValueError, "data/ryan-plan.json"):
                            operation(self.root)
                    self.assertFalse((self.root / "audio").exists())
                    self.assertFalse((self.root / "dist").exists())
            synth.assert_not_called()

    def test_only_the_changed_spoken_field_is_queued_after_regeneration(self):
        audio = self.root / "audio"
        audio.mkdir()
        records = {}
        for name, text in self.clips.items():
            fixture = name.encode()
            (audio / name).write_bytes(fixture)
            records[name] = {"text": text, "sha256": hashlib.sha256(fixture).hexdigest(),
                             "duration": 0.75}
        ryan_audio.save_manifest(audio / "manifest.json", records)
        word = self.groups[0]["words"][1]
        for field, suffix in (("en", "word"), ("example", "example")):
            with self.subTest(field=field):
                old = word[field]
                word[field] = old + "!"
                self.save_groups()
                with self.assertRaisesRegex(ValueError, "data/ryan-plan.json"):
                    ryan_audio.recording_plan(self.root)
                ryan_audio.recording_plan(self.root, write=True)
                with patch.object(ryan_audio, "inspect_mp3", return_value=0.75), \
                        patch.object(ryan_audio, "synthesize", side_effect=RuntimeError("queue inspected")) as synth:
                    with self.assertRaisesRegex(RuntimeError, "queue inspected"):
                        ryan_audio.run(self.root)
                name = f"decrease-decline-1-{suffix}.mp3"
                pending, _, retained, _ = synth.await_args.args
                self.assertEqual(pending, [(name, word[field])])
                self.assertEqual(set(retained), records.keys() - {name})
                word[field] = old


if __name__ == "__main__":
    unittest.main()
