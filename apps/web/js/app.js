/* 应用装配：左侧栏（任务 + 历史）、对话页、工作台、三个工具页。
 * 这里只做"接线"：业务规则在各模块与后端，样式在 app.css。 */

import { $, $$, debounce, el, toast } from "./util.js";
import { Api } from "./api.js";
import { Store } from "./state.js";
import { Preview } from "./preview.js";
import { Editor } from "./editor.js";
import { Chat } from "./chat.js";
import { Imports } from "./imports.js";
import { Jobs } from "./jobs.js";
import { Interview } from "./interview.js";
import { Profile } from "./profile.js";
import { History, historyTime } from "./history.js";
import { initSettings } from "./settings.js";
import { SAMPLE_DOCUMENT, SAMPLE_INSTRUCTION } from "./sample.js";
import { clearLocalData } from "./local-data.js";
import { installModalAccessibility } from "./accessibility.js";

const UI_KEY = "jianmian_ui_v1";

const api = new Api();
let store = null;
let preview = null;
let editor = null;
let chat = null;
let profile = null;
let imports = null;
let history = null;
let jobs = null;
let interview = null;
let meta = null;
let ui = loadUi();
let lastReport = { pageCount: 1, overflowPx: 0, minFontPt: 10.5 };

function loadUi() {
  try {
    return JSON.parse(localStorage.getItem(UI_KEY) || "{}") || {};
  } catch {
    return {};
  }
}

function saveUi(patch) {
  ui = { ...ui, ...patch };
  try {
    localStorage.setItem(UI_KEY, JSON.stringify(ui));
  } catch {
    /* UI 偏好存不下不影响使用 */
  }
}

