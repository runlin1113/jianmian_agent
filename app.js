/* 简面产品站交互：顶栏状态、能力标签页、真实界面灯箱、命令复制。无外部依赖。 */

(() => {
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

  // ---------------------------------------------------------------- 顶栏滚动状态
  const header = $(".site-header");
  const onScroll = () => header.classList.toggle("is-scrolled", window.scrollY > 8);
  onScroll();
  window.addEventListener("scroll", onScroll, { passive: true });

  // ---------------------------------------------------------------- 核心能力标签页
  const tabs = $$(".tab[role=tab]");
  const panels = $$(".tab-panel[role=tabpanel]");
  const selectTab = (tab, focus = false) => {
    const name = tab.dataset.tab;
    tabs.forEach((item) => {
      const active = item === tab;
      item.classList.toggle("is-active", active);
      item.setAttribute("aria-selected", String(active));
      item.tabIndex = active ? 0 : -1;
    });
    panels.forEach((panel) => {
      const active = panel.dataset.panel === name;
      panel.classList.toggle("is-active", active);
      panel.hidden = !active;
    });
    if (focus) tab.focus();
  };
  tabs.forEach((tab, index) => {
    tab.tabIndex = tab.classList.contains("is-active") ? 0 : -1;
    tab.addEventListener("click", () => selectTab(tab));
    tab.addEventListener("keydown", (event) => {
      let next = null;
      if (event.key === "ArrowRight") next = tabs[(index + 1) % tabs.length];
      if (event.key === "ArrowLeft") next = tabs[(index - 1 + tabs.length) % tabs.length];
      if (event.key === "Home") next = tabs[0];
      if (event.key === "End") next = tabs[tabs.length - 1];
      if (next) {
        event.preventDefault();
        selectTab(next, true);
      }
    });
  });

  // ---------------------------------------------------------------- 真实界面灯箱
  const lightbox = $("#lightbox");
  const lightboxImg = $("#lightboxImg");
  const lightboxCap = $("#lightboxCap");
  const lightboxClose = $("#lightboxClose");
  let lastTrigger = null;

  const openLightbox = (trigger) => {
    lastTrigger = trigger;
    const img = $("img", trigger);
    lightboxImg.src = trigger.dataset.full || img?.src || "";
    lightboxImg.alt = img?.alt || "产品界面截图";
    lightboxCap.textContent = trigger.dataset.caption || "";
    lightbox.hidden = false;
    document.body.style.overflow = "hidden";
    lightboxClose.focus();
  };
  const closeLightbox = () => {
    if (lightbox.hidden) return;
    lightbox.hidden = true;
    lightboxImg.src = "";
    document.body.style.overflow = "";
    if (lastTrigger) lastTrigger.focus();
  };
  $$(".gallery-item").forEach((item) => item.addEventListener("click", () => openLightbox(item)));
  lightboxClose.addEventListener("click", closeLightbox);
  lightbox.addEventListener("click", (event) => {
    if (event.target === lightbox) closeLightbox();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeLightbox();
    if (event.key === "Tab" && !lightbox.hidden) {
      // 灯箱内只有关闭按钮可聚焦，把焦点留在弹层里
      event.preventDefault();
      lightboxClose.focus();
    }
  });

  // ---------------------------------------------------------------- 快速开始命令
  const COMMANDS = {
    posix: [
      "python -m pip install -r requirements.txt",
      "python run.py",
      "",
      "# 打开 http://127.0.0.1:8000/",
      "",
      "# 离线验收档（显式启用，不代表真实模型）",
      "JIANMIAN_MODEL_PROVIDER=mock python run.py",
    ].join("\n"),
    powershell: [
      "python -m pip install -r requirements.txt",
      "python run.py",
      "",
      "# 打开 http://127.0.0.1:8000/",
      "",
      "# 离线验收档（显式启用，不代表真实模型）",
      '$env:JIANMIAN_MODEL_PROVIDER="mock"; python run.py',
    ].join("\n"),
  };
  let currentShell = "posix";
  const cmdBox = $("#cmdBox");
  const renderCommand = () => {
    cmdBox.textContent = "";
    const code = document.createElement("code");
    code.textContent = COMMANDS[currentShell];
    cmdBox.append(code);
  };
  $$(".term-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      currentShell = tab.dataset.shell;
      $$(".term-tab").forEach((item) => {
        const active = item === tab;
        item.classList.toggle("is-active", active);
        item.setAttribute("aria-selected", String(active));
      });
      renderCommand();
    });
  });
  renderCommand();

  const copyHint = $("#copyHint");
  let hintTimer = 0;
  const copyCommand = async () => {
    const text = COMMANDS[currentShell];
    let ok = false;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        ok = true;
      }
    } catch {
      ok = false;
    }
    if (!ok) {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.append(area);
      area.select();
      try { ok = document.execCommand("copy"); } catch { ok = false; }
      area.remove();
    }
    copyHint.textContent = ok ? "已复制到剪贴板" : "复制失败，请手动选择命令";
    clearTimeout(hintTimer);
    hintTimer = setTimeout(() => { copyHint.textContent = ""; }, 2400);
  };
  $("#copyCmd").addEventListener("click", copyCommand);
})();
