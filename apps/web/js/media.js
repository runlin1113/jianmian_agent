/* 模拟视频面试的媒体层：摄像头 + 麦克风 + 音量电平 + 浏览器语音转写。
 *
 * 隐私边界（必须和 README / 界面口径一致）：
 * - 音视频只在浏览器里用，**不录制上传、不落盘**，简面服务端只收到你确认后提交的文字；
 * - 语音转写用浏览器自带的识别能力，音频是否离开本机由浏览器决定，不经过我们的服务端；
 * - 任何一步失败都只是降级（关摄像头 / 只开麦 / 纯打字），不阻断面试。
 */

const SR = window.SpeechRecognition || window.webkitSpeechRecognition || null;

export const mediaSupport = {
  getUserMedia: Boolean(navigator.mediaDevices && navigator.mediaDevices.getUserMedia),
  speech: Boolean(SR),
};

export class CallMedia {
  constructor() {
    this.stream = null;
    this.videoEl = null;
    this.audioCtx = null;
    this.analyser = null;
    this.timer = 0;
    this.onLevel = null;
    this.recognition = null;
    this.recognizing = false;
    this.asrBase = "";
    this.onTranscript = null;
    this.onAsrError = null;
  }

  get hasVideo() {
    return Boolean(this.stream && this.stream.getVideoTracks().some((t) => t.readyState === "live"));
  }

  get hasAudio() {
    return Boolean(this.stream && this.stream.getAudioTracks().some((t) => t.readyState === "live"));
  }

  /** 逐级降级：摄像头+麦克风 → 仅麦克风 → 交给调用方降级为纯文字。 */
  async open(videoEl) {
    if (!mediaSupport.getUserMedia) throw new Error("unsupported");
    this.videoEl = videoEl || this.videoEl;
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: true, video: { width: 640, height: 480 } });
    } catch (err) {
      if (err && (err.name === "NotAllowedError" || err.name === "SecurityError")) throw err;
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    }
    if (this.videoEl && this.hasVideo) {
      this.videoEl.srcObject = this.stream;
      this.videoEl.hidden = false;
      await this.videoEl.play().catch(() => {});
    }
    this._startMeter();
    return { video: this.hasVideo, audio: this.hasAudio };
  }

  _startMeter() {
    if (!this.stream || !this.stream.getAudioTracks().length) return;
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      this.audioCtx = new Ctx();
      const source = this.audioCtx.createMediaStreamSource(this.stream);
      this.analyser = this.audioCtx.createAnalyser();
      this.analyser.fftSize = 512;
      this.analyser.smoothingTimeConstant = 0.6;
      source.connect(this.analyser);
      const buf = new Uint8Array(this.analyser.fftSize);
      const tick = () => {
        if (!this.analyser) return;
        this.analyser.getByteTimeDomainData(buf);
        let sum = 0;
        for (let i = 0; i < buf.length; i += 1) {
          const v = (buf[i] - 128) / 128;
          sum += v * v;
        }
        const level = Math.min(1, Math.sqrt(sum / buf.length) * 4);
        if (this.onLevel) this.onLevel(level);
        this.timer = requestAnimationFrame(tick);
      };
      tick();
    } catch {
      /* 电平只是指示器，失败不影响面试 */
    }
  }

  // ---------------------------------------------------------------- 语音转写
  startASR(baseText, onText, onError) {
    if (!SR) return false;
    this.asrBase = baseText || "";
    this.onTranscript = onText;
    this.onAsrError = onError;
    const rec = new SR();
    rec.lang = "zh-CN";
    rec.continuous = true;
    rec.interimResults = true;
    let finalText = "";
    rec.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const result = event.results[i];
        if (result.isFinal) finalText += result[0].transcript;
        else interim += result[0].transcript;
      }
      if (this.onTranscript) this.onTranscript(this.asrBase + finalText + interim);
    };
    rec.onerror = (event) => {
      if (event.error === "not-allowed" || event.error === "service-not-allowed") {
        this.recognizing = false;
        if (this.onAsrError) this.onAsrError("浏览器拒绝了语音识别权限，改用打字");
      }
    };
    rec.onend = () => {
      if (this.recognizing) {
        this.asrBase += finalText;
        finalText = "";
        try {
          rec.start();
        } catch {
          this.recognizing = false;
        }
      }
    };
    this.recognition = rec;
    this.recognizing = true;
    try {
      rec.start();
      return true;
    } catch {
      this.recognizing = false;
      return false;
    }
  }

  stopASR() {
    this.recognizing = false;
    if (this.recognition) {
      try {
        this.recognition.stop();
      } catch {
        /* 已停止 */
      }
      this.recognition = null;
    }
    return this.recognizing;
  }

  close() {
    this.stopASR();
    cancelAnimationFrame(this.timer);
    this.timer = 0;
    this.analyser = null;
    if (this.audioCtx) {
      this.audioCtx.close().catch(() => {});
      this.audioCtx = null;
    }
    if (this.stream) {
      this.stream.getTracks().forEach((track) => track.stop());
      this.stream = null;
    }
    if (this.videoEl) {
      this.videoEl.srcObject = null;
      this.videoEl.hidden = true;
    }
    if (this.onLevel) this.onLevel(0);
  }
}
