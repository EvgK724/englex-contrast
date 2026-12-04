// The builder pins both constants to the release it publishes.
const VERSION = "__RELEASE_ID__";
const CATALOG_SHA = "__CATALOG_HASH__";
const SCOPE = self.registration.scope;
const DIRECTORY = new URL("_releases/" + VERSION + "/", SCOPE).href;
const PREFIX = "englex-contrast:" + SCOPE + ":";
const CACHE = PREFIX + VERSION;
const CATALOG_URL = DIRECTORY + "catalog.json";
let saving;
let progress;

async function verified(url, expectedHash, expectedSize) {
  const response = await fetch(url, { cache: "no-store", redirect: "error" });
  if (response.status !== 200) throw new Error("HTTP " + response.status + " for " + url);
  const bytes = await response.arrayBuffer();
  if (expectedSize !== undefined && bytes.byteLength !== expectedSize) throw new Error("Incomplete file");
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  const hex = Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2, "0")).join("");
  if (hex !== expectedHash) throw new Error("File from another release");
  return new Response(bytes, { headers: {
    "Content-Type": url.endsWith(".mp3") ? "audio/mpeg" : response.headers.get("Content-Type") || "application/octet-stream",
    "Content-Length": String(bytes.byteLength)
  } });
}

async function catalogFor(cache) {
  let response = await cache.match(CATALOG_URL);
  if (!response) {
    response = await verified(CATALOG_URL, CATALOG_SHA);
    await cache.put(CATALOG_URL, response.clone());
  }
  const catalog = await response.json();
  if (catalog.version !== VERSION || !Number.isSafeInteger(catalog.expectedClips) || catalog.expectedClips < 1) {
    throw new Error("Invalid release catalog");
  }
  return catalog;
}

function isAudio(file) { return file.startsWith("audio/") && file.endsWith(".mp3"); }

async function status(cache, catalog) {
  const keys = new Set((await cache.keys()).map(request => request.url));
  const files = Object.keys(catalog.files);
  const saved = files.filter(file => keys.has(DIRECTORY + file));
  const clips = saved.filter(isAudio).length;
  const complete = saved.length === files.length && clips === catalog.expectedClips;
  return { state: complete ? "ready" : "incomplete", clips, total: catalog.expectedClips,
    repairable: saved.length < files.length };
}

async function announce(data) {
  const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  for (const client of windows) {
    if (client.url.startsWith(SCOPE)) client.postMessage({ type: "contrast-offline", version: VERSION, ...data });
  }
}

async function save() {
  const cache = await caches.open(CACHE);
  const catalog = await catalogFor(cache);
  const keys = new Set((await cache.keys()).map(request => request.url));
  const files = Object.keys(catalog.files);
  const missing = files.filter(file => !keys.has(DIRECTORY + file));
  let clips = files.filter(file => isAudio(file) && keys.has(DIRECTORY + file)).length;
  async function report() {
    progress = { state: "saving", clips, total: catalog.expectedClips };
    await announce(progress);
  }
  let next = 0;
  async function download() {
    while (next < missing.length) {
      const name = missing[next++];
      const info = catalog.files[name];
      const url = DIRECTORY + name;
      await cache.put(url, await verified(url, info.sha256, info.bytes));
      if (isAudio(name)) {
        ++clips;
        if (clips % 4 === 0 || clips === catalog.expectedClips) await report();
      }
    }
  }
  await report();
  const results = await Promise.allSettled(Array.from({ length: Math.min(4, missing.length) }, download));
  const failure = results.find(result => result.status === "rejected");
  if (failure) throw failure.reason;
  return status(cache, catalog);
}

function saveRelease() {
  if (!saving) saving = save().catch(async error => {
    await announce({ state: "error" });
    throw error;
  }).finally(() => { saving = undefined; progress = undefined; });
  return saving;
}

self.addEventListener("install", event => {
  // Keep the previous worker in control while one of its pages is open.
  event.waitUntil(saveRelease());
});

self.addEventListener("activate", event => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) {
      if (key.startsWith(PREFIX) && key !== CACHE) await caches.delete(key);
    }
    await self.clients.claim();
    const cache = await caches.open(CACHE);
    await announce(await status(cache, await catalogFor(cache)));
  })());
});

self.addEventListener("message", event => {
  const type = event.data?.type;
  if (type !== "contrast-status" && type !== "contrast-save") return;
  event.waitUntil((async () => {
    try {
      const cache = await caches.open(CACHE);
      const result = type === "contrast-save" ? await saveRelease()
        : progress || await status(cache, await catalogFor(cache));
      if (type === "contrast-save") await announce(result);
      else event.source?.postMessage({ type: "contrast-offline", version: VERSION, ...result });
    } catch {
      event.source?.postMessage({ type: "contrast-offline", version: VERSION, state: "error" });
    }
  })());
});

async function audioResponse(request, stored) {
  const length = Number(stored.headers.get("Content-Length"));
  const headers = new Headers(stored.headers);
  headers.set("Accept-Ranges", "bytes");
  const range = request.headers.get("Range") || "";
  const single = /^bytes=(\d*)-(\d*)$/i.exec(range);
  if (!single || (!single[1] && !single[2]) || request.headers.has("If-Range")) {
    return new Response(request.method === "HEAD" ? null : stored.body, { headers });
  }
  const start = single[1] ? Number(single[1]) : Math.max(0, length - Number(single[2]));
  const end = single[1] && single[2] ? Math.min(length - 1, Number(single[2])) : length - 1;
  if (start >= length || start > end) {
    headers.set("Content-Range", "bytes */" + length);
    headers.set("Content-Length", "0");
    return new Response(null, { status: 416, headers });
  }
  headers.set("Content-Range", "bytes " + start + "-" + end + "/" + length);
  headers.set("Content-Length", String(end - start + 1));
  const body = request.method === "HEAD" ? null : (await stored.arrayBuffer()).slice(start, end + 1);
  return new Response(body, { status: 206, headers });
}

async function pinned(request, file) {
  const cache = await caches.open(CACHE);
  const url = DIRECTORY + file;
  let stored = await cache.match(url);
  if (!stored) {
    if (file === "catalog.json") await catalogFor(cache);
    else {
      const catalog = await catalogFor(cache);
      const info = catalog.files[file];
      if (!info) return new Response(null, { status: 404 });
      await cache.put(url, await verified(url, info.sha256, info.bytes));
    }
    stored = await cache.match(url);
  }
  if (isAudio(file)) return audioResponse(request, stored);
  return request.method === "HEAD" ? new Response(null, { headers: stored.headers }) : stored;
}

self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.method !== "GET" && request.method !== "HEAD") return;
  const url = new URL(request.url);
  const href = url.origin + url.pathname;
  if (request.mode === "navigate" && (href === SCOPE || href === SCOPE + "index.html")) {
    event.respondWith(pinned(request, "index.html"));
  } else if (href.startsWith(DIRECTORY)) {
    event.respondWith(pinned(request, href.slice(DIRECTORY.length)));
  }
});