// ------------------------------------------------------------------ 启动
async function boot() {
  let config;
  try {
    config = await api.init();
    meta = await api.get("/api/meta/modules");
  } catch (err) {
    // 用 DOM 节点而不是 innerHTML：err.message 里可能带服务端回显，不拼 HTML
    document.querySelector(".main").replaceChildren(
      el("div", { style: "padding:48px;line-height:1.9;max-width:560px" }, [
        el("h2", { style: "font-weight:600", text: "连不上后端" }),
        el("p", { text: "请确认服务已经启动（默认 http://127.0.0.1:8000），然后刷新页面。" }),
        el("p", { style: "color:#8b8b8b", text: err.message }),
      ])
    );
    return;
  }

  const specs = Object.fromEntries(meta.modules.map((spec) => [spec.type, spec]));

  store = new Store(specs);
  history = new History();

  preview = new Preview($("#previewStack"), { specs });
  preview.setThemes(meta.themes);
  preview.zoomOverride = Number(ui.zoom) || 0.75;

  fillSelects(meta, store.doc);

  editor = new Editor({
    paletteEl: $("#paletteGrid"),
    listEl: $("#moduleList"),
    emptyEl: $("#moduleEmpty"),
    inspFields: $("#inspFields"),
    inspTitle: $("#inspTitle"),
    inspSub: $("#inspSub"),
    specs,
    store,
    onSelect: () => {
      editor.renderList(store.doc);
      editor.renderInspector(store.doc);
    },
  });

  profile = new Profile({
    api,
    store,
    els: {
      extractBtn: $("#extractBtn"),
      exportBtn: $("#exportBtn"),
      importJsonBtn: $("#importJsonBtn"),
      jsonInput: $("#jsonInput"),
      memoryText: $("#memoryText"),
      category: $("#memoryCategory"),
      candidates: $("#memoryCandidates"),
      factList: $("#factList"),
    },
  });

  chat = new Chat({
    api,
    store,
    specs,
    preview,
    elements: {
      view: document.querySelector('.view[data-page="chat"]'),
      chatScroll: $("#chatScroll"),
      composer: $("#composer"),
      input: $("#composerInput"),
      box: $("#composerBox"),
      sendBtn: $("#sendBtn"),
      stopBtn: $("#stopBtn"),
      status: $("#chatStatus"),
    },
    getMemoryFacts: () => profile.facts(),
    getPageCount: () => lastReport.pageCount,
    onLayout: (doc, report) => updatePageInfo(report),
    onDone: () => renderAll(store.doc, "refresh"),
    onMessage: (message) => {
      history.append(message);
      renderHistory();
    },
    onOpenWorkspace: () => go("workspace"),
  });

  imports = new Imports({
    api,
    config,
    store,
    specs,
    els: {
      dropzone: $("#dropzone"),
      fileInput: $("#fileInput"),
      manualText: $("#manualImportText"),
      manualBtn: $("#manualImportBtn"),
      limit: $("#importLimit"),
      error: $("#importError"),
      meta: $("#importMeta"),
      candidates: $("#importCandidates"),
      actions: $("#importActions"),
      mergeBtn: $("#mergeImportBtn"),
      discardBtn: $("#discardImportBtn"),
    },
  });

  jobs = new Jobs({
    api,
    store,
    els: {
      jobInput: $("#jobInput"),
      cityInput: $("#cityInput"),
      matchBtn: $("#matchBtn"),
      result: $("#jobResult"),
      jdText: $("#jdText"),
      jdMatchBtn: $("#jdMatchBtn"),
      jdClearBtn: $("#jdClearBtn"),
      jdResult: $("#jdResult"),
    },
  });

  interview = new Interview({
    api,
    store,
    specs,
    els: {
      setup: $("#ivSetup"),
      call: $("#ivCall"),
      importResumeBtn: $("#ivImportResumeBtn"),
      resumeMeta: $("#ivResumeMeta"),
      resumePreview: $("#ivResumePreview"),
      useLocalBtn: $("#ivUseLocalBtn"),
      togglePasteBtn: $("#ivTogglePasteBtn"),
      pasteWrap: $("#ivPasteWrap"),
      resumeText: $("#ivResumeText"),
      company: $("#ivCompany"),
      role: $("#ivRole"),
      jd: $("#ivJd"),
      highlights: $("#ivHighlights"),
      deviceBtn: $("#ivDeviceBtn"),
      deviceState: $("#ivDeviceState"),
      startBtn: $("#ivStartBtn"),
      leaveBtn: $("#ivLeaveBtn"),
      callMeta: $("#ivCallMeta"),
      saying: $("#ivSaying"),
      video: $("#ivVideo"),
      selfOff: $("#ivSelfOff"),
      level: $("#ivLevel"),
      progress: $("#ivProgress"),
      memory: $("#ivMemory"),
      thread: $("#ivThread"),
      answerBox: $("#ivAnswerBox"),
      answer: $("#ivAnswer"),
      sendBtn: $("#ivSendBtn"),
      voiceBtn: $("#ivVoiceBtn"),
      counter: $("#ivCounter"),
      report: $("#ivReport"),
      writeback: $("#ivWriteback"),
    },
  });

  store.subscribe((doc, reason) => renderAll(doc, reason));
  renderAll(store.doc, "boot");
  profile.refresh();
  wireShell(config);
  wireWorkbench();
  wireModals();
  wireMobile();

  initSettings({ api, config, ui, saveUi });

  history.onChange(() => renderHistory());
  $("#historySearch").addEventListener("input", renderHistory);
  renderHistory();

  // 恢复最近一段对话
  chat.restore(history.messages());
  if (!history.messages().length) chat.setFlow(false);

  for (const warning of store.warnings || []) toast(warning, "warn");

  // -------------------------------------------------- 演示 / 直达参数
  const params = new URLSearchParams(location.search);
  if (params.get("demo") === "1") {
    store.replace(structuredClone(SAMPLE_DOCUMENT), "demo");
    const landing = params.get("nav") || "chat";
    go(["workspace", "interview", "research", "archive"].includes(landing) ? landing : "chat");
    if (params.get("auto") === "1") {
      setTimeout(() => chat.send(SAMPLE_INSTRUCTION), 400);
    }
    return;
  }
  const nav = params.get("nav");
  go(nav && ["workspace", "interview", "research", "archive"].includes(nav) ? nav : "chat");
  initOnboarding();

  const seed = params.get("q") || "";
  if (seed) {
    chat.setInput(seed);
    if (params.get("go") === "1") setTimeout(() => $("#composer").requestSubmit(), 320);
  }
}

