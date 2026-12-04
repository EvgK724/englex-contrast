"""Cold offline relaunch in native WebKitGTK 4.1. Run under Xvfb with xdotool."""
import argparse
from functools import partial
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time


def release_data(dist):
    catalog_path, = dist.glob("_releases/*/catalog.json")
    release = catalog_path.parent
    catalog = json.loads(catalog_path.read_bytes())
    groups = json.loads((release / "data/groups.json").read_bytes())
    clips = {f"audio/{group['id']}-{i}-{kind}.mp3"
             for group in groups for i, word in enumerate(group["words"])
             for kind in ("word", "example")}
    actual = {file for file in catalog["files"] if file.endswith(".mp3")}
    assert clips and actual == clips and catalog["expectedClips"] == len(clips), "Incomplete audio release"
    assert release.name == catalog["version"]
    for name in clips:
        data = (release / name).read_bytes()
        assert data and hashlib.sha256(data).hexdigest() == catalog["files"][name]["sha256"], name
    return release, groups[0]["id"], len(clips)


class Origin(SimpleHTTPRequestHandler):
    def end_headers(self):
        # A cold offline navigation must succeed through the service worker.
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *args):
        pass


def run(dist):
    release, group, count = release_data(dist)
    with tempfile.TemporaryDirectory(prefix="englex-webkit-") as tmp:
        tmp = Path(tmp)
        (tmp / "englex-contrast").symlink_to(dist, target_is_directory=True)
        handler = partial(Origin, directory=str(tmp))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        url = f"http://127.0.0.1:{server.server_port}/englex-contrast/"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def launch(phase):
            subprocess.run([sys.executable, __file__, str(dist), "--phase", phase,
                            "--url", url, "--profile", str(tmp / "profile")],
                           check=True, timeout=150)

        print(f"Native WebKit preflight {release.name}, {count} clips, group {group}", flush=True)
        try:
            launch("online")
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
        with socket.socket() as probe:
            probe.settimeout(2)
            assert probe.connect_ex(server.server_address) != 0, "Origin still accepts connections"
        launch("offline")
        print("PASS native WebKit cold offline launch and playback of a word and an example", flush=True)


def browser(phase, url, profile, dist):
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("GdkX11", "3.0")
    gi.require_version("WebKit2", "4.1")
    from gi.repository import GdkX11, GLib, Gtk, WebKit2

    release, group, count = release_data(dist)
    app_base = url + "_releases/" + release.name + "/"
    manager = WebKit2.WebsiteDataManager(base_data_directory=str(profile / "data"),
                                         base_cache_directory=str(profile / "cache"))
    assert not manager.is_ephemeral()
    context = WebKit2.WebContext.new_with_website_data_manager(manager)
    view = WebKit2.WebView.new_with_context(context)
    window = Gtk.Window()
    window.set_decorated(False)
    window.set_default_size(390, 720)
    window.add(view)
    window.show_all()
    xid = str(GdkX11.X11Window.get_xid(window.get_window()))
    failures = []
    view.connect("load-failed", lambda v, stage, uri, error:
                 failures.append(f"{uri}: {error.message}") or False)
    view.connect("web-process-terminated", lambda v, reason: failures.append(str(reason)))

    def pause(ms):
        loop = GLib.MainLoop()
        GLib.timeout_add(ms, lambda: loop.quit() or False)
        loop.run()

    def js(expr):
        loop = GLib.MainLoop()
        result = []

        def received(v, task):
            try:
                value = v.evaluate_javascript_finish(task).to_string()
                result.append(json.loads(value))
            except Exception as exc:
                result.append(exc)
            loop.quit()

        view.evaluate_javascript("JSON.stringify((" + expr + ") ?? null)", -1,
                                 None, None, None, received)
        timer = GLib.timeout_add_seconds(8, lambda: loop.quit() or False)
        loop.run()
        if not result:
            raise TimeoutError("WebKit did not answer JavaScript evaluation")
        GLib.source_remove(timer)
        if isinstance(result[0], Exception):
            raise result[0]
        return result[0]

    def wait(expr, label, timeout=20):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if failures:
                raise AssertionError(f"{phase} {label}: {failures}")
            value = js(expr)
            if value:
                return value
            pause(100)
        state = js("""({url:location.href,base:document.baseURI,
            controller:navigator.serviceWorker?.controller?.scriptURL,
            lastClick:window.testClick,status:document.querySelector('#offline-status')?.textContent,
            media:window.testAudio && [testAudio.currentSrc,testAudio.readyState,
                testAudio.networkState,testAudio.currentTime,testAudio.duration,testAudio.error?.code]})""")
        raise AssertionError(f"{phase} timed out waiting for {label}: {state}")

    def activate(selector):
        el = "document.querySelector(" + json.dumps(selector) + ")"
        wait(el + " !== null", selector)
        js(el + ".focus()")
        wait("document.activeElement === " + el, "keyboard focus")
        # Native key input preserves WebKit's media user-gesture policy.
        subprocess.run(["xdotool", "windowfocus", "--sync", xid, "key", "Return"],
                       check=True, timeout=5)

    print(f"{phase}: pid {os.getpid()}, WebKit {WebKit2.get_major_version()}."
          f"{WebKit2.get_minor_version()}.{WebKit2.get_micro_version()}", flush=True)
    try:
        view.load_uri(url)
        wait("document.querySelector('#offline-status')?.dataset.state === 'ready' "
             "&& !!navigator.serviceWorker?.controller", "service worker and full offline status", 90)
        assert js("document.baseURI") == app_base
        assert js("navigator.serviceWorker.controller.scriptURL") == url + "sw.js"
        assert f"{count} из {count}" in js("document.querySelector('#offline-status').textContent")
        print(f"{phase}: release {release.name} controlled, {count}/{count} cached", flush=True)
        activate(f'#groups a[data-group="{group}"]')
        wait("!!document.querySelector('#detail [data-word]')", "group")
        js("""(()=>{const orig=HTMLMediaElement.prototype.play;
            HTMLMediaElement.prototype.play=function(...args){
                window.testAudio=this;return orig.apply(this,args)};
            document.addEventListener('click',e=>{
                window.testClick=e.isTrusted && e.target.closest('[data-audio]')?.dataset.audio
            },true)})()""")
        for kind in ("word", "example"):
            name = f"audio/{group}-0-{kind}.mp3"
            js("window.testAudio = null")
            activate(f'#detail button[data-audio="{name}"]')
            media = wait("""(()=>{const a=window.testAudio;
                if(!a || a.error || !(a.duration>0 && a.currentTime>0))return null;
                return [a.currentSrc,a.currentTime,a.duration,window.testClick]})()""", name)
            assert media[0] == app_base + name and media[3] == name, media
            print(f"{phase}: {name} played {media[1]:.3f}/{media[2]:.3f}s", flush=True)
    finally:
        window.destroy()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path, help="Full publication directory")
    parser.add_argument("--phase", choices=("online", "offline"), help=argparse.SUPPRESS)
    parser.add_argument("--url", help=argparse.SUPPRESS)
    parser.add_argument("--profile", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.phase:
        browser(args.phase, args.url, args.profile, args.dist.resolve())
    else:
        run(args.dist.resolve())
