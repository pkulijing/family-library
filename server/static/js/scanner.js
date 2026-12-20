import { isValidIsbn13 } from "./isbn.js";

const DEBOUNCE_MS = 2000;
const NATIVE_POLL_MS = 120;

export class IsbnScanner {
  constructor({ videoEl, fallbackContainerId, onDetected, onStateChange, onError }) {
    this.videoEl = videoEl;
    this.fallbackContainerId = fallbackContainerId;
    this.onDetected = onDetected;
    this.onStateChange = onStateChange || (() => {});
    this.onError = onError || (() => {});

    this.mode = null; // "native" | "fallback"
    this.running = false;
    this.paused = false;
    this.stream = null;
    this.track = null;
    this.torchSupported = false;
    this.torchOn = false;
    this.detector = null;
    this.pollTimer = null;
    this.detecting = false;
    this.html5QrCode = null;
    this.lastIsbn = "";
    this.lastDetectedAt = 0;
  }

  async _canUseNativeBarcodeDetector() {
    if (!("BarcodeDetector" in window)) {
      return false;
    }
    try {
      if (typeof window.BarcodeDetector.getSupportedFormats === "function") {
        const formats = await window.BarcodeDetector.getSupportedFormats();
        return Array.isArray(formats) && formats.includes("ean_13");
      }
      return true;
    } catch {
      return false;
    }
  }

  _emitState() {
    this.onStateChange({
      running: this.running,
      paused: this.paused,
      mode: this.mode,
      torchSupported: this.torchSupported,
      torchOn: this.torchOn,
    });
  }

  _handleRawCandidate(rawValue) {
    if (this.paused || !this.running) {
      return;
    }
    const value = String(rawValue || "").trim();
    if (!isValidIsbn13(value)) {
      return;
    }
    const now = Date.now();
    if (value === this.lastIsbn && now - this.lastDetectedAt < DEBOUNCE_MS) {
      return;
    }
    const accepted = this.onDetected(value);
    if (accepted === false) {
      return;
    }
    this.lastIsbn = value;
    this.lastDetectedAt = now;
    if (navigator.vibrate) {
      navigator.vibrate(40);
    }
  }

  async start() {
    if (this.running) {
      return;
    }

    if (!window.isSecureContext) {
      this.onError(
        "当前不是安全连接（HTTPS），手机浏览器禁止调用摄像头。请通过 tailscale serve（HTTPS）或 localhost 访问，或直接使用下方手动输入 ISBN。"
      );
      return;
    }

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      this.onError("当前浏览器不支持摄像头扫码，请使用下方手动输入 ISBN。");
      return;
    }

    const useNative = await this._canUseNativeBarcodeDetector();
    if (useNative) {
      await this._startNative();
      return;
    }

    if (typeof window.Html5Qrcode === "function") {
      await this._startFallback();
      return;
    }

