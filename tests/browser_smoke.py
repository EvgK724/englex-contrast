"""Run against a served Pages build (requires Python Playwright and Chromium or WebKit)."""

import argparse
import re
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


LAYOUT = """() => {
  const root = document.scrollingElement;
  root.scrollLeft = 999;
  const pan = root.scrollLeft;
  root.scrollLeft = 0;
  const range = document.createRange();
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const parent = node.parentElement;
    if (!node.data.trim() || parent.closest('script, style, svg, [hidden], [aria-hidden="true"]')) continue;
    const accessibleLabel = parent.closest('.sr, .skip-link');
    if (accessibleLabel && getComputedStyle(accessibleLabel).clipPath !== 'none') continue;
    range.selectNodeContents(node);
    for (const rect of range.getClientRects()) {
      if (rect.width && (rect.right > root.clientWidth + 1 || rect.left < -1)) {
        return {outside: node.data.trim(), left: rect.left, right: rect.right};
      }
    }
  }
  return {pan, width: root.clientWidth, scrollWidth: Math.max(root.scrollWidth, document.body.scrollWidth)};
}"""

OBSERVE_PLAY = """(() => {
  const original = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function (...args) {
    window.lastPlayedAudio = this;
    return original.apply(this, args);
  };
})();"""


def layout(page, width):
    geometry = page.evaluate(LAYOUT)
    assert geometry == {"pan": 0, "width": width, "scrollWidth": width}, geometry


RECOMMENDATIONS = ("decrease-decline", "rebuild-restore", "transform-turn-into-convert")


def open_group(page, group, section="#groups"):
    link = page.locator(f'{section} a[data-group="{group["id"]}"]')
    expect(link).to_have_attribute("href", re.compile(r"#group/" + re.escape(group["id"]) + "$"))
    destination = link.evaluate("link => link.href")
    link.click()
    expect(page).to_have_url(destination)
    expect(page.locator("#detail h1")).to_have_text(group["title"])
    expect(page.locator("#detail [data-word]")).to_have_count(len(group["words"]))


def recommendations(page, groups):
    heading = page.get_by_role("heading", name="Рекомендуемые", exact=True)
    expect(heading).to_be_visible()
    links = page.locator("#recommended-groups a[data-group]")
    ids = links.evaluate_all("items => items.map(link => link.dataset.group)")
    assert ids[:len(RECOMMENDATIONS)] == list(RECOMMENDATIONS), ids
    by_id = {group["id"]: group for group in groups}
    rebuilt = re.compile(r"\brebuilt\b", re.IGNORECASE)
    expect(links.filter(has_text=rebuilt)).to_have_count(1)

    for group_id in RECOMMENDATIONS:
        group = by_id[group_id]
        open_group(page, group, "#recommended-groups")
        if group_id == "transform-turn-into-convert":
            expect(page.locator("#detail [data-word] h2")).to_have_text(["turn into", "transform", "convert"])
        for index, word in enumerate(group["words"]):
            card = page.locator(f'#detail [data-word="{word["id"]}"]')
            expect(card.get_by_role("heading")).to_contain_text(word["en"])
            expect(card).to_contain_text(word["example"])
            expect(card).to_contain_text(word["translation"])
            buttons = card.get_by_role("button")
            for position, kind in enumerate(("word", "example")):
                expect(buttons.nth(position)).to_have_attribute("data-audio", f"audio/{group_id}-{index}-{kind}.mp3")
        page.locator("#back-to-catalog").click()
        expect(heading).to_be_visible()

    page.locator("#search").fill("rebuilt")
    result = page.locator("#groups a[data-group]:visible")
    expect(result).to_have_count(1)
    expect(result).to_have_attribute("data-group", "rebuild-restore")
    open_group(page, by_id["rebuild-restore"])
    expect(page.locator("#detail")).to_contain_text(rebuilt)
    page.go_back()
    expect(page.locator("#search")).to_have_value("rebuilt")
    page.locator("#search").fill("")


def listen(page, group):
    for kind in ("word", "example"):
        filename = f'{group["id"]}-0-{kind}.mp3'
        page.evaluate("window.lastPlayedAudio = null")
        page.locator(f'#detail button[data-audio$="/{filename}"]').click()
        page.wait_for_function(
            """name => {const a = window.lastPlayedAudio; return a && !a.error &&
                a.currentSrc.endsWith('/' + name) && a.duration > 0 && a.currentTime > 0;}""",
            arg=filename,
            timeout=15000,
        )
        src, elapsed, duration = page.evaluate(
            "[lastPlayedAudio.currentSrc, lastPlayedAudio.currentTime, lastPlayedAudio.duration]"
        )
        print(f"Played {src} at {elapsed:.2f}s of {duration:.2f}s", flush=True)


