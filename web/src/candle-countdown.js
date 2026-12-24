export class CandleCountdown {
  constructor(root, {
    now = () => Date.now(),
    setInterval = (handler, delay) => globalThis.setInterval(handler, delay),
    clearInterval = (id) => globalThis.clearInterval(id)
  } = {}) {
    this.root = root;
    this.now = now;
    this.setInterval = setInterval;
    this.clearInterval = clearInterval;
    this.intervalId = null;
    this.timeframe = "";
    this.closeTime = null;
    this.clear();
  }

  setActiveCandle(timeframe, candle) {
    const closeTime = Number(candle?.closeTime);
    if (!Number.isFinite(closeTime)) {
      this.clear();
      return;
    }
    this.timeframe = timeframe || "";
    this.closeTime = closeTime;
    this.#start();
    this.tick();
  }

  tick() {
    if (!Number.isFinite(this.closeTime)) {
      this.clear();
      return;
    }
    const remaining = this.closeTime - this.now();
    const value = formatCountdown(remaining);
    this.#write(value, remaining <= 0 ? "closing" : "running");
  }

  clear() {
    this.#stop();
    this.timeframe = "";
    this.closeTime = null;
    this.#write("--:--", "empty");
  }

  destroy() {
    this.clear();
  }

  #start() {
    if (this.intervalId !== null) {
      return;
    }
    this.intervalId = this.setInterval(() => this.tick(), 1000);
  }

  #stop() {
    if (this.intervalId === null) {
      return;
    }
    this.clearInterval(this.intervalId);
    this.intervalId = null;
  }

  #write(value, state) {
    this.root.value = value;
    this.root.textContent = value;
    this.root.dataset.state = state;
  }
}

export function formatCountdown(milliseconds) {
  const totalSeconds = Math.max(0, Math.ceil(milliseconds / 1000));
  const seconds = totalSeconds % 60;
  const totalMinutes = Math.floor(totalSeconds / 60);
  const minutes = totalMinutes % 60;
  const hours = Math.floor(totalMinutes / 60);
  if (hours > 0) {
    return `${pad(hours)}:${pad(minutes)}:${pad(seconds)}`;
  }
  return `${pad(totalMinutes)}:${pad(seconds)}`;
}

function pad(value) {
  return String(value).padStart(2, "0");
}
