"use strict";
const CACHE_NAME = "legal-workspace-v1";
const PAGE_FILES = ["index.html", "app.js", "style.css", "manifest.webmanifest", "sw.js", "icon.svg"];

function isScreenScript(pathname) {
  return /\/screen_[a-z]+\.js$/.test(pathname);
}

self.addEventListener("install", function (event) {
  event.waitUntil(caches.open(CACHE_NAME).then(function (cache) {
    return cache.addAll(PAGE_FILES);
  }));
});

self.addEventListener("fetch", function (event) {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.pathname.indexOf("/api/") === 0) {
    return;
  }
  event.respondWith(fetch(event.request).then(function (reply) {
    const known = PAGE_FILES.some(function (name) { return url.pathname.endsWith("/" + name); });
    if (reply.ok && (known || isScreenScript(url.pathname))) {
      const copy = reply.clone();
      caches.open(CACHE_NAME).then(function (cache) { cache.put(event.request, copy); });
    }
    return reply;
  }).catch(function () {
    return caches.match(event.request);
  }));
});
