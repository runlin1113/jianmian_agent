/* 导入：文件 → 暂存区 → 逐条合并。
 * 抽不到的内容保持空白，绝不用模型补一个"看起来合理"的学校名。 */

import { el, toast } from "./util.js";

export class Imports {
  constructor({ api, config, store, specs, els }) {
    this.api = api;
    this.config = config || {};
    this.store = store;
    this.specs = specs;
    this.els = els;
    this.draft = null;
    this.checked = new Set();
    this.bind();
    this.renderLimit();
  }

  /** 页数上限以服务端配置为准，别把数字写死在界面上 */
  renderLimit() {
    if (!this.els.limit) return;
    const pages = this.config.maxPdfPages;
    const mb = Math.round((this.config.maxUploadBytes || 0) / (1024 * 1024));
    const parts = [];
    if (mb) parts.push(`上限 ${mb} MB`);
    if (pages) parts.push(`PDF 最多 ${pages} 页`);
    parts.push("扫描件（图片型 PDF）抽不出文字，会提示你直接粘贴");
    this.els.limit.textContent = parts.join("，");
  }

  /** 解析失败的原因留在弹窗里，别只闪一下 toast */
  showError(message) {
    if (!this.els.error) return;
    this.els.error.textContent = message || "";
    this.els.error.hidden = !message;
  }

  bind() {
    this.els.dropzone.addEventListener("click", () => this.els.fileInput.click());
    this.els.fileInput.addEventListener("change", () => {
      const file = this.els.fileInput.files?.[0];
      if (file) this.upload(file);
      this.els.fileInput.value = "";
    });
    ["dragenter", "dragover"].forEach((type) =>
      this.els.dropzone.addEventListener(type, (event) => {
        event.preventDefault();
        this.els.dropzone.classList.add("is-over");
      })
    );
    ["dragleave", "drop"].forEach((type) =>
      this.els.dropzone.addEventListener(type, (event) => {
        event.preventDefault();
        this.els.dropzone.classList.remove("is-over");
      })
    );
    this.els.dropzone.addEventListener("drop", (event) => {
      const file = event.dataTransfer?.files?.[0];
      if (file) this.upload(file);
    });
    this.els.mergeBtn.addEventListener("click", () => this.merge());
    this.els.discardBtn.addEventListener("click", () => this.clear());
    this.els.manualBtn?.addEventListener("click", () => this.importText());
  }

  async importText() {
    const text = this.els.manualText?.value.trim() || "";
    if (text.length < 20) { this.showError("请粘贴至少 20 个字的简历文字"); return; }
    this.showError("");
    this.els.manualBtn.disabled = true;
    try {
      const draft = await this.api.post("/api/imports/text", { text });
      this.draft = draft;
      this.checked = new Set(draft.candidates.map((_, index) => index));
      this.render(draft);
      this.showError(draft.candidates.length ? "已按粘贴文本生成候选，请逐条核对后再合并。" : "没有识别出候选，请补充章节标题或手动录入。");
    } catch (err) { this.showError(err.message || "解析失败"); }
    finally { this.els.manualBtn.disabled = false; }
  }

  async upload(file) {
    if (!/\.(pdf|docx)$/i.test(file.name)) {
      toast("只支持 PDF 与 DOCX", "warn");
      return;
    }
    this.els.dropzone.classList.add("is-busy");
    this.showError("");
    try {
      const draft = await this.api.upload("/api/imports", file);
      this.draft = draft;
      this.checked = new Set(draft.candidates.map((_, index) => index));
      this.render(draft);
      if (draft.meta?.needsOcr) toast("这份文件文字很少，可能是扫描件，请逐条核对", "warn");
    } catch (err) {
      // 后端已经把原因写进 message，warnings 里可能还有引擎细节；
      // 只显示一句「导入失败」会让用户不知道该裁剪、解密还是粘贴。
      const message = err?.message || "导入失败";
      const extra = (err?.details?.warnings || []).find((w) => w && !message.includes(w));
      const full = extra ? `${message}；${extra}` : message;
      this.showError(full);
      toast(full, "error");
    } finally {
      this.els.dropzone.classList.remove("is-busy");
    }
  }

