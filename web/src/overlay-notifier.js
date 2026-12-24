import { buildPlanOverlays, overlaySummaryLabel } from "./plan-overlay-projection.js";

const DEFAULT_STABILITY_MS = 1_500;

export class ActiveOverlayNotifier {
  constructor({
    notify,
    playSound,
    renderStatus = () => {},
    now = () => Date.now(),
    setTimeoutFn = globalThis.setTimeout?.bind(globalThis),
    clearTimeoutFn = globalThis.clearTimeout?.bind(globalThis),
    stabilityMs = DEFAULT_STABILITY_MS
  }) {
    this.notify = notify;
    this.playSound = playSound;
    this.renderStatus = renderStatus;
    this.now = now;
    this.setTimeoutFn = setTimeoutFn;
    this.clearTimeoutFn = clearTimeoutFn;
    this.stabilityMs = stabilityMs;
    this.firstSeenAt = new Map();
    this.pendingNotificationIds = new Set();
    this.notifiedIds = new Set();
    this.timer = null;
    this.latestState = null;
    this.hasSynced = false;
  }

  sync({ timeframe, overlays = null, recommendations = [], virtualTrades = [], visibility = {} }) {
    this.latestState = {
      timeframe,
      overlays,
      recommendations,
      virtualTrades,
      visibility
    };
    this.flush(this.now());
  }

  prime({ timeframe, overlays = null, recommendations = [], virtualTrades = [], visibility = {} }) {
    const now = this.now();
    this.latestState = {
      timeframe,
      overlays,
      recommendations,
      virtualTrades,
      visibility
    };
    const current = activeOverlayEvents(this.latestState);
    const allActive = allActiveOverlayEvents(this.latestState);
    this.trackActiveEvents({ current: [], allActive, now });
    this.renderStatus("");
    this.scheduleNextFlush(current, now);
    this.hasSynced = true;
  }

  flush(now) {
    if (!this.latestState) {
      return;
    }
    const current = activeOverlayEvents(this.latestState);
    const allActive = allActiveOverlayEvents(this.latestState);
    this.trackActiveEvents({ current, allActive, now });
    const stable = current.filter((event) => this.isStable(event, now));

    this.renderStatus(activeOverlayStatusMessage(stable));
    for (const event of stable) {
      if (this.pendingNotificationIds.has(event.id) && !this.notifiedIds.has(event.id)) {
        this.notify(event.message);
        this.playSound(event);
        this.notifiedIds.add(event.id);
        this.pendingNotificationIds.delete(event.id);
      }
    }
    this.scheduleNextFlush(current, now);
    this.hasSynced = true;
  }

  trackActiveEvents({ current, allActive, now }) {
    const allIds = new Set(allActive.map((event) => event.id));
    for (const id of [...this.firstSeenAt.keys()]) {
      if (!allIds.has(id)) {
        this.firstSeenAt.delete(id);
        this.pendingNotificationIds.delete(id);
        this.notifiedIds.delete(id);
      }
    }
    const currentIds = new Set(current.map((event) => event.id));
    for (const event of allActive) {
      if (!this.firstSeenAt.has(event.id)) {
        this.firstSeenAt.set(event.id, now);
        if (this.hasSynced && currentIds.has(event.id)) {
          this.pendingNotificationIds.add(event.id);
        }
      }
    }
  }

  isStable(event, now) {
    const firstSeenAt = this.firstSeenAt.get(event.id);
    return firstSeenAt !== undefined && now - firstSeenAt >= this.stabilityMs;
  }

  scheduleNextFlush(current, now) {
    if (this.timer !== null && this.clearTimeoutFn) {
      this.clearTimeoutFn(this.timer);
      this.timer = null;
    }
    if (!this.setTimeoutFn) {
      return;
    }
    const pendingDelays = current
      .map((event) => this.stabilityMs - (now - (this.firstSeenAt.get(event.id) ?? now)))
      .filter((delay) => delay > 0);
    if (pendingDelays.length === 0) {
      return;
    }
    this.timer = this.setTimeoutFn(() => {
      this.timer = null;
      this.flush(this.now());
    }, Math.min(...pendingDelays));
  }
}

export function activeOverlayEvents({
  timeframe,
  overlays = null,
  recommendations = [],
  virtualTrades = [],
  visibility = {}
}) {
  return overlayEvents(projectOverlays({ overlays, recommendations, virtualTrades, visibility }))
    .filter((event) => event.timeframe === timeframe);
}

export function allActiveOverlayEvents({
  overlays = null,
  recommendations = [],
  virtualTrades = [],
  visibility = {}
}) {
  return overlayEvents(projectOverlays({ overlays, recommendations, virtualTrades, visibility }));
}

export function activeOverlayStatusMessage(events = []) {
  const labels = [];
  for (const event of events) {
    const label = overlaySummaryLabel(event.plan, event.direction);
    if (!labels.includes(label)) {
      labels.push(label);
    }
  }
  return labels.join(", ");
}

export function eventBelongsToTimeframe(event, activeTimeframe) {
  const eventTimeframe = event?.payload?.timeframe || event?.payload?.interval;
  return Boolean(eventTimeframe && eventTimeframe === activeTimeframe);
}

export function createOverlaySoundPlayer({ audioContextFactory = defaultAudioContextFactory } = {}) {
  let context = null;
  return () => {
    try {
      context ??= audioContextFactory();
      if (!context) {
        return;
      }
      const oscillator = context.createOscillator();
      const gain = context.createGain();
      oscillator.type = "sine";
      oscillator.frequency.value = 880;
      gain.gain.setValueAtTime(0.001, context.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.08, context.currentTime + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, context.currentTime + 0.18);
      oscillator.connect(gain);
      gain.connect(context.destination);
      oscillator.start();
      oscillator.stop(context.currentTime + 0.2);
    } catch {
      // Browsers can block audio until a user gesture; toast still carries the signal.
    }
  };
}

function projectOverlays({ overlays, recommendations, virtualTrades, visibility }) {
  return Array.isArray(overlays)
    ? overlays
    : buildPlanOverlays({ recommendations, virtualTrades, visibility });
}

function overlayEvents(overlays) {
  return overlays.map(overlayEvent).filter(Boolean);
}

function overlayEvent({ id, plan, timeframe, direction, label, action = "" }) {
  if (!plan || !timeframe || !direction) {
    return null;
  }
  return {
    id,
    plan,
    timeframe,
    direction,
    action,
    message: `${label || overlaySummaryLabel(plan, direction)} overlay active`
  };
}

function defaultAudioContextFactory() {
  const AudioContext = globalThis.AudioContext || globalThis.webkitAudioContext;
  return AudioContext ? new AudioContext() : null;
}
