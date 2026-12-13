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
  constructor({ api, store, els }) {
    this.api = api;
    this.store = store;
    this.els = els;
    this.session = null;
    this.nodes = new Map();
    this.media = new CallMedia();
    this.source = "local";
    this.busy = false;
    this.voiceOn = false;

    this.els.startBtn.addEventListener("click", () => this.start());
    this.els.sendBtn.addEventListener("click", () => this.send());
    this.els.useLocalBtn.addEventListener("click", () => this.useLocalResume());
    this.els.togglePasteBtn.addEventListener("click", () => this.togglePaste());
    this.els.deviceBtn.addEventListener("click", () => this.toggleMedia());
    this.els.leaveBtn.addEventListener("click", () => this.leave());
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
      this.els.resumeMeta.textContent = `当前简历 · ${modules.length} 个模块 · 修订 v${this.store.doc.revision ?? 0} · ${text.length} 字`;
      this.els.resumePreview.textContent = text.slice(0, 240) + (text.length > 240 ? "…" : "");
    } else {
      this.els.resumeMeta.textContent = "当前简历还是空的";
      this.els.resumePreview.textContent = "可以先用左边对话写一段经历，或点「粘贴一份简历文本」。";
    }
    this.els.useLocalBtn.disabled = !text.trim();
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
      toast("当前简历是空的：先说一段经历，或粘贴一份", "warn");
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
      this.els.resumeText.focus();
      this.els.resumeMeta.textContent = "将用下面粘贴的文本作为素材";
      this.els.resumePreview.textContent = "";
    } else if (this.source === "paste") {
      this.source = "local";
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
    } else {
      if (!this.resumeText().trim()) {
        toast("面试需要一份简历：先写一段经历，或粘贴一份", "warn");
        return;
      }
      payload.document = this.store.doc;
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
    this.els.setup.hidden = true;
    this.els.call.hidden = false;
    const label = [session.company, session.role].filter(Boolean).join(" · ");
    this.els.callMeta.textContent = label || session.targetJob || "目标岗位未填写";
    this.els.thread.replaceChildren();
    this.els.report.replaceChildren();
    this.nodes = new Map();
    this.els.call.scrollIntoView({ block: "nearest" });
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
        this.showAnswer(false);
        this.setSaying("面试结束，复盘在下面。");
        this.renderReport(result.report);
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
    this.els.setup.hidden = false;
    this.els.startBtn.textContent = "开始新一场";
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
      if (!session || session.state === "finished") {
        localStorage.removeItem(RESUME_CACHE_KEY);
        return;
      }
      this.session = session;
      this.enterCall(session);
      this.renderAll(session);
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
    const names = Object.fromEntries((this.session?.rubric || []).map((r) => [r.key, r.name]));
    const scores = (report.scores || []).map((item) =>
      el("div", { class: "hit" }, [
        el("div", { class: "hit-head" }, [
          el("strong", { text: names[item.dimension] || item.dimension || "维度" }),
          el("span", { class: "badge badge-partial", text: `${item.score ?? "-"} / 5` }),
        ]),
        item.basis ? el("span", { class: "evidence", text: "依据：" + item.basis }) : null,
        item.advice ? el("div", { class: "op-reason", text: "练习建议：" + item.advice }) : null,
      ])
    );
    const notes = (report.highlights || []).map((text) => el("p", { class: "hint", text: "· " + text }));
    const gaps = (report.gaps || []).map((text) => el("p", { class: "hint", text: "· " + text }));
    this.els.report.replaceChildren(
      el("h3", { class: "sub-head", text: "复盘（面试结束后才出现，不影响提问）" }),
      el("div", { class: "hit-list" }, scores),
      notes.length ? el("h3", { class: "sub-head", text: "说得好的地方" }) : null,
      ...notes,
      gaps.length ? el("h3", { class: "sub-head", text: "还缺什么" }) : null,
      ...gaps,
      el("p", { class: "disclaimer", text: report.disclaimer || "评分只基于本次问答文本，不构成录用判断。" })
    );
    this.els.report.scrollIntoView({ block: "nearest" });
  }
}