  render(draft) {
    const meta = draft.meta || {};
    this.els.meta.hidden = false;
    const bits = [
      `解析引擎：${meta.engine}`,
      `页数：${meta.pageCount || 1}`,
      `文本覆盖率：${Math.round((meta.textCoverage || 0) * 100)}%`,
      `候选模块：${draft.candidates.length}`,
    ];
    if (meta.twoColumnSuspected) bits.push("检测到疑似双栏，顺序可能需要手动调整");
    if (meta.needsOcr) bits.push("文字覆盖率低，建议直接粘贴或手工补全");
    this.els.meta.textContent = bits.join(" · ");

    this.els.candidates.replaceChildren();
    if (!draft.candidates.length) {
      this.els.candidates.append(
        el("p", { class: "hint", text: "没有识别出可用的模块。可以把原文粘到右侧对话框，我按内容整理。" })
      );
    }
    draft.candidates.forEach((candidate, index) => {
      const checkbox = el("input", { type: "checkbox", checked: true,
        "aria-label": `确认合并这个${this.specs[candidate.moduleType]?.zh || candidate.moduleType}候选` });
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) this.checked.add(index);
        else this.checked.delete(index);
      });
      const spec = this.specs[candidate.moduleType];
      const sourceText = (candidate.sourceBlockIds || [])
        .map((id) => draft.blocks.find((b) => b.id === id)?.text || "")
        .filter(Boolean)
        .join(" · ");
      const rows = (spec?.fields || Object.keys(candidate.data || {}).map(name => ({name,label:name,maxLength:2000})))
        .map((field) => {
          const key = field.name;
          const value = String(candidate.data?.[key] || "");
          const label = spec?.fields?.find((f) => f.name === key)?.label || key;
          const input = el("textarea", {class:"candidate-text", rows:value.includes("\n") ? 3 : 1,
            maxlength:field.maxLength || 2000, placeholder:`请核对或补充${label}`});
          // textarea 的 value 属性不会显示初始内容，必须写 DOM 属性，否则用户看到的候选字段是空的。
          input.value = value;
          input.addEventListener("input", () => { candidate.data[key] = input.value; });
          return el("label", {class:"import-field"}, [el("span", {text:label}), input]);
        });
      // 用 div 而不是 label 包卡片：嵌套 label 会让点输入框时误切换复选框，导致校对时把候选取消掉。
      this.els.candidates.append(
        el("div", { class: "candidate" }, [
          checkbox,
          el("div", { class: "candidate-main" }, [
            el("div", { class: "candidate-head" }, [
              spec?.zh || candidate.moduleType,
              el("span", { class: "conf", text: `把握度 ${Math.round((candidate.confidence || 0) * 100)}%` }),
            ]),
            el("div", {class:"import-fields"}, rows),
            el("div", {class:"candidate-note", text:`来源文字：${sourceText.slice(0, 600) || "未记录来源文字，请对照原简历逐项核对"}`}),
            candidate.note ? el("div", { class: "candidate-note", text: candidate.note }) : null,
          ]),
        ])
      );
    });
    this.els.actions.hidden = !draft.candidates.length;
  }

  merge() {
    if (!this.draft) return;
    const chosen = this.draft.candidates.filter((_, index) => this.checked.has(index));
    if (!chosen.length) {
      toast("至少选一条", "warn");
      return;
    }
    let added = 0;
    let filled = 0;
    this.store.commit((doc) => {
      for (const candidate of chosen) {
        const spec = this.specs[candidate.moduleType];
        if (!spec) continue;
        if (!spec.multiple) {
          const existing = doc.modules.find((m) => m.type === candidate.moduleType);
          if (existing) {
            for (const [key, value] of Object.entries(candidate.data)) {
              if (!String(value).trim()) continue;
              if (!String(existing.data[key] || "").trim()) {
                existing.data[key] = value;
                filled += 1;
              }
            }
            continue;
          }
        }
        const order = doc.modules.length ? Math.max(...doc.modules.map((m) => m.order || 0)) + 1 : 1;
        const data = {};
        for (const field of spec.fields) data[field.name] = String(candidate.data[field.name] || "");
        if (!Object.values(data).some((v) => v.trim())) continue;
        doc.modules.push({
          id: `mod-${Math.random().toString(16).slice(2, 9)}`,
          type: candidate.moduleType,
          order,
          collapsed: true,
          data,
        });
        added += 1;
      }
    }, "import-merge");

    toast(`已合并：新增 ${added} 个模块，补全 ${filled} 个字段`, "info");
    this.clear();
  }

  clear() {
    this.draft = null;
    this.checked.clear();
    this.els.candidates.replaceChildren();
    if (this.els.manualText) this.els.manualText.value = "";
    this.els.meta.hidden = true;
    this.els.actions.hidden = true;
    this.showError("");
  }
}
