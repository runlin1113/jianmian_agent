/* 模拟面试：简历素材 + 明确岗位目标 + 视频通话式多轮问答 + 可解释复盘。
 *
 * 三条产品约束（不要为了"好用"改回去）：
 * 1. 面试官只提问，不给作答提示、不给示范答案——提示会让人背答案；
 * 2. 跨轮记忆来自候选人自己的原句，只用于前后呼应，不写进简历、不当能力证明；
 * 3. 音视频只在本机使用，服务端只收你点"提交回答"的文字。
 */

import { el, toast } from "./util.js";
import { CallMedia, mediaSupport } from "./media.js";

const STATE_TEXT = {
  preparing: "准备中",
  questioning: "提问中",
  awaiting_answer: "等你回答",
  probing: "追问中",
  summarizing: "总结中",
  finished: "已完成",
};

const RESUME_CACHE_KEY = "jianmian_interview_v1";
const SETUP_KEY = "jianmian_interview_setup_v1";

export class Interview {
  constructor({ api, store, specs, els }) {
    this.api = api;
    this.store = store;
    this.specs = specs || {};
    this.els = els;
    this.session = null;
    this.nodes = new Map();
    this.media = new CallMedia();
    // 面试素材必须由用户显式选择：当前简历 / 导入后使用 / 粘贴文本，不默认拿一份就开面。
    this.source = "";
    this.busy = false;
    this.voiceOn = false;
    this.candidates = [];
    this.candidateNodes = new Map();
    this.proposalState = null;

    this.els.startBtn.addEventListener("click", () => this.start());
    this.els.sendBtn.addEventListener("click", () => this.send());
    this.els.useLocalBtn.addEventListener("click", () => this.useLocalResume());
    this.els.togglePasteBtn.addEventListener("click", () => this.togglePaste());
    this.els.deviceBtn.addEventListener("click", () => this.toggleMedia());
    this.els.leaveBtn.addEventListener("click", () => this.leave());
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !this.els.call.hidden) this.leave();
    });
    this.els.voiceBtn.addEventListener("click", () => this.toggleVoice());
    this.els.answer.addEventListener("input", () => this.updateCounter());

    if (!mediaSupport.getUserMedia) this.els.deviceBtn.hidden = true;
    if (mediaSupport.speech) this.els.voiceBtn.hidden = false;

    this.restoreSetup();
    this.refreshResumeCard();
    if (this.store.subscribe) this.store.subscribe(() => this.refreshResumeCard());
    this.restore().catch(() => {});
  }

  // ------------------------------------------------------------ 简历素材
  resumeText() {
    const blocks = (this.store.doc.modules || [])
      .map((mod) => Object.values(mod.data || {}).filter((v) => typeof v === "string" && v.trim()))
      .flat();
    return blocks.join("\n");
  }

  refreshResumeCard() {
    const modules = (this.store.doc.modules || []).filter((m) =>
      Object.values(m.data || {}).some((v) => typeof v === "string" && v.trim())
    );
    const text = this.resumeText();
    if (modules.length) {
      const chosen = this.source === "local" ? " · 已选作本场素材" : " · 点「用当前简历」或导入/粘贴后再开始";
      this.els.resumeMeta.textContent = `当前简历 · ${modules.length} 个模块 · 修订 v${this.store.doc.revision ?? 0} · ${text.length} 字${chosen}`;
      this.els.resumePreview.textContent = text.slice(0, 240) + (text.length > 240 ? "…" : "");
    } else {
      this.els.resumeMeta.textContent = "当前简历还是空的";
      this.els.resumePreview.textContent = "可以先用左边对话写一段经历，或点「导入简历文件」/「粘贴一份简历文本」。";
    }
    this.els.useLocalBtn.disabled = !text.trim();
    this.els.useLocalBtn.textContent = this.source === "local" ? "已选用当前简历" : "用当前简历";
    this.els.useLocalBtn.classList.toggle("is-on", this.source === "local");
  }

  restoreSetup() {
    try {
      const saved = JSON.parse(localStorage.getItem(SETUP_KEY) || "null");
      if (!saved) return;
      if (saved.company) this.els.company.value = saved.company;
      if (saved.role) this.els.role.value = saved.role;
      if (saved.jd) this.els.jd.value = saved.jd;
      if (saved.highlights) this.els.highlights.value = saved.highlights;
    } catch {
      localStorage.removeItem(SETUP_KEY);
    }
  }

  saveSetup(company, role, jd, highlights) {
    // 只留岗位信息，不留简历正文和任何录音
    try {
      localStorage.setItem(SETUP_KEY, JSON.stringify({ company, role, jd, highlights: highlights.join("\n") }));
    } catch {
      /* 隐私模式写不了就算了 */
    }
  }

  useLocalResume() {
    if (!this.resumeText().trim()) {
      toast("当前简历是空的：先写一段经历，导入或粘贴一份", "warn");
      return;
    }
    this.source = "local";
    this.els.pasteWrap.hidden = true;
    this.els.resumeText.value = "";
    this.restoreSetup();
    this.refreshResumeCard();
    toast("这一场面试用当前简历");
  }

  togglePaste() {
    const opening = this.els.pasteWrap.hidden;
    this.els.pasteWrap.hidden = !opening;
    if (opening) {
      this.source = "paste";
      this.refreshResumeCard();
      this.els.resumeMeta.textContent = "将用下面粘贴的文本作为素材";
      this.els.resumePreview.textContent = "";
      this.els.resumeText.focus();
    } else if (this.source === "paste") {
      this.source = "";
      this.els.resumeText.value = "";
      this.restoreSetup();
      this.refreshResumeCard();
    }
  }

  // ------------------------------------------------------------ 设备
  async toggleMedia() {
    if (this.media.hasAudio || this.media.hasVideo) {
      this.media.close();
      this.voiceOn = false;
      this.els.voiceBtn.classList.remove("is-on");
      this.els.voiceBtn.textContent = "开始语音输入";
      this.els.deviceState.textContent = "未开启 · 只用文字答题也能面试";
      this.els.selfOff.hidden = false;
      this.els.level.style.width = "0%";
      return;
    }
    this.els.deviceBtn.disabled = true;
    try {
      const got = await this.media.open(this.els.video);
      this.media.onLevel = (level) => {
        this.els.level.style.width = `${Math.round(level * 100)}%`;
      };
      this.els.selfOff.hidden = got.video;
      this.els.deviceState.textContent = got.video
        ? "摄像头 + 麦克风已开启 · 只在本机使用，不上传"
        : "麦克风已开启（摄像头未授权）· 只在本机使用，不上传";
      this.els.deviceBtn.textContent = "关闭摄像头与麦克风";
      this.els.voiceBtn.hidden = !mediaSupport.speech;
    } catch (err) {
      this.els.selfOff.hidden = false;
      this.media.close();
      if (err && (err.name === "NotAllowedError" || err.name === "SecurityError")) {
        this.els.deviceState.textContent = "浏览器拒绝了权限 · 可以用地址栏的权限图标重新允许，或直接打字";
        toast("没有拿到摄像头/麦克风权限，本次用文字答题", "warn");
      } else if (err && err.message === "unsupported") {
        this.els.deviceState.textContent = "这个浏览器不支持调用设备 · 用文字答题";
      } else {
        this.els.deviceState.textContent = "没有找到可用设备 · 用文字答题";
        toast("设备打不开，本次用文字答题", "warn");
      }
    } finally {
      this.els.deviceBtn.disabled = false;
    }
  }

  toggleVoice() {
    if (!mediaSupport.speech) {
      toast("这个浏览器不支持语音转写，可以用输入法的语音键", "warn");
      return;
    }
    if (!this.media.hasAudio) {
      toast("先开启麦克风，再开语音输入", "warn");
      return;
    }
    if (this.voiceOn) {
      this.media.stopASR();
      this.voiceOn = false;
      this.els.voiceBtn.classList.remove("is-on");
      this.els.voiceBtn.textContent = "开始语音输入";
      return;
    }
    const started = this.media.startASR(
      this.els.answer.value,
      (text) => {
        this.els.answer.value = text;
        this.updateCounter();
      },
      (message) => {
        this.voiceOn = false;
        this.els.voiceBtn.classList.remove("is-on");
        this.els.voiceBtn.textContent = "开始语音输入";
        toast(message, "warn");
      }
    );
    if (started) {
      if (!this.voiceNoteShown) {
        this.voiceNoteShown = true;
        toast("语音转写用浏览器自带的识别能力，音频不经过简面服务端");
      }
      this.voiceOn = true;
      this.els.voiceBtn.classList.add("is-on");
      this.els.voiceBtn.textContent = "停止语音输入";
    } else {
      toast("语音转写没能启动，直接打字也可以", "warn");
    }
  }

  // ------------------------------------------------------------ 开始
  async start() {
    if (this.busy) return;
    const role = this.els.role.value.trim();
    const company = this.els.company.value.trim();
    const jd = this.els.jd.value.trim();
    const highlights = this.els.highlights.value
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean)
      .slice(0, 8);

    const payload = { company, role, jd, highlights, targetJob: role };
    if (this.source === "paste") {
      const text = this.els.resumeText.value.trim();
      if (text.length < 10) {
        toast("粘贴的简历太短了，至少贴一段经历", "warn");
        return;
      }
      payload.resumeText = text;
    } else if (this.source === "local") {
      if (!this.resumeText().trim()) {
        toast("面试需要一份简历：先写一段经历，导入或粘贴一份", "warn");
        return;
      }
      payload.document = this.store.doc;
    } else {
      // 导入合并后简历已更新，但需要用户点「用当前简历」确认用哪份素材再开始。
      toast("先选这一场用哪份简历：点「用当前简历」、「导入简历文件」或「粘贴一份简历文本」", "warn");
      this.els.useLocalBtn.focus();
      return;
    }
    if (!role) {
      toast("先写清楚投哪个岗位：没有岗位的问题都是空问题", "warn");
      this.els.role.focus();
      return;
    }

    this.saveSetup(company, role, jd, highlights);
    this.busy = true;
    this.els.startBtn.disabled = true;
    this.els.startBtn.textContent = "正在进入…";
    try {
      const session = await this.api.post("/api/interviews", payload);
      this.session = session;
      localStorage.setItem(
        RESUME_CACHE_KEY,
        JSON.stringify({ interviewId: session.interviewId, company, role })
      );
      this.enterCall(session);
      this.renderAll(session);
      const first = session.turns?.at(-1);
      this.setSaying(session.question || first?.question || "我们开始吧。");
      this.showAnswer(true);
      if (!this.media.hasAudio) {
        toast("麦克风没开：想语音作答，就点「开启摄像头与麦克风」", "warn");
      }
    } catch (err) {
      toast(err.message || "面试没能开始", "error");
    } finally {
      this.busy = false;
      this.els.startBtn.disabled = false;
      this.els.startBtn.textContent = "进入面试间";
    }
  }

  enterCall(session) {
    document.body.classList.add("iv-fullscreen");
    this.els.setup.hidden = true;
    this.els.call.hidden = false;
    const label = [session.company, session.role].filter(Boolean).join(" · ");
    this.els.callMeta.textContent = label || session.targetJob || "目标岗位未填写";
    this.els.thread.replaceChildren();
    this.els.report.replaceChildren();
    this.nodes = new Map();
    this.els.call.scrollIntoView({ block: "nearest" });
    requestAnimationFrame(() => this.els.answer.focus());
  }

  renderAll(session) {
    this.nodes = new Map();
    this.els.thread.replaceChildren();
    for (const turn of session.turns || []) {
      this.appendTurn(turn.turnId, turn.topicId, turn.question, turn.answer || "");
    }
    this.renderSession(session);
  }

  renderSession(session) {
    const progress = session.progress || {};
    const label = [session.company, session.role].filter(Boolean).join(" · ") || session.targetJob || "目标岗位";
    this.els.progress.textContent = [
      label,
      `${STATE_TEXT[progress.state] || progress.state || "-"}`,
      `主题 ${Math.min((progress.topicIndex || 0) + 1, progress.topicTotal || 1)}/${progress.topicTotal || 1}`,
      `已回答 ${progress.answered || 0} 题`,
    ].join(" · ");
    const notes = session.notes || [];
    if (notes.length) {
      this.els.memory.hidden = false;
      this.els.memory.textContent = `面试官记住了 ${notes.length} 条：${notes.at(-1).text.slice(0, 26)}…`;
    } else {
      this.els.memory.hidden = true;
    }
    const label2 = [session.company, session.role].filter(Boolean).join(" · ");
    if (label2) this.els.callMeta.textContent = label2;
    this.updateCounter();
  }

  // ------------------------------------------------------------ 对话
  appendTurn(turnId, topicId, question, answer) {
    const children = [];
    const topic = (this.session?.topics || []).find((t) => t.id === topicId);
    children.push(el("div", { class: "iv-topic", text: topic ? `面试官 · ${topic.name}` : "面试官" }));
    children.push(el("div", { class: "iv-q", text: question }));
    if (answer) children.push(el("div", { class: "iv-a", text: "你：" + answer }));
    const node = el("div", { class: "iv-turn" }, children);
    if (turnId) this.nodes.set(turnId, node);
    this.els.thread.append(node);
    this.els.thread.scrollTop = this.els.thread.scrollHeight;
    return node;
  }

  /** 把回答挂到那一问下面。问题卡片已经在提问时渲染过，不能再画一遍。 */
  attachAnswer(turnId, topicId, question, answer) {
    const node = turnId ? this.nodes.get(turnId) : null;
    if (node) {
      node.append(el("div", { class: "iv-a", text: "你：" + answer }));
      this.els.thread.scrollTop = this.els.thread.scrollHeight;
      return;
    }
    this.appendTurn(turnId, topicId, question, answer);
  }

  setSaying(question, asking = false) {
    this.els.saying.textContent = question;
    this.els.call.classList.toggle("is-speaking", Boolean(question) && !asking);
    this.els.call.classList.toggle("is-asking", asking);
  }

  showAnswer(on) {
    this.els.answerBox.hidden = !on;
    if (on) this.els.answer.focus();
  }

  updateCounter() {
    const length = this.els.answer.value.trim().length;
    this.els.counter.textContent = length ? `${length} 字` : "";
  }

  async send() {
    if (this.busy || !this.session) return;
    const answer = this.els.answer.value.trim();
    if (!answer) {
      toast("还没有内容：说一句或写一点再提交", "warn");
      return;
    }
    const turn = this.session.turns?.at(-1);
    if (!turn) return;
    this.busy = true;
    this.els.sendBtn.disabled = true;
    this.setSaying("面试官正在听…", true);
    try {
      const result = await this.api.post(`/api/interviews/${this.session.interviewId}/turns`, {
        turnId: turn.turnId,
        answer,
      });
      if (this.voiceOn) this.toggleVoice();
      this.attachAnswer(turn.turnId, turn.topicId, turn.question, answer);
      this.els.answer.value = "";
      this.session = result.session;
      this.renderSession(result.session);
      if (result.finished) {
        document.body.classList.remove("iv-fullscreen");
        this.els.call.hidden = true;
        this.media.close();
        this.els.setup.hidden = false;
        this.els.report.scrollIntoView({block:"nearest"});
        this.showAnswer(false);
        this.setSaying("面试结束，复盘在下面。");
        this.renderReport(result.report);
        this.loadCandidates();
        this.source = "";
        this.refreshResumeCard();
        localStorage.removeItem(RESUME_CACHE_KEY);
        toast("面试完成，已生成复盘");
      } else {
        const next = result.session.turns?.at(-1);
        const question = result.question || next?.question || "";
        this.appendTurn(next?.turnId, next?.topicId, question, "");
        this.setSaying(question);
        this.showAnswer(true);
      }
    } catch (err) {
      if (err.code === "turn_conflict") {
        toast("这一题已经在别处提交过了", "warn");
      } else {
        toast(err.message || "提交失败", "error");
      }
      this.setSaying(turn.question);
    } finally {
      this.busy = false;
      this.els.sendBtn.disabled = false;
    }
  }

  leave() {
    document.body.classList.remove("iv-fullscreen");
    if (this.media) this.media.close();
    this.voiceOn = false;
    this.els.voiceBtn.classList.remove("is-on");
    this.els.voiceBtn.textContent = "开始语音输入";
    this.els.level.style.width = "0%";
    this.els.selfOff.hidden = false;
    this.els.deviceBtn.textContent = "开启摄像头与麦克风";
    this.els.deviceState.textContent = "未开启 · 只用文字答题也能面试";
    this.showAnswer(false);
    this.setSaying("这一场先到这儿。", false);
    this.els.call.hidden = true;
    this.els.setup.hidden = false;
    this.els.startBtn.textContent = "开始新一场";
    this.source = "";
    this.refreshResumeCard();
    toast("已离开面试间，麦克风与摄像头已关闭");
  }

  async restore() {
    const raw = localStorage.getItem(RESUME_CACHE_KEY);
    if (!raw) return;
    let saved;
    try {
      saved = JSON.parse(raw);
    } catch {
      localStorage.removeItem(RESUME_CACHE_KEY);
      return;
    }
    if (!saved || !saved.interviewId) return;
    try {
      const session = await this.api.get(`/api/interviews/${saved.interviewId}`);
      if (!session) {
        localStorage.removeItem(RESUME_CACHE_KEY);
        return;
      }
      this.session = session;
      this.enterCall(session);
      this.renderAll(session);
      if (session.state === "finished") {
        localStorage.removeItem(RESUME_CACHE_KEY);
        this.showAnswer(false);
        this.setSaying("这一场面试已经结束，复盘在下面。");
        this.renderReport(session.report);
        this.loadCandidates();
        return;
      }
      const last = session.turns?.at(-1);
      if (last) {
        // 最后一问已经渲染过，只补一句提示，避免重复
        this.setSaying(last.question);
        this.showAnswer(!last.answer);
      }
      toast("已恢复上次没做完的面试");
    } catch {
      localStorage.removeItem(RESUME_CACHE_KEY);
    }
  }

  // ------------------------------------------------------------ 复盘
  renderReport(report) {
    if (!report) return;
    const meta = Object.fromEntries(
      (report.dimensions || this.session?.rubric || []).map((item) => [item.key, item])
    );
    const scores = (report.scores || []).map((item) => {
      const info = meta[item.dimension] || {};
      const insufficient = item.insufficient || item.score === null || item.score === undefined;
      const badge = el("span", {
        class: `badge ${insufficient ? "badge-missing" : item.score >= 4 ? "badge-matched" : "badge-partial"}`,
        text: insufficient ? "证据不足" : `${item.score} / 5`,
      });
      const evidence = (item.evidence || []).length
        ? el(
            "div",
            { class: "evidence-list" },
            (item.evidence || []).map((ev) =>
              el("div", { class: "evidence-quote" }, [
                el("b", { text: `第 ${ev.turnIndex || "?"} 轮回答` }),
                el("span", { text: "：" + ev.quote }),
              ])
            )
          )
        : el("span", { class: "evidence", text: "本次回答里没有找到可引用的原句" });
      return el("div", { class: "hit" }, [
        el("div", { class: "hit-head" }, [
          el("strong", { text: item.name || info.name || item.dimension || "维度" }),
          badge,
          item.confidence === "low" && !insufficient
            ? el("span", { class: "badge badge-partial", text: "低置信" })
            : null,
        ]),
        item.criterion || info.criterion
          ? el("p", { class: "scale-criterion", text: "标准：" + (item.criterion || info.criterion) })
          : null,
        item.basis ? el("span", { class: "evidence", text: "本次依据：" + item.basis }) : null,
        evidence,
        item.note ? el("p", { class: "jd-note", text: item.note }) : null,
        item.advice ? el("div", { class: "op-reason", text: "下一场可以试：" + item.advice }) : null,
      ]);
    });
    const notes = (report.highlights || []).map((text) => el("p", { class: "hint", text: "· " + text }));
    const gaps = (report.gaps || []).map((text) => el("p", { class: "hint", text: "· " + text }));
    this.els.report.replaceChildren(
      el("h3", { class: "sub-head", text: "复盘（面试结束后才出现，不影响提问）" }),
      el("p", {
        class: "hint",
        text: "每一项都给出评分标准与你的原句；证据不足时不会硬打分。分数只描述这几段回答，不是录用概率或能力认证。",
      }),
      el("div", { class: "hit-list" }, scores),
      notes.length ? el("h3", { class: "sub-head", text: "说得好的地方" }) : null,
      ...notes,
      gaps.length ? el("h3", { class: "sub-head", text: "还缺什么" }) : null,
      ...gaps,
      el("p", { class: "disclaimer", text: report.disclaimer || "评分只基于本次问答文本，不构成录用判断。" })
    );
    this.els.report.scrollIntoView({ block: "nearest" });
  }

  // ------------------------------------------------------------ 复盘 → 简历
  moduleTitle(module) {
    const spec = this.specs?.[module.type];
    const field = spec?.titleField;
    const value = field ? String(module.data?.[field] || "").trim() : "";
    if (value) return value;
    for (const item of spec?.fields || []) {
      const text = String(module.data?.[item.name] || "").trim();
      if (text && item.kind !== "image") return text.slice(0, 18);
    }
    return spec?.zh || module.type;
  }

  editableTargets() {
    const out = [];
    for (const module of this.store.doc.modules || []) {
      const spec = this.specs?.[module.type];
      if (!spec) continue;
      for (const field of spec.fields || []) {
        if (!["desc", "eval", "skills", "course", "level"].includes(field.name)) continue;
        if (!["guarded", "open"].includes(field.policy)) continue;
        out.push({
          value: `${module.id}::${field.name}`,
          label: `${spec.zh} · ${this.moduleTitle(module)} · ${field.label}`,
        });
      }
    }
    return out;
  }

  async loadCandidates() {
    if (!this.session?.interviewId) return;
    if (!this.els.writeback) return;
    this.candidates = [];
    this.candidateNodes = new Map();
    this.proposalState = null;
    this.els.writeback.replaceChildren(
      el("p", { class: "hint", text: "正在整理这场面试里可以补进简历的内容…" })
    );
    try {
      const result = await this.api.post(`/api/interviews/${this.session.interviewId}/candidates`, {
        document: this.store.doc,
      });
      this.candidates = result.candidates || [];
      this.renderCandidates(result.note);
    } catch (err) {
      this.els.writeback.replaceChildren(
        el("p", { class: "hint", text: "读取面试素材失败：" + err.message })
      );
    }
  }

  renderCandidates(note) {
    if (!this.candidates.length) {
      this.els.writeback.replaceChildren(
        el("h3", { class: "sub-head", text: "把面试里的细节补回简历" }),
        el("p", {
          class: "hint",
          text: "这场面试里没有识别到可以补进简历的具体内容。可以再答一轮带动作和结果的例子，或直接在工作台手改。",
        })
      );
      return;
    }
    const targets = this.editableTargets();
    const cards = this.candidates.map((candidate) => {
      const checkbox = el("input", { type: "checkbox", checked: true });
      const select = candidate.needsTarget
        ? el(
            "select",
            { class: "select-field" },
            [
              el("option", { value: "", text: "先选目标模块/字段（不选则只作素材）" }),
              ...targets.map((target) => el("option", { value: target.value, text: target.label })),
            ]
          )
        : el("span", {
            class: "evidence",
            text: `目标：${candidate.moduleLabel || candidate.moduleType || ""} · ${candidate.fieldLabel || candidate.field || ""}`,
          });
      const textarea = el("textarea", {
        class: "candidate-text",
        rows: "3",
        maxlength: "2000",
      });
      textarea.value = candidate.suggestedText || candidate.text;
      if (candidate.needsTarget && select.tagName === "SELECT") {
        // 选了目标之后，编辑框显示「该字段写入后的完整内容」，避免误以为会覆盖原文
        select.addEventListener("change", () => {
          const raw = select.value;
          if (!raw) {
            textarea.value = candidate.text;
            return;
          }
          const [moduleId, field] = raw.split("::");
          const module = (this.store.doc.modules || []).find((item) => item.id === moduleId);
          const current = String(module?.data?.[field] || "").trim();
          textarea.value = current ? `${current}\n${candidate.text}` : candidate.text;
        });
      }
      const precheck = el("p", {
        class: "jd-note",
        text: candidate.precheck?.ok
          ? ""
          : "事实守卫提示：" + (candidate.precheck?.violations || []).map((v) => v.detail).join("；"),
      });
      if (!candidate.precheck?.ok) precheck.classList.add("is-warn");
      const node = el("div", { class: "hit iv-candidate" }, [
        el("div", { class: "hit-head" }, [
          checkbox,
          el("strong", { text: `第 ${candidate.turnIndex} 轮 · ${this.topicName(candidate.topicId)}` }),
          el("span", { class: `badge badge-${candidate.confidence === "high" ? "matched" : "partial"}`, text: candidate.confidence === "high" ? "可定位" : "需选目标" }),
        ]),
        el("div", { class: "evidence-quote" }, [
          el("b", { text: "你的原话" }),
          el("span", { text: "：" + candidate.quote }),
        ]),
        select,
        el("span", { class: "evidence", text: "写入该字段后的完整内容（可改）" }),
        textarea,
        precheck,
        el("p", { class: "jd-note", text: candidate.reason || "" }),
      ]);
      this.candidateNodes.set(candidate.candidateId, { checkbox, select, textarea });
      return node;
    });

    const generate = el("button", {
      class: "agent-btn",
      type: "button",
      text: "生成修改提案（勾选项）",
      onclick: () => this.generateProposals(),
    });

    this.els.writeback.replaceChildren(
      el("h3", { class: "sub-head", text: "把面试里的细节补回简历" }),
      el("p", {
        class: "hint",
        text: note || "候选全部来自你的回答原话；选好目标字段、改好措辞后先生成提案，再逐项确认。",
      }),
      el("div", { class: "hit-list" }, cards),
      el("div", { class: "row-actions" }, [generate]),
      el("p", {
        class: "disclaimer",
        text: "不会自动写入简历：必须生成提案并点「采纳选中项」；数字/日期如果简历里没有，事实守卫会拦下。",
      })
    );
  }

  topicName(topicId) {
    return (this.session?.topics || []).find((topic) => topic.id === topicId)?.name || "面试回答";
  }

  async generateProposals() {
    if (this.busy) return;
    const items = [];
    for (const [candidateId, node] of this.candidateNodes) {
      if (!node.checkbox.checked) continue;
      const raw = node.select && node.select.tagName === "SELECT" ? node.select.value : "";
      const [moduleId, field] = raw ? raw.split("::") : ["", ""];
      items.push({
        candidateId,
        ...(moduleId ? { moduleId, field } : {}),
        text: node.textarea.value.trim(),
      });
    }
    if (!items.length) {
      toast("至少勾选一条想补进简历的内容", "warn");
      return;
    }
    this.busy = true;
    try {
      const result = await this.api.post(`/api/interviews/${this.session.interviewId}/proposals`, {
        document: this.store.doc,
        items,
      });
      this.renderProposal(result);
    } catch (err) {
      if (err.code === "no_proposal_items") {
        const reasons = (err.details?.skipped || []).map((item) => item.reason).join("；");
        toast(reasons || err.message, "warn");
      } else {
        toast(err.message || "生成提案失败", "error");
      }
    } finally {
      this.busy = false;
    }
  }

  renderProposal(result) {
    const proposal = result.proposal || {};
    const ops = proposal.operations || [];
    const checks = [];
    const list = el("div", { class: "msg-card-body" });
    ops.forEach((op) => {
      const checkbox = el("input", { type: "checkbox", checked: true });
      checks.push(checkbox);
      list.append(
        el("label", { class: "op" }, [
          checkbox,
          el("div", { class: "op-diff" }, [
            el("div", { class: "op-label", text: opLabel(op, this.store.doc, this.specs) }),
            el("div", { class: "op-before", text: op.before || "（原来为空）" }),
            el("div", { class: "op-after", text: op.after || "" }),
            op.reason ? el("div", { class: "op-reason", text: op.reason }) : null,
          ]),
        ])
      );
    });
    const skipped = (result.skipped || []).filter((item) => item.reason);
    if (skipped.length) {
      list.append(
        el("p", { class: "hint", text: "没有生成提案的条目：" + skipped.map((item) => item.reason).join("；") })
      );
    }
    const accept = el("button", {
      class: "agent-btn",
      type: "button",
      text: "采纳选中项",
      onclick: () => this.acceptProposal(result.runId, ops, checks, card),
    });
    const reject = el("button", {
      class: "tool",
      type: "button",
      text: "全部放弃",
      onclick: () => this.rejectProposal(result.runId, card),
    });
    const card = el("div", { class: "msg-card iv-proposal" }, [
      el("div", { class: "msg-card-head", text: proposal.summary || "面试复盘修改提案" }),
      list,
      el("p", { class: "hint", text: "提案 30 分钟内有效；如果你在别处改过简历，需要重新生成。" }),
      el("div", { class: "msg-card-foot" }, [accept, reject]),
    ]);
    this.proposalState = { runId: result.runId, ops };
    this.els.writeback.append(card);
    card.scrollIntoView({ block: "nearest" });
  }

  async acceptProposal(runId, ops, checks, card) {
    if (this.busy) return;
    const indexes = ops.map((_, index) => index).filter((index) => checks[index].checked);
    if (ops.length && !indexes.length) {
      toast("至少选择一项", "warn");
      return;
    }
    this.busy = true;
    try {
      const result = await this.api.post(`/api/runs/${runId}/decisions`, {
        kind: "proposal",
        action: "accept",
        document: this.store.doc,
        opIndexes: ops.length ? indexes : null,
      });
      if (result.applied && result.document) {
        this.store.replace(result.document, "interview-proposal");
        const revision = result.revision ?? result.document.revision;
        toast(`已写入 ${indexes.length} 处，版本 v${revision}`);
        card.querySelectorAll("button").forEach((button) => {
          button.disabled = true;
        });
        card.append(
          el("p", {
            class: "hint",
            text: "已应用。若还想补别的内容，重新点「生成修改提案」；候选会按新简历重算。",
          })
        );
        (result.warnings || []).forEach((warning) => toast(warning.detail || warning.kind, "warn"));
      } else {
        toast("已放弃这批修改，简历没有变化");
        card.querySelectorAll("button").forEach((button) => {
          button.disabled = true;
        });
      }
    } catch (err) {
      if (err.code === "revision_conflict" || err.code === "candidate_mismatch") {
        toast("简历在生成提案后又被改过，这份提案已失效，请重新生成", "warn");
      } else if (err.code === "proposal_expired") {
        toast("提案已过期（30 分钟），请重新生成", "warn");
      } else if (err.code === "fact_guard_failed") {
        const details = (err.details?.violations || []).map((item) => item.detail).join("；");
        toast(details || "这批内容会新增简历里没有的数字或日期，已被事实守卫拦下，请先修改措辞", "error");
      } else {
        toast(err.message || "采纳失败", "error");
      }
    } finally {
      this.busy = false;
    }
  }

  async rejectProposal(runId, card) {
    try {
      await this.api.post(`/api/runs/${runId}/decisions`, { kind: "proposal", action: "reject" });
      toast("已放弃这批修改，简历没有变化");
      card.querySelectorAll("button").forEach((button) => {
        button.disabled = true;
      });
    } catch (err) {
      toast(err.message || "放弃失败", "error");
    }
  }
}

function opLabel(op, doc, specs) {
  const module = (doc.modules || []).find((item) => item.id === op.moduleId);
  const spec = specs?.[module?.type];
  const field = spec?.fields?.find((item) => item.name === op.field);
  const moduleName = spec?.zh || module?.type || "简历模块";
  return `${moduleName} · ${field?.label || op.field || ""}`;
}

