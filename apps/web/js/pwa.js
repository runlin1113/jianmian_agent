/* PWA 接线：注册离线外壳 + 「安装到主屏 / 桌面」按钮。
 * 不碰简历数据，不改变任何既有交互；桌面端 / 手机端与网页端共用这一份。 */
(function () {
  "use strict";

  let deferredPrompt = null;

  function byId(id) {
    return document.getElementById(id);
  }

  function isStandalone() {
    return (
      (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) ||
      window.navigator.standalone === true
    );
  }

  function wireInstall() {
    const btn = byId("installAppBtn");
    if (!btn) return;
    if (isStandalone()) {
      btn.hidden = true;
      return;
    }
    window.addEventListener("beforeinstallprompt", (event) => {
      event.preventDefault();
      deferredPrompt = event;
      btn.hidden = false;
    });
    window.addEventListener("appinstalled", () => {
      deferredPrompt = null;
      btn.hidden = true;
    });
    btn.addEventListener("click", async () => {
      if (!deferredPrompt) return;
      deferredPrompt.prompt();
      try {
        await deferredPrompt.userChoice;
      } catch (err) {
        /* 用户取消安装不影响使用 */
      }
      deferredPrompt = null;
      btn.hidden = true;
    });
  }

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {
        /* http 非 localhost 或权限受限时不注册，页面照常可用 */
      });
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", wireInstall);
  } else {
    wireInstall();
  }
})();
