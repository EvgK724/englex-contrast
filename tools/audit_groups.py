"""Audit the curated groups against temporary copies of the published Englex Pocket files.

Usage: python3 tools/audit_groups.py /tmp/pocket/dictionary.json /tmp/pocket/examples.json
Both input files can be downloaded from the URLs in SOURCES below.
"""
import argparse
import hashlib
import json
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POCKET_COMMIT = "86e113311d5f008b907b5af9820b5ead968c2c6e"
PAGES = "https://evgk724.github.io/Englex-Pocket/"
SOURCES = {
    "dictionary.json": "ea7dafb2c3adce1939d75d80ab7d1dd3d4e45df9e04b1456695e2ec0972b5496",
    "examples.json": "d1748387ac4060b0c7cf9acb2cdfb4087db65b59a0be6750f86d978bc1b5c77e",
}
LEVELS = {"A1", "A2", "B1", "B2", "C1", "C2"}
# Matching the spelling alone would accept these two distinct Pocket senses if swapped.
REVIEWED_SENSES = {
    ("transform-turn-into-convert", "turn into"): "2b478c80d9df1bde33a7",
    ("refuse-decline-deny", "decline"): "17136e7d8015e601fa2d",
    ("decrease-decline", "decline"): "d64b89411ab1b4d3a9bc",
}


def source(path, filename):
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != SOURCES[filename]:
        pinned = f"https://raw.githubusercontent.com/EvgK724/Englex-Pocket/{POCKET_COMMIT}/dist/{filename}"
        raise ValueError(f"Unexpected SHA-256 for {path}. Use the reviewed revision at {pinned}")
    return json.loads(raw)


def normalized(text):
    """Ignore case, punctuation, and whitespace when comparing whole examples."""
    text = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    return tuple(re.findall(r"[^\W_]+", text))


def require_text(record, keys, where):
    for key in keys:
        if not isinstance(record.get(key), str) or not record[key].strip():
            raise ValueError(f"{where}: missing text in {key}")


def audit(groups, cards, examples):
    by_id = {card["id"]: card for card in cards}
    original = {
        key: {normalized(example[key]) for example in examples.values()}
        for key in ("en", "ru")
    }
    seen_examples = {"en": set(), "ru": set()}
    group_ids = set()
    word_ids = set()
    if not isinstance(groups, list) or not groups:
        raise ValueError("Expected a non-empty array of groups")
    for group in groups:
        require_text(group, ("id", "level", "title", "decision", "caveat"), "group")
        gid = group["id"]
        if gid in group_ids or group["level"] not in LEVELS:
            raise ValueError(f"{gid}: duplicate group or unsupported level")
        group_ids.add(gid)
        if not isinstance(group.get("words"), list) or len(group["words"]) < 2:
            raise ValueError(f"{gid}: a comparison needs at least two entries")
        for word in group["words"]:
            require_text(word, ("id", "en", "ru", "usage", "example", "translation"), gid)
            wid = word["id"]
            if wid in word_ids:
                raise ValueError(f"{gid}: repeated Pocket ID {wid}")
            card = by_id.get(wid)
            if not card or normalized(card["word"]) != normalized(word["en"]):
                raise ValueError(f"{gid}: {word['en']} does not match Pocket ID {wid}")
            expected = REVIEWED_SENSES.get((gid, word["en"].casefold()))
            if expected is not None and wid != expected:
                raise ValueError(f"{gid}: the reviewed sense of {word['en']} uses Pocket ID {expected}")
            word_ids.add(wid)
            for field, language in (("example", "en"), ("translation", "ru")):
                sentence = normalized(word[field])
                if not sentence or sentence in original[language] or sentence in seen_examples[language]:
                    raise ValueError(f"{gid}/{word['en']}: empty or duplicated {field}")
                seen_examples[language].add(sentence)
    return len(groups), len(word_ids)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dictionary", type=Path)
    parser.add_argument("examples", type=Path)
    parser.add_argument("--groups", type=Path, default=ROOT / "data/groups.json")
    args = parser.parse_args()
    try:
        dictionary = source(args.dictionary, "dictionary.json")
        examples = source(args.examples, "examples.json")["examples"]
        groups = json.loads(args.groups.read_text(encoding="utf-8"))
        group_count, word_count = audit(groups, dictionary["cards"], examples)
    except (ValueError, KeyError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"{group_count} groups, {word_count} Pocket IDs, {word_count} distinct bilingual examples")
    print(f"Reviewed against {len(dictionary['cards'])} entries and {len(examples)} examples at Pocket {POCKET_COMMIT}")
    for filename, sha in SOURCES.items():
        print(f"{PAGES}{filename}  sha256={sha}")


if __name__ == "__main__":
    main()
