/* 个人设置：模型来源（自带 Key 多厂商）、测试连接、本地数据。
 *
 * 三条不可让步的规则：
 * 1. Key 只进内存（`api.modelChoice.key`），绝不写 localStorage / sessionStorage；
 * 2. 厂商与模型可以记住，因为它们不是密钥，记住是为了少选两次；
 * 3. 厂商目录来自服务端注册表，前端不硬编码端点——那样会让"换一家"变成改代码。
 */

import { $, el, toast } from "./util.js";

const PROVIDER_STORAGE_KEY = "byokProvider";
const MODEL_STORAGE_KEY = "byokModel";
const ENABLED_STORAGE_KEY = "byokEnabled";

export function initSettings({ api, config, ui, saveUi, onLabel }) {
  const state = {
    providers: [],
    loaded: false,
    provider: ui[PROVIDER_STORAGE_KEY] || "",
    model: ui[MODEL_STORAGE_KEY] || "",
    enabled: Boolean(ui[ENABLED_STORAGE_KEY]),
    probing: false,
  };

  const nodes = {
    model: $("#settingsModel"),
    toggle: $("#byokToggle"),
    fields: $("#byokFields"),
    provider: $("#byokProvider"),
    modelInput: $("#byokModel"),
    modelList: $("#byokModelList"),
    key: $("#byokKey"),
    eye: $("#keyEyeBtn"),
    hint: $("#byokHint"),
    probe: $("#probeBtn"),
    probeResult: $("#probeResult"),
  };

  function current() {
    return state.providers.find((p) => p.id === state.provider) || null;
  }

  function label() {
    if (!state.enabled) {
      if (config.modelProvider === "mock") return "离线测试模式（答案由规则生成）";
      return config.ownerModelReady
        ? `服务端模型：${config.modelName}`
        : `服务端模型：${config.modelName} · 未配置密钥`;
    }
    const spec = current();
    const model = state.model || spec?.defaultModel || "";
    if (!spec) return "自带 Key（未选厂商）";
    // 开开关但没填 Key：说清楚此刻并没用上，别让人以为在花自己的额度
    if (!spec.keyless && !nodes.key.value.trim()) {
      if (!config.ownerModelReady) return `${spec.label} · 未填 Key，当前不可调用模型`;
      return `${spec.label} · 未填 Key，暂用服务端模型`;
    }
    const prefix = spec.keyless ? "本地模型" : "自带 Key";
    return `${prefix} · ${spec.label}${model ? ` · ${model}` : ""}`;
  }

  function refreshLabel() {
    nodes.model.textContent = label();
    if (onLabel) onLabel(label());
  }

  function renderProviders() {
    const groups = new Map();
    for (const p of state.providers) {
      if (!groups.has(p.vendor)) groups.set(p.vendor, []);
      groups.get(p.vendor).push(p);
    }
    const frag = document.createDocumentFragment();
    for (const [vendor, items] of groups) {
      const group = el("optgroup", { label: vendor });
      for (const p of items) group.append(new Option(p.label, p.id));
      frag.append(group);
    }
    nodes.provider.replaceChildren(frag);
    if (state.provider && state.providers.some((p) => p.id === state.provider)) {
      nodes.provider.value = state.provider;
    } else if (state.providers.length) {
      state.provider = state.providers[0].id;
      nodes.provider.value = state.provider;
    }
  }

  function renderModels() {
    const spec = current();
    const options = (spec?.models || []).map((m) => {
      const opt = new Option(m.label || m.id, m.id);
      if (m.note) opt.title = m.note;
      return opt;
    });
    nodes.modelList.replaceChildren(...options);
    nodes.modelInput.value = state.model || spec?.defaultModel || "";
    if (!state.model && spec?.defaultModel) state.model = spec.defaultModel;
  }

  function renderHint() {
    const spec = current();
    if (!spec) {
      nodes.hint.textContent = "";
      return;
    }
    const parts = [];
    parts.push(`Key：${spec.keyHint || "按厂商要求填写"}`);
    if (spec.baseUrl) parts.push(`端点 ${spec.baseUrl}`);
    if (spec.note) parts.push(spec.note);
    nodes.hint.textContent = parts.join(" · ");
    if (spec.docsUrl) {
      const line = el("span", { class: "set-hint-link" });
      line.append(
        el("a", {
          href: spec.docsUrl,
          target: "_blank",
          rel: "noreferrer noopener",
          text: "去拿 Key ↗",
        })
      );
      nodes.hint.append(line);
    }
  }

  function sync() {
    nodes.toggle.checked = state.enabled;
    nodes.fields.hidden = !state.enabled;
    // 选了厂商但还没填 Key 时不把它「钉住」：
    // 否则用户每发一句话都被 400 missing_key 打断，而他其实只是想先看看界面。
    // 回落是显式的——上面的 label 会写「未填 Key，暂用服务端模型」。
    const spec = current();
    const keyReady = Boolean(nodes.key.value.trim()) || Boolean(spec?.keyless);
    const active = state.enabled && Boolean(state.provider) && keyReady;
    api.setModelChoice({
      key: nodes.key.value,
      provider: active ? state.provider : null,
      model: active ? state.model : null,
      pinned: active,
    });
    refreshLabel();
  }

  async function load() {
    if (state.loaded) return;
    try {
      const payload = await api.get("/api/model/providers");
      state.providers = Array.isArray(payload.providers) ? payload.providers : [];
      state.loaded = true;
      if (!payload.allowByok) {
        nodes.toggle.disabled = true;
        nodes.toggle.checked = false;
        state.enabled = false;
        nodes.fields.hidden = true;
        nodes.hint.textContent = "服务端关闭了自带 Key（JIANMIAN_ALLOW_BYOK=0），只能用服务端配置的模型。";
      }
      renderProviders();
      renderModels();
      renderHint();
      sync();
    } catch (err) {
      nodes.hint.textContent = "厂商列表加载失败，稍后再试";
      toast("厂商列表加载失败", "warn");
    }
  }

  async function probe() {
    if (state.probing) return;
    const spec = current();
    if (!spec) return;
    if (!spec.keyless && !nodes.key.value.trim()) {
      nodes.probeResult.textContent = "先填 Key";
      nodes.probeResult.dataset.kind = "warn";
      nodes.key.focus();
      return;
    }
    state.probing = true;
    nodes.probe.disabled = true;
    nodes.probeResult.textContent = "测试中…";
    nodes.probeResult.dataset.kind = "";
    try {
      const result = await api.request("/api/model/probe", {
        method: "POST",
        body: { provider: spec.id, model: nodes.modelInput.value.trim() },
      });
      if (result.ok) {
        nodes.probeResult.textContent = `连通 · ${result.latencyMs}ms`;
        nodes.probeResult.dataset.kind = "ok";
        toast(`${spec.label} 可用（${result.model}）`, "info");
      } else {
        nodes.probeResult.textContent = result.message || "不可用";
        nodes.probeResult.dataset.kind = "err";
      }
    } catch (err) {
      nodes.probeResult.textContent = err.message || "测试失败";
      nodes.probeResult.dataset.kind = "err";
    } finally {
      state.probing = false;
      nodes.probe.disabled = false;
    }
  }

  // ---------------------------------------------------------------- 事件
  nodes.toggle.addEventListener("change", () => {
    state.enabled = nodes.toggle.checked;
    saveUi({ [ENABLED_STORAGE_KEY]: state.enabled });
    if (state.enabled) load();
    else {
      nodes.key.value = "";
      api.setModelChoice({ key: null, pinned: false });
      nodes.probeResult.textContent = "未测试";
      nodes.probeResult.dataset.kind = "";
    }
    sync();
  });

  nodes.provider.addEventListener("change", () => {
    state.provider = nodes.provider.value;
    const spec = current();
    state.model = spec?.defaultModel || "";
    saveUi({ [PROVIDER_STORAGE_KEY]: state.provider, [MODEL_STORAGE_KEY]: state.model });
    renderModels();
    renderHint();
    nodes.probeResult.textContent = "未测试";
    nodes.probeResult.dataset.kind = "";
    sync();
  });

  nodes.modelInput.addEventListener("change", () => {
    state.model = nodes.modelInput.value.trim();
    saveUi({ [MODEL_STORAGE_KEY]: state.model });
    sync();
  });

  let hadKey = false;
  nodes.key.addEventListener("input", () => {
    const has = Boolean(nodes.key.value.trim());
    api.setModelChoice({ key: nodes.key.value });
    // 只在「有没有 Key」发生变化时重算 pin 与标签：
    // 否则填完 Key 仍处于未 pin 状态，用户以为在用自家模型、其实走的是服务端。
    if (has !== hadKey) {
      hadKey = has;
      sync();
    }
    if (nodes.probeResult.dataset.kind === "err") {
      nodes.probeResult.textContent = "未测试";
      nodes.probeResult.dataset.kind = "";
    }
  });

  nodes.eye.addEventListener("click", () => {
    const hidden = nodes.key.type === "password";
    nodes.key.type = hidden ? "text" : "password";
    nodes.eye.textContent = hidden ? "隐藏" : "显示";
  });

  nodes.probe.addEventListener("click", probe);

  // 首次打开设置时再拉目录：不拖慢首屏
  document.querySelector('[data-settings-open], #settingsBtn, #meBtn')?.addEventListener("click", load);
  nodes.toggle.addEventListener("focus", load);

  refreshLabel();
  if (state.enabled) load();

  return { load, label, refreshLabel };
}
