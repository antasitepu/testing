const RESYNC_RETRY_BASE_MS = 1_000;
const RESYNC_RETRY_MAX_MS = 30_000;

export class MonitoringController {
  constructor({
    store,
    notifications,
    replay,
    symbol = null,
    fetchSnapshot,
    openStream,
    activeTimeframe,
    eventBelongsToActiveTimeframe,
    showNotifications,
    primeNotifier,
    render,
    refreshDashboard,
    guardNonFatal = (_scope, operation) => operation(),
    setTimeoutFn = globalThis.setTimeout?.bind(globalThis),
    clearTimeoutFn = globalThis.clearTimeout?.bind(globalThis),
    resyncRetryBaseMs = RESYNC_RETRY_BASE_MS,
    resyncRetryMaxMs = RESYNC_RETRY_MAX_MS
  }) {
    this.store = store;
    this.notifications = notifications;
    this.replay = replay;
    this.symbol = symbol;
    this.fetchSnapshot = fetchSnapshot;
    this.openStream = openStream;
    this.activeTimeframe = activeTimeframe;
    this.eventBelongsToActiveTimeframe = eventBelongsToActiveTimeframe;
    this.showNotifications = showNotifications;
    this.primeNotifier = primeNotifier;
    this.render = render;
    this.refreshDashboard = refreshDashboard;
    this.guardNonFatal = guardNonFatal;
    this.setTimeoutFn = setTimeoutFn;
    this.clearTimeoutFn = clearTimeoutFn;
    this.resyncRetryBaseMs = resyncRetryBaseMs;
    this.resyncRetryMaxMs = resyncRetryMaxMs;
    this.resyncRetryDelayMs = resyncRetryBaseMs;
    this.resyncRetryTimer = null;
    this.resyncGeneration = 0;
    this.stream = null;
  }

  async start({ loadInitialData = async () => {} } = {}) {
    const snapshot = await this.fetchSnapshot();
    this.store.replaceSnapshot(snapshot);
    await loadInitialData();
    this.primeNotifier();
    this.showNotifications(
      this.notifications.markReconnected(snapshot.latestCursor)
    );
    this.render();
    this.stream = this.openStream(this.store.latestCursor, {
      onEvent: (event) => this.handleEvent(event),
      onResyncRequired: (event) => this.handleResync(event),
      onError: () => this.handleError()
    });
  }

  handleEvent(event) {
    const belongsToSymbol =
      !this.symbol || !event?.payload?.symbol || event.payload.symbol === this.symbol;
    const messages = belongsToSymbol ? this.notifications.accept(event) : [];
    if (belongsToSymbol && this.eventBelongsToActiveTimeframe(event, this.activeTimeframe())) {
      this.showNotifications(messages);
    }
    if (belongsToSymbol) {
      this.replay.recordLiveStoreUpdate(event);
    }
    if (this.store.applyEvent(event)) {
      this.render();
      this.guardNonFatal("scalping-dashboard", this.refreshDashboard);
    }
  }

  handleResync(event) {
    this.store.applyEvent(event);
    return this.resync();
  }

  resync() {
    return this.guardNonFatal("monitoring-resync", async () => {
      // Close the parked stream before snapshot so we do not thrash on a
      // repeated resync-required for the same after-cursor.
      this.stop();
      const generation = this.resyncGeneration;
      try {
        const snapshot = await this.fetchSnapshot();
        if (generation !== this.resyncGeneration) {
          return;
        }
        this.store.replaceSnapshot(snapshot);
        this.primeNotifier();
        this.showNotifications(
          this.notifications.markReconnected(snapshot.latestCursor)
        );
        this.render();
        this.stream = this.openStream(this.store.latestCursor, {
          onEvent: (next) => this.handleEvent(next),
          onResyncRequired: (next) => this.handleResync(next),
          onError: () => this.handleError()
        });
        this.resyncRetryDelayMs = this.resyncRetryBaseMs;
      } catch (error) {
        if (generation === this.resyncGeneration) {
          this.store.setConnectionState("STALE");
          // The stream is already closed, so nothing else would reconnect.
          this.scheduleResyncRetry();
        }
        throw error;
      }
      await this.guardNonFatal("scalping-dashboard", this.refreshDashboard);
    });
  }

  scheduleResyncRetry() {
    if (!this.setTimeoutFn) {
      return;
    }
    const delay = this.resyncRetryDelayMs;
    this.resyncRetryDelayMs = Math.min(delay * 2, this.resyncRetryMaxMs);
    this.resyncRetryTimer = this.setTimeoutFn(() => {
      this.resyncRetryTimer = null;
      Promise.resolve(this.resync()).catch(() => undefined);
    }, delay);
  }

  handleError() {
    this.store.setConnectionState("STALE");
    this.notifications.markOffline(this.store.latestCursor);
  }

  stop() {
    this.resyncGeneration += 1;
    if (this.resyncRetryTimer !== null) {
      this.clearTimeoutFn?.(this.resyncRetryTimer);
      this.resyncRetryTimer = null;
    }
    this.stream?.close();
    this.stream = null;
  }
}