def catalog_and_detail(page, url, preview):
    page.goto(url)
    expect(page.locator("#groups a[data-group]").first).to_be_visible()
    groups = page.evaluate(
        """async () => { const r = await fetch(new URL('data/groups.json', document.baseURI));
             if (!r.ok) throw Error('groups.json: ' + r.status); return r.json(); }"""
    )
    assert groups and groups[0]["words"], "Empty published vocabulary"
    all_groups = page.locator("#groups a[data-group]:visible")
    expect(all_groups).to_have_count(len(groups))
    recommendations(page, groups)
    filters = page.locator("#filters button[data-level]")
    level = groups[0]["level"]
    page.locator(f'#filters button[data-level="{level}"]').click()
    expect(all_groups).to_have_count(sum(g["level"] == level for g in groups))
    filters.first.click()

    group = groups[0]
    word = group["words"][0]
    for field in ("en", "ru"):
        page.locator("#search").fill(word[field])
        expect(page.locator(f'a[data-group="{group["id"]}"]')).to_be_visible()
    page.locator("#search").fill("zz-нет-такого-слова-zz")
    expect(all_groups).to_have_count(0)
    page.locator("#search").fill("")
    expect(all_groups).to_have_count(len(groups))

    for width in (320, 390, 430):
        page.set_viewport_size({"width": width, "height": 720})
        layout(page, width)
        for sample in (group, groups[-1]):
            open_group(page, sample)
            layout(page, width)
            if width == 320 and sample == group and not preview:
                listen(page, group)
            page.go_back()
            expect(all_groups.first).to_be_visible()
    status = page.locator("#offline-status")
    expect(status).to_have_attribute("data-state", "incomplete" if preview else "ready", timeout=90000)
    expected_clips = 2 * sum(len(item["words"]) for item in groups)
    expect(status).to_contain_text(f"{0 if preview else expected_clips} из {expected_clips}")
    scope = page.evaluate("async () => (await navigator.serviceWorker.ready).scope")
    assert scope == page.evaluate("new URL('.', location.href).href"), scope
    print(f"PASS {len(groups)} groups, recommendations, bilingual search, navigation and "
          f"layout at 320/390/430px. Service worker scope {scope}. {status.inner_text()}", flush=True)
    return group


def run(args):
    profile = tempfile.TemporaryDirectory()
    with profile, sync_playwright() as pw:
        browser = getattr(pw, args.browser)
        options = dict(headless=True, viewport={"width": 390, "height": 720},
                       is_mobile=True, has_touch=True, reduced_motion="reduce", locale="ru-RU")
        if args.executable:
            options["executable_path"] = str(Path(args.executable).resolve())

        def start():
            ctx = browser.launch_persistent_context(profile.name, **options)
            ctx.add_init_script(OBSERVE_PLAY)
            return ctx

        online = start()
        try:
            group = catalog_and_detail(online.pages[0], args.url, args.preview)
        finally:
            online.close()
        if args.preview:
            print("PASS incomplete-preview status", flush=True)
            return
        if args.online_only:
            print(f"PASS {args.browser} online checks. Cold offline relaunch is a separate test.", flush=True)
            return

        print(f"Restarting {args.browser} with its saved profile and networking disabled", flush=True)
        offline = start()
        try:
            offline.set_offline(True)
            page = offline.pages[0]
            page.goto(args.url)
            open_group(page, group)
            listen(page, group)
            layout(page, 390)
        finally:
            offline.close()
        print(f"PASS {args.browser} cold offline relaunch and word/example playback", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Published app URL ending in /, e.g. http://localhost:4000/englex-contrast/")
    parser.add_argument("--browser", choices=("chromium", "webkit"), default="chromium")
    parser.add_argument("--executable", help="Optional installed browser executable")
    parser.add_argument("--preview", action="store_true", help="Test an intentionally audio-incomplete development build")
    parser.add_argument("--online-only", action="store_true",
                        help="Run online catalog, audio and service worker checks; leave cold relaunch to a separate test")
    run(parser.parse_args())
