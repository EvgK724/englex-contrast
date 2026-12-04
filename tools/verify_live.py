"""Verify the actual Pages deployment against the catalog produced by its build."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import PurePosixPath
import re
import time
from urllib.error import URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen


class DocumentBase(HTMLParser):
    def __init__(self):
        super().__init__()
        self.href = None

    def handle_starttag(self, tag, attrs):
        if tag == "base":
            self.href = dict(attrs).get("href")


def read(url):
    req = Request(url, headers={"Cache-Control": "no-cache", "User-Agent": "english-contrast-release-check"})
    with urlopen(req, timeout=25) as res:
        if res.status != 200:
            raise ValueError(f"Unexpected HTTP {res.status} at {url}")
        return res.read()


def verify(url, version, expected_hash):
    root = url.rstrip("/") + "/"
    html = read(root)
    base = DocumentBase()
    base.feed(html.decode())
    path = f"./_releases/{version}/"
    if base.href != path:
        raise ValueError("The entrance currently points to another release")
    release = urljoin(root, path)
    catalog_bytes = read(urljoin(release, "catalog.json"))
    if sha256(catalog_bytes).hexdigest() != expected_hash:
        raise ValueError("The published catalog differs from the build")
    worker = read(urljoin(root, "sw.js"))
    manifest = json.loads(read(urljoin(root, "manifest.webmanifest")))
    if expected_hash.encode() not in worker or version.encode() not in worker or not manifest["icons"]:
        raise ValueError("The stable worker or manifest does not match the build")
    catalog = json.loads(catalog_bytes)
    files = catalog["files"]
    if sha256(html).hexdigest() != files["index.html"]["sha256"]:
        raise ValueError("The public entry HTML differs from the release index")
    recordings = [name for name in files if name.startswith("audio/") and name.endswith(".mp3")]
    if catalog["version"] != version or not recordings or len(recordings) != catalog["expectedClips"]:
        raise ValueError("Release has incomplete audio coverage")

    def verify_file(item):
        name, expected = item
        if ".." in PurePosixPath(name).parts or not re.fullmatch(r"[a-zA-Z0-9_./-]+", name) or name.startswith("/"):
            raise ValueError(f"Unexpected asset path {name!r}")
        body = read(urljoin(release, name))
        if len(body) != expected["bytes"] or sha256(body).hexdigest() != expected["sha256"]:
            raise ValueError(f"The public asset differs: {name}")

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(verify_file, files.items()))
    return f"{root} verified release {version}, {len(files)} assets including {len(recordings)} Ryan MP3s."


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("version")
    parser.add_argument("catalog_hash")
    args = parser.parse_args()
    for attempt in range(6):
        try:
            print(verify(args.url, args.version, args.catalog_hash))
            break
        except (ValueError, KeyError, OSError, URLError) as ex:
            if attempt == 5:
                parser.exit(1, str(ex) + "\n")
            print(f"Waiting for Pages ({ex})", flush=True)
            time.sleep(10)