// ------------------------------------------------------------------ 导航
function go(page) {
  document.body.dataset.nav = page;
  $$(".view").forEach((view) => view.classList.toggle("is-active", view.dataset.page === page));
  $$(".rail-item").forEach((item) => item.classList.toggle("is-active", item.dataset.nav === page));
  $$(".tab-item").forEach((item) => item.classList.toggle("is-active", item.dataset.tab === page));
  if (page === "workspace") {
    fitMobilePreview();
    renderAll(store.doc, "nav");
    chat.setFlow(history.messages().length > 0);
  }
  if (page === "chat") {
    chat.setFlow(history.messages().length > 0);
    setTimeout(() => chat.focus(), 80);
  }
  if (page === "research") $("#jobInput").value = store.doc.targetJob || "";
  if (page === "interview") {
    const role = $("#ivRole");
    if (role && !role.value) role.value = store.doc.targetJob || "";
  }
}

// ------------------------------------------------------------------ 侧栏
function wireShell(config) {
  $$(".rail-item[data-nav]").forEach((item) => {
    item.addEventListener("click", () => go(item.dataset.nav));
  });
  $("#logoBtn").addEventListener("click", () => go("chat"));
  $("#backToChatBtn").addEventListener("click", () => go("chat"));

  $("#newChatBtn").addEventListener("click", startNewChat);

  $("#sampleBtn").addEventListener("click", () => {
    store.replace(structuredClone(SAMPLE_DOCUMENT), "sample");
    go("workspace");
    toast("已载入一份示例简历，直接在左边改就行");
  });

  $("#attachBtn").addEventListener("click", () => openModal("#importModal"));
  $("#ivImportResumeBtn")?.addEventListener("click", () => openModal("#importModal"));

  $("#meBtn").addEventListener("click", openSettingsModal);
}

function startNewChat() {
  history.start();
  chat.restore([]);
  chat.setFlow(false);
  setHistoryOpen(false);
  go("chat");
}

function openSettingsModal() {
  $("#settingsZoom").textContent = `${Math.round((preview.zoomOverride || 0.75) * 100)}%`;
  openModal("#settingsModal");
}

// ------------------------------------------------------------------ 移动端外壳（≤1024px）
function wireMobile() {
  $$(".tab-item").forEach((item) => item.addEventListener("click", () => go(item.dataset.tab)));
  $("#mHomeBtn").addEventListener("click", () => go("chat"));
  $("#mNewChatBtn").addEventListener("click", startNewChat);
  $("#mSettingsBtn").addEventListener("click", openSettingsModal);
  $("#mHistoryBtn").addEventListener("click", () => setHistoryOpen(true));
  $("#mHistoryClose").addEventListener("click", () => setHistoryOpen(false));
  $("#mHistoryScrim").addEventListener("click", () => setHistoryOpen(false));
  $("#mHistorySearch").addEventListener("input", renderHistory);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") setHistoryOpen(false);
  });
}

function setHistoryOpen(open) {
  const panel = $("#mHistory");
  const scrim = $("#mHistoryScrim");
  if (!panel || !scrim) return;
  document.body.classList.toggle("hist-open", open);
  scrim.hidden = !open;
  panel.setAttribute("aria-hidden", open ? "false" : "true");
}

let mobileFitted = false;

/** 手机竖屏：默认把整张 A4 缩到视口内（只设一次；之后仍可用 − / ＋ 手动缩放）。 */
function fitMobilePreview() {
  if (mobileFitted || window.innerWidth > 720) return;
  const avail = Math.max(280, window.innerWidth - 12);
  const fit = Math.min(1, Math.max(0.3, Math.floor((avail / 794) * 100) / 100));
  preview.zoomOverride = fit;
  preview.container.style.width = `${Math.round(avail / fit)}px`;
  preview.container.style.transformOrigin = "top left";
  preview.container.style.marginLeft = "6px";
  mobileFitted = true;
}

