/* 简面 · Service Worker（离线外壳）
 *
 * 只做一件事：把同源的界面外壳（HTML / CSS / JS / 图标）缓存下来，
 * 让手机主屏与桌面窗口在断网时也能打开、查看并编辑本机 localStorage 里的简历。
 *
 * 边界（与「本地优先」一致）：
 * - /api/ 一律不拦截、不缓存：提案、面试、模型调用永远走网络，断网就是明确失败；
 * - 非 GET、跨源请求不处理；
 * - 导航请求 network-first（保证拿到新版本），离线才回退缓存的 index.html；
 * - 其余同源静态资源 stale-while-revalidate。
 *
 * 修改 apps/web 下任何被缓存的文件后，请同步把 VERSION 加一，旧缓存会在 activate 时清掉。
 */
const VERSION = "jm-shell-2026-12-17";
const SHELL = [
  "/",
  "/index.html",
  "/help",
  "/manifest.webmanifest",
  "/css/app.css",
  "/assets/favicon.svg",
  "/assets/icons/icon-192.png",
  "/assets/icons/icon-512.png",
  "/assets/icons/icon-maskable-512.png",
  "/assets/icons/apple-touch-icon.png",
  "/js/accessibility.js",
  "/js/api.js",
  "/js/app.js",
  "/js/chat.js",
  "/js/core.js",
  "/js/editor.js",
  "/js/history.js",
  "/js/imports.js",
  "/js/interview.js",
  "/js/jobs.js",
  "/js/local-data.js",
  "/js/media.js",
  "/js/preview.js",
  "/js/profile.js",
  "/js/pwa.js",
  "/js/sample.js",
  "/js/settings.js",
  "/js/state.js",
  "/js/util.js",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(VERSION)
      .then((cache) => cache.addAll(SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith("jm-shell-") && key !== VERSION)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  // 简历相关的一切请求（提案、面试、导入、模型）都不经过缓存
  if (url.pathname.startsWith("/api/")) return;

  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req).catch(() =>
        caches.match(req, { ignoreSearch: true }).then((hit) => hit || caches.match("/index.html"))
      )
    );
    return;
  }

  event.respondWith(
    caches.match(req).then((cached) => {
      const network = fetch(req)
        .then((res) => {
          if (res && res.ok && res.type === "basic") {
            const copy = res.clone();
            caches.open(VERSION).then((cache) => cache.put(req, copy));
          }
          return res;
        })
        .catch(() => cached);
      return cached || network;
    })
  );
});
