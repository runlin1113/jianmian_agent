/* 岗位对齐面板：两条路分开走。
 *
 * 1. 粘贴 JD → 逐条对照（主路径）；
 * 2. 本地岗位样本 → 技能词匹配（课程样本，不代表市场）。
 *
 * 结论只描述「这份 JD / 这批样本」与「当前简历文本」，
 * 「未发现证据」一律解释为简历没写到，不当成候选人不会。
 */

import { el, toast } from "./util.js";

const CATEGORY_TEXT = { matched: "已有证据", partial: "部分相关", missing: "未发现证据" };
const JD_KEY = "jianmian_jd_text_v1";

export class Jobs {
  constructor({ api, store, els }) {
    this.api = api;
    this.store = store;
    this.els = els;
    this.els.matchBtn?.addEventListener("click", () => this.match());
    this.els.jdMatchBtn?.addEventListener("click", () => this.matchJd());
    this.els.jdClearBtn?.addEventListener("click", () => this.clearJd());
    this.restoreJd();
  }

  // ------------------------------------------------------------ JD
  restoreJd() {
    if (!this.els.jdText) return;
    try {
      const saved = localStorage.getItem(JD_KEY);
      if (saved) this.els.jdText.value = saved;
    } catch {
      /* 隐私模式写不了就算了 */
    }
  }

  saveJd(text) {
    try {
      localStorage.setItem(JD_KEY, text);
    } catch {
      /* 同上 */
    }
  }

  clearJd() {
    if (!this.els.jdText) return;
    this.els.jdText.value = "";
    this.saveJd("");
    this.els.jdResult?.replaceChildren();
  }

  async matchJd() {
    const jd = this.els.jdText.value.trim();
    if (jd.length < 20) {
      toast("JD 太短了：至少贴 20 个字，才能拆出可对照的要求", "warn");
      this.els.jdText.focus();
      return;
    }
    const job = (this.els.jobInput.value || "").trim() || this.store.doc.targetJob || "";
    if (job) this.store.setTargetJob(job);
    this.saveJd(jd);
    this.els.jdMatchBtn.disabled = true;
    this.els.jdResult.replaceChildren(el("p", { class: "hint", text: "正在把你的简历和这份 JD 逐条对照…" }));
    try {
      const report = await this.api.post("/api/jobs/jd", {
        targetJob: job,
        role: job,
        city: this.els.cityInput.value.trim(),
        jd,
        document: this.store.doc,
      });
      this.renderJd(report);
    } catch (err) {
      this.els.jdResult.replaceChildren(
        el("p", { class: "hint", text: "JD 对照失败：" + err.message }),
        err.details?.issues
          ? el("p", { class: "hint", text: err.details.issues.map((i) => `${i.path}：${i.reason}`).join("；") })
          : null
      );
    } finally {
      this.els.jdMatchBtn.disabled = false;
    }
  }

  renderJd(report) {
    const items = report.items || [];
    const counts = { matched: 0, partial: 0, missing: 0 };
    for (const item of items) counts[item.status] += 1;

    const stats = el("div", { class: "stat-row" }, [
      stat(items.length, "JD 要求"),
      stat(counts.matched, "已有证据"),
      stat(counts.partial, "部分相关"),
      stat(counts.missing, "未发现证据"),
    ]);

    const list = el(
      "div",
      { class: "hit-list" },
      items.map((item) =>
        el("div", { class: "hit" }, [
          el("div", { class: "hit-head" }, [
            el("strong", { class: "jd-requirement", text: item.requirement }),
            el("span", {
              class: `badge badge-${item.status}`,
              text: CATEGORY_TEXT[item.status] || item.status,
            }),
          ]),
          item.terms?.length
            ? el("span", { class: "evidence", text: "关键词：" + item.terms.join("、") })
            : null,
          evidenceList(item.evidence || []),
          el("div", { class: "op-reason", text: item.suggestion || "" }),
          item.note ? el("p", { class: "jd-note", text: item.note }) : null,
        ])
      )
    );

    const basis = el("div", { class: "meta-line" }, [
      el("div", { text: `分析方式：${report.method === "rules+model" ? "模型切词 + 规则对照" : "规则对照"}｜${report.requirementCount} 条要求｜${report.jdChars} 字 JD` }),
      report.modelNote ? el("div", { class: "hint", text: report.modelNote }) : null,
      el("div", { class: "hint", text: report.analysisBasis || "" }),
    ]);

    const limits = (report.limitations || []).length
      ? el("div", { class: "meta-line" }, [
          el("div", { text: "这份对照做不到的事：" }),
          ...report.limitations.map((text) => el("div", { class: "hint", text: "· " + text })),
        ])
      : null;

    this.els.jdResult.replaceChildren(
      stats,
      list,
      basis,
      limits,
      el("p", { class: "disclaimer", text: report.disclaimer || "" })
    );
  }