function renderHistory() {
  paintHistory($("#historyList"), history.search($("#historySearch").value));
  const mobileList = $("#mHistoryList");
  if (mobileList) paintHistory(mobileList, history.search($("#mHistorySearch").value));
}

function paintHistory(list, items) {
  if (!items.length) {
    list.replaceChildren(el("div", { class: "hist-empty", text: history.items.length ? "没有匹配的对话" : "还没有对话。说一句你的经历，就能开始。" }));
    return;
  }
  const nodes = items.map((item) => {
    const row = el("div", { class: "hist-row" });
    const node = el("button", {
      class: `hist-item${item.id === history.activeId ? " is-active" : ""}`,
      type: "button",
      title: item.title || "新对话",
    }, [
      el("span", { class: "hist-title", text: item.title || "新对话" }),
      el("span", { class: "hist-time", text: historyTime(item.updatedAt) }),
    ]);
    node.addEventListener("click", () => {
      const messages = history.open(item.id);
      chat.restore(messages);
      setHistoryOpen(false);
      go("chat");
    });
    const remove = el("button", { class: "hist-delete", type: "button", text: "删除", title: "删除这段对话", "aria-label": `删除对话：${item.title || "新对话"}` });
    remove.addEventListener("click", (event) => {
      event.stopPropagation();
      if (!window.confirm("删除这段对话？此操作无法撤销。")) return;
      const wasActive = history.activeId === item.id;
      history.remove(item.id);
      if (wasActive) chat.restore(history.messages());
    });
    row.append(node, remove);
    return row;
  });
  list.replaceChildren(el("div", { class: "hist-label", text: "对话" }), ...nodes);
}