    this.onError("当前浏览器缺少条码识别引擎，且兼容库未加载。请改用 Chrome（Android）或直接输入 ISBN。");
  }

  async _startNative() {
    try {
      this.detector = new window.BarcodeDetector({ formats: ["ean_13"] });
      this.stream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: { ideal: "environment" },
          width: { ideal: 1920 },
          height: { ideal: 1080 },
        },
        audio: false,
      });

      this.videoEl.srcObject = this.stream;
      await this.videoEl.play();

      this.track = this.stream.getVideoTracks()[0] || null;
      if (this.track && typeof this.track.getCapabilities === "function") {
        const caps = this.track.getCapabilities();
        this.torchSupported = Boolean(caps && caps.torch);
        if (Array.isArray(caps?.focusMode) && caps.focusMode.includes("continuous")) {
          this.track.applyConstraints({ advanced: [{ focusMode: "continuous" }] }).catch(() => {});
        }
      }

      this.mode = "native";
      this.running = true;
      this.paused = false;
      this.torchOn = false;
      this._emitState();

      this.pollTimer = window.setInterval(() => this._pollNativeFrame(), NATIVE_POLL_MS);
    } catch (err) {
      await this.stop();
      this.onError(this._formatCameraError(err));
    }
  }

  async _pollNativeFrame() {
    if (!this.running || this.paused || this.detecting || !this.detector) {
      return;
    }
    if (this.videoEl.readyState < HTMLMediaElement.HAVE_CURRENT_DATA) {
      return;
    }
    this.detecting = true;
    try {
      const barcodes = await this.detector.detect(this.videoEl);
      for (const code of barcodes) {
        if (code?.rawValue) {
          this._handleRawCandidate(code.rawValue);
          if (this.paused) {
            break;
          }
        }
      }
    } catch {
      // Ignore single-frame detection hiccups.
    } finally {
      this.detecting = false;
    }
  }

  async _startFallback() {
    try {
      this.html5QrCode = new window.Html5Qrcode(this.fallbackContainerId, {
        verbose: false,
      });
      const formatsToSupport = [];
      if (window.Html5QrcodeSupportedFormats) {
        if (window.Html5QrcodeSupportedFormats.EAN_13 !== undefined) {
          formatsToSupport.push(window.Html5QrcodeSupportedFormats.EAN_13);
        }
        if (window.Html5QrcodeSupportedFormats.EAN_8 !== undefined) {
          formatsToSupport.push(window.Html5QrcodeSupportedFormats.EAN_8);
        }
      }
      await this.html5QrCode.start(
        { facingMode: "environment" },
        {
          fps: 10,
          qrbox: { width: 260, height: 140 },
          formatsToSupport: formatsToSupport.length ? formatsToSupport : undefined,
        },
        (decodedText) => this._handleRawCandidate(decodedText),
        () => {}
      );
      this.mode = "fallback";
      this.running = true;
      this.paused = false;
      this.torchSupported = false;
      this.torchOn = false;
      this._emitState();
    } catch (err) {
      await this.stop();
      this.onError(this._formatCameraError(err));
    }
  }

  _formatCameraError(err) {
    const name = err?.name || "";
    if (name === "NotAllowedError" || name === "PermissionDeniedError") {
      return "未获得摄像头权限，请在浏览器地址栏允许访问摄像头，或使用下方手动输入 ISBN。";
    }
    if (name === "NotFoundError" || name === "DevicesNotFoundError") {
      return "未检测到可用摄像头，请使用下方手动输入 ISBN 或外接扫码枪。";
    }
    return `无法启动摄像头：${err?.message || name || "未知错误"}`;
  }

  pause() {
    if (!this.running) return;
    this.paused = true;
    this._emitState();
  }

  resume() {
    if (!this.running) return;
    this.paused = false;
    this._emitState();
  }

  async toggleTorch() {
    if (!this.running || !this.torchSupported || !this.track) {
      return;
    }
    const next = !this.torchOn;
    try {
      await this.track.applyConstraints({ advanced: [{ torch: next }] });
      this.torchOn = next;
      this._emitState();
    } catch {
      this.torchSupported = false;
      this.torchOn = false;
      this._emitState();
    }
  }

  async stop() {
    if (this.pollTimer !== null) {
      window.clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
    this.detecting = false;

    if (this.html5QrCode) {
      try {
        await this.html5QrCode.stop();
      } catch {
        // Ignore stop error if not started.
      }
      try {
        this.html5QrCode.clear();
      } catch {
        // Ignore clear error.
      }
      this.html5QrCode = null;
    }

    if (this.stream) {
      for (const track of this.stream.getTracks()) {
        track.stop();
      }
      this.stream = null;
    }
    this.track = null;
    this.videoEl.srcObject = null;
    this.detector = null;
    this.running = false;
    this.paused = false;
    this.torchSupported = false;
    this.torchOn = false;
    this.mode = null;
    this._emitState();
  }
}
