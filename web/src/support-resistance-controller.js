import { defaultStorage, readStorageItem, writeStorageItem } from "./browser-storage.js";
import { supportResistanceRequestTimeframes } from "./support-resistance-scope.js";

export const SUPPORT_RESISTANCE_VISIBLE_KEY =
  "gold-monitoring.supportResistance.visible";
export const SUPPORT_RESISTANCE_HTF_KEY =
  "gold-monitoring.supportResistance.htf";

export class SupportResistanceController {
  constructor({
    symbol,
    activeTimeframe,
    marketTimeframes,
    fetchZones,
    renderer,
    visibleButton,
    htfButton,
    storage = defaultStorage(),
    requestTimeframes = supportResistanceRequestTimeframes,
    guardNonFatal = (_scope, operation) => operation(),
    onChange,
    AbortControllerClass = globalThis.AbortController
  }) {
    this.symbol = symbol;
    this.activeTimeframe = activeTimeframe;
    this.marketTimeframes = marketTimeframes;
    this.fetchZones = fetchZones;
    this.renderer = renderer;
    this.visibleButton = visibleButton;
    this.htfButton = htfButton;
    this.storage = storage;
    this.requestTimeframes = requestTimeframes;
    this.guardNonFatal = guardNonFatal;
    this.onChange = onChange ?? (() => this.render());
    this.AbortControllerClass = AbortControllerClass;
    this.zones = [];
    this.latestPrice = null;
    this.abort = null;
    this.pending = Promise.resolve();
    this.visible = readStorageItem(storage, SUPPORT_RESISTANCE_VISIBLE_KEY) !== "false";
    this.includeHigherTimeframes =
      readStorageItem(storage, SUPPORT_RESISTANCE_HTF_KEY) === "true";
    this.onVisibleClick = () => {
      this.visible = !this.visible;
      writeStorageItem(
        this.storage,
        SUPPORT_RESISTANCE_VISIBLE_KEY,
        String(this.visible)
      );
      this.renderControls();
      this.pending = this.visible
        ? Promise.resolve(
            this.guardNonFatal("support-resistance", () => this.load())
          )
        : Promise.resolve(this.render());
    };
    this.onHtfClick = () => {
      this.includeHigherTimeframes = !this.includeHigherTimeframes;
      writeStorageItem(
        this.storage,
        SUPPORT_RESISTANCE_HTF_KEY,
        String(this.includeHigherTimeframes)
      );
      this.renderControls();
      if (this.visible) {
        this.pending = Promise.resolve(
          this.guardNonFatal("support-resistance", () => this.load())
        );
      }
    };
  }

  bind() {
    this.visibleButton?.addEventListener?.("click", this.onVisibleClick);
    this.htfButton?.addEventListener?.("click", this.onHtfClick);
    this.renderControls();
  }

  whenIdle() {
    return this.pending;
  }

  setLatestPrice(price) {
    this.latestPrice = price;
  }

  clear() {
    this.zones = [];
  }

  render() {
    this.renderer.render({
      timeframe: this.activeTimeframe(),
      zones: this.zones,
      latestPrice: this.latestPrice,
      visible: this.visible,
      marketTimeframes: this.marketTimeframes(),
      includeHigherTimeframes: this.includeHigherTimeframes
    });
  }

  renderControls() {
    if (this.visibleButton) {
      this.visibleButton.dataset.active = String(this.visible);
      this.visibleButton.setAttribute("aria-pressed", String(this.visible));
    }
    if (this.htfButton) {
      this.htfButton.dataset.active = String(this.includeHigherTimeframes);
      this.htfButton.disabled = !this.visible;
      this.htfButton.setAttribute(
        "aria-pressed",
        String(this.includeHigherTimeframes)
      );
    }
  }

  async load(interval = this.activeTimeframe()) {
    this.abort?.abort();
    if (!this.visible) {
      this.zones = [];
      this.onChange();
      return;
    }
    const abort = new this.AbortControllerClass();
    this.abort = abort;
    const timeframes = this.requestTimeframes({
      activeTimeframe: interval,
      marketTimeframes: this.marketTimeframes(),
      includeHigherTimeframes: this.includeHigherTimeframes
    });
    const pages = await Promise.all(
      timeframes.map((timeframe) =>
        this.fetchZones({
          symbol: this.symbol,
          interval: timeframe,
          signal: abort.signal
        })
      )
    );
    if (this.abort !== abort || interval !== this.activeTimeframe()) {
      return;
    }
    this.zones = pages.flat();
    this.onChange();
  }

  teardown() {
    this.visibleButton?.removeEventListener?.("click", this.onVisibleClick);
    this.htfButton?.removeEventListener?.("click", this.onHtfClick);
    this.abort?.abort();
    this.renderer.clear();
  }
}