function initOnboarding() {
  const key = "jianmian_onboarding_v1";
  if (localStorage.getItem(key) === "done") return;
  const modal = $("#onboarding");
  const steps = [
    ["先说经历，或导入旧简历", "在对话里写一段真实经历，也可以点左下角回形针导入 PDF / DOCX；扫描件读不出文字时，粘贴 OCR 或复制的文本走同一条确认流程。"],
    ["逐条核对再合并", "解析结果先进入待确认候选：每个字段都能改，来源文字就在旁边；你勾选确认后才写入简历，姓名、电话、学校等硬事实不会被自动编造。"],
    ["修改建议由你拍板", "智能体只生成提案，数字和日期受事实守卫保护；你可以逐项采纳、修改或放弃，采纳前简历不会变。"],
    ["模拟面试与复盘回写", "面试前先选好用哪份简历；面试间全屏沉浸、按 Esc 可离开。结束后复盘给依据和原句，还能把新细节变成可采纳的简历提案。"],
    ["岗位对齐与就业信息", "在调研页粘贴 JD 逐条对照简历，或从官方就业平台入口查岗位；档案按经历类型归档，帮你把素材攒起来。"],
  ];
  let index = 0;
  const previous = document.activeElement;
  const focusables = () => Array.from(modal.querySelectorAll("button, [href], input, select, textarea"))
    .filter((node) => !node.disabled && !node.hidden && node.offsetParent !== null);
  const onKey = (event) => {
    if (modal.hidden) return;
    if (event.key === "Escape") { event.preventDefault(); finish(); return; }
    if (event.key !== "Tab") return;
    const items = focusables();
    if (!items.length) return;
    const first = items[0];
    const last = items[items.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  };
  const finish = () => {
    localStorage.setItem(key, "done");
    modal.hidden = true;
    document.removeEventListener("keydown", onKey);
    if (previous && typeof previous.focus === "function") previous.focus();
  };
  const paint = () => {
    $("#onboardingStep").textContent = `第 ${index + 1} / ${steps.length} 步`;
    $("#onboardingTitle").textContent = steps[index][0];
    $("#onboardingText").textContent = steps[index][1];
    $("#onboardingSkip").textContent = index === steps.length - 1 ? "关闭" : "跳过引导";
    $("#onboardingNext").textContent = index === steps.length - 1 ? "开始使用" : "下一步";
  };
  $("#onboardingSkip").addEventListener("click", finish);
  $("#onboardingNext").addEventListener("click", () => index === steps.length - 1 ? finish() : (index += 1, paint()));
  document.addEventListener("keydown", onKey);
  paint();
  modal.hidden = false;
  $("#onboardingNext").focus();
}

// ------------------------------------------------------------------ 工作台
// 桌面端（pywebview）专用：WebView 里打印/导出 PDF 不一定弹窗，给一个回系统浏览器的入口。
function wireDesktopBridge() {
  const api = window.pywebview && window.pywebview.api;
  const btn = $("#openBrowserBtn");
  if (!api || !btn || btn.dataset.wired) return;
  if (typeof api.open_in_browser !== "function") return;
  btn.dataset.wired = "1";
  btn.hidden = false;
  btn.addEventListener("click", () => api.open_in_browser());
}
window.addEventListener("pywebviewready", wireDesktopBridge);

function wireWorkbench() {
  $("#agentModifyBtn").addEventListener("click", () => {
    const module = editor.selected;
    const raw = $("#agentInput").value.trim();
    const fallback = "写得更专业，突出我负责的部分和结果";
    const text = raw || fallback;
    // 已经是完整指令就原样发，不要套两层"把…"
    const whole = /^(把|帮|请|删|加|改|换|压缩|精简|重写|调整)/.test(text);
    const instruction = whole || !module ? text : `把「${editor.titleOf(module)}」这一段${text}`;
    $("#agentInput").value = "";
    go("chat");
    chat.send(instruction);
  });

  $("#agentInput").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      $("#agentModifyBtn").click();
    }
  });

  $("#zoomIn").addEventListener("click", () => setZoom((preview.zoomOverride || 0.75) + 0.05));
  $("#zoomOut").addEventListener("click", () => setZoom((preview.zoomOverride || 0.75) - 0.05));

  $("#templateSelect").addEventListener("change", (event) => store.setAppearance({ template: event.target.value }));
  $("#themeSelect").addEventListener("change", (event) => store.setAppearance({ theme: event.target.value }));
  $("#densitySelect").addEventListener("change", (event) => store.setAppearance({ density: event.target.value }));
  $("#undoBtn").addEventListener("click", () => store.undo());
  $("#redoBtn").addEventListener("click", () => store.redo());
  $("#printBtn").addEventListener("click", printResume);
  wireDesktopBridge();

  document.addEventListener("keydown", (event) => {
    const mod = event.ctrlKey || event.metaKey;
    if (!mod) return;
    const key = event.key.toLowerCase();
    if (key === "z") {
      event.preventDefault();
      if (event.shiftKey) store.redo();
      else store.undo();
    }
    if (key === "p") {
      event.preventDefault();
      printResume();
    }
  });
  window.addEventListener("beforeprint", () => {
    renderAll(store.doc, "beforeprint");
    if (preview.container) preview.container.style.transform = "none";
  });
  window.addEventListener("afterprint", () => renderAll(store.doc, "afterprint"));
}

async function printResume() {
  await document.fonts.ready;
  renderAll(store.doc, "print");
  if (lastReport.overflowPx > 1) {
    toast("仍有内容溢出，导出已暂停。请缩短过长字段或调整模板后重试。", "error");
    return;
  }
  window.print();
}

// ------------------------------------------------------------------ 弹层
function openModal(selector) {
  const node = $(selector);
  node.hidden = false;
  node.dataset.open = "1";
}

function closeModal(selector) {
  const node = $(selector);
  node.hidden = true;
  delete node.dataset.open;
}