  // ------------------------------------------------------------ 本地样本
  async match() {
    const job = this.els.jobInput.value.trim() || this.store.doc.targetJob;
    if (!job) {
      toast("先填一个目标岗位", "warn");
      return;
    }
    this.store.setTargetJob(job);
    this.els.matchBtn.disabled = true;
    this.els.result.replaceChildren(el("p", { class: "hint", text: "正在对照岗位样本与你的原文…" }));
    try {
      const report = await this.api.post("/api/jobs/match", {
        targetJob: job,
        city: this.els.cityInput.value.trim(),
        document: this.store.doc,
        limit: 5,
      });
      this.render(report);
    } catch (err) {
      this.els.result.replaceChildren(el("p", { class: "hint", text: "分析失败：" + err.message }));
    } finally {
      this.els.matchBtn.disabled = false;
    }
  }

  render(report) {
    const counts = { matched: 0, partial: 0, missing: 0 };
    for (const hit of report.hits || []) counts[hit.category] += 1;

    const stats = el("div", { class: "stat-row" }, [
      stat(counts.matched, "已有证据"),
      stat(counts.partial, "部分相关"),
      stat(counts.missing, "暂无证据"),
      stat((report.citations || []).length, "岗位样本"),
    ]);

    const hits = el("div", { class: "hit-list" }, (report.hits || []).map((hit) =>
      el("div", { class: "hit" }, [
        el("div", { class: "hit-head" }, [
          el("strong", { text: hit.skill }),
          el("span", { class: `badge badge-${hit.category}`, text: CATEGORY_TEXT[hit.category] || hit.category }),
        ]),
        hit.resumeSpans?.length
          ? el("span", { class: "evidence", text: "简历原文：" + hit.resumeSpans[0] })
          : el("span", { class: "evidence", text: "简历里还没有对应表述" }),
        hit.suggestion ? el("div", { class: "op-reason", text: hit.suggestion }) : null,
      ])
    ));

    const sources = (report.citations || []).length
      ? el("div", { class: "meta-line" }, [
          el("div", { text: "样本来源：" }),
          ...report.citations.map((citation) =>
            el("div", {
              text: `· ${citation.role}｜${citation.city || "城市未知"}｜${citation.sourceName}${citation.isSample ? "（课程样本）" : ""}`,
            })
          ),
        ])
      : el("p", { class: "hint", text: "没有检索到岗位样本。可以把 JD 原文贴到上面，按原文逐条对照。" });

    this.els.result.replaceChildren(
      stats,
      hits,
      sources,
      el("p", { class: "disclaimer", text: report.disclaimer || "" })
    );
  }
}

function evidenceList(evidence) {
  if (!evidence.length) {
    return el("span", { class: "evidence", text: "简历里还没有对应表述" });
  }
  return el(
    "div",
    { class: "evidence-list" },
    evidence.map((item) =>
      el("div", { class: "evidence-quote" }, [
        el("b", { text: `${item.moduleZh} · ${item.moduleTitle} · ${item.fieldLabel}` }),
        el("span", { text: "：" + item.quote }),
      ])
    )
  );
}

function stat(value, label) {
  return el("div", { class: "stat" }, [el("b", { text: String(value) }), el("span", { text: label })]);
}