function wireModals() {
  installModalAccessibility();
  $("#importCloseBtn").addEventListener("click", () => closeModal("#importModal"));
  $("#settingsCloseBtn").addEventListener("click", () => closeModal("#settingsModal"));

  // 合并 / 放弃之后自动收起，避免"改完了还挡着一层"
  $("#mergeImportBtn").addEventListener("click", () => setTimeout(() => closeModal("#importModal"), 0));
  $("#discardImportBtn").addEventListener("click", () => closeModal("#importModal"));

  $$(".modal").forEach((modal) => {
    modal.addEventListener("click", (event) => {
      if (event.target === modal) modal.hidden = true;
    });
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    $$(".modal").forEach((modal) => {
      modal.hidden = true;
    });
  });

  $("#clearLocalBtn").addEventListener("click", async () => {
    if (!window.confirm("清除本地简历、档案、JD、面试设置和全部历史，并删除本会话服务端临时数据？已导出文件与模型厂商留存不在此操作范围内。")) return;
    try {
      await api.del("/api/session/data");
      clearLocalData();
      location.reload();
    } catch (err) {
      if (window.confirm("服务端清除未完成：" + err.message + "。是否先清除本地数据？服务端临时内容仍会按 TTL 到期。")) {
        clearLocalData();
        location.reload();
      }
    }
  });
  $("#recoveryBtn").addEventListener("click", () => {
    const content = {};
    for (let i=0;i<localStorage.length;i++) {
      const key=localStorage.key(i);
      if (key?.startsWith("jianmian_")) content[key]=localStorage.getItem(key);
    }
    const url=URL.createObjectURL(new Blob([JSON.stringify(content,null,2)],{type:"application/json"}));
    const link=el("a",{href:url,download:"jianmian-recovery.json"});
    link.click(); URL.revokeObjectURL(url);
  });
  window.addEventListener("storage", event => {
    if (event.key === "jianmian_studio_v2") {
      toast("另一标签页修改了简历。请先备份当前内容，再刷新以读取最新版本。", "warn");
      store.externalConflict = true;
    }
  });
  document.fonts.ready.then(() => renderAll(store.doc,"fonts-ready"));
}

// ------------------------------------------------------------------ 渲染
function fillSelects(meta, doc) {
  const template = $("#templateSelect");
  template.replaceChildren(...meta.templates.map((t) => new Option(t.name, t.id)));
  template.value = doc.appearance.template;

  const theme = $("#themeSelect");
  theme.replaceChildren(...meta.themes.map((t) => new Option(t.name, t.id)));
  theme.value = doc.appearance.theme;

  $("#densitySelect").value = doc.appearance.density;
}

function setZoom(value) {
  const zoom = Math.min(1.2, Math.max(0.3, Math.round(value * 100) / 100));
  preview.zoomOverride = zoom;
  saveUi({ zoom });
  renderAll(store.doc, "zoom");
}

const setSaved = debounce(() => {
  $("#saveStatus").textContent = store.externalConflict ? "另一标签页已更新，请备份后刷新" : store.saveFailed ? "本地保存失败，请导出备份" : "已保存到此浏览器";
}, 200);

function renderAll(doc, reason) {
  lastReport = preview.render(doc);
  updatePageInfo(lastReport);

  if (reason && reason.startsWith("field:")) {
    editor.refreshTitle(reason.slice(6));
  } else {
    editor.renderPalette();
    editor.renderList(doc);
    editor.renderInspector(doc);
  }

  const template = $("#templateSelect");
  if (template.value !== doc.appearance.template) template.value = doc.appearance.template;
  const theme = $("#themeSelect");
  if (theme.value !== doc.appearance.theme) theme.value = doc.appearance.theme;
  const density = $("#densitySelect");
  if (density.value !== doc.appearance.density) density.value = doc.appearance.density;

  $("#undoBtn").disabled = !store.canUndo();
  $("#redoBtn").disabled = !store.canRedo();
  $("#zoomLabel").textContent = `${Math.round((preview.zoomOverride || 0.75) * 100)}%`;
  $("#palCount").textContent = `${doc.modules.length}`;
  setSaved();
}

function updatePageInfo(report) {
  $("#pageInfo").textContent = `${report.pageCount} 页 · 最小字号 ${report.minFontPt}pt`;
  const warn = $("#overflowInfo");
  if (report.overflowPx > 1) {
    warn.hidden = false;
    warn.textContent = `超出约 ${report.overflowPx}px`;
  } else {
    warn.hidden = true;
  }
}

boot();
