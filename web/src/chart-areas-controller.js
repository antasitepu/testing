import { defaultStorage, readStorageItem, writeStorageItem } from "./browser-storage.js";

const LAYERS = Object.freeze([
  { key: "fvg", button: "fvg", storageKey: "gold-monitoring.chartAreas.fvg" },
  { key: "supplyDemand", button: "supplyDemand", storageKey: "gold-monitoring.chartAreas.supplyDemand" },
  { key: "liquidity", button: "liquidity", storageKey: "gold-monitoring.chartAreas.liquidity" },
  { key: "structure", button: "structure", storageKey: "gold-monitoring.chartAreas.structure" },
  { key: "sessionRange", button: "sessionRange", storageKey: "gold-monitoring.chartAreas.sessionRange" },
  { key: "divergence", button: "divergence", storageKey: "gold-monitoring.chartAreas.divergence" },
  { key: "pattern", button: "pattern", storageKey: "gold-monitoring.chartAreas.pattern" },
  { key: "ichimoku", button: "ichimoku", storageKey: "gold-monitoring.chartAreas.ichimoku" },
  { key: "fibonacci", button: "fibonacci", storageKey: "gold-monitoring.chartAreas.fibonacci" },
  { key: "pivot", button: "pivot", storageKey: "gold-monitoring.chartAreas.pivot" }
]);

export class ChartAreasController {
  constructor({
    symbol,
    activeTimeframe,
    fetchAreas,
    renderer,
    buttons = {},
    storage = defaultStorage(),
    guardNonFatal = (_scope, operation) => operation(),
    onChange = () => {},
    AbortControllerClass = globalThis.AbortController
  }) {
    this.symbol = symbol;
    this.activeTimeframe = activeTimeframe;
    this.fetchAreas = fetchAreas;
    this.renderer = renderer;
    this.buttons = buttons;
    this.storage = storage;
    this.guardNonFatal = guardNonFatal;
    this.onChange = onChange;
    this.AbortControllerClass = AbortControllerClass;
    this.areas = null;
    this.abort = null;
    this.pending = Promise.resolve();
    this.visible = {};
    this.handlers = {};
    for (const layer of LAYERS) {
      this.visible[layer.key] = readStorageItem(storage, layer.storageKey) === "true";
      this.handlers[layer.key] = () => this.toggle(layer);
    }
  }

  bind() {
    for (const layer of LAYERS) {
      this.buttons[layer.button]?.addEventListener?.("click", this.handlers[layer.key]);
    }
    this.renderControls();
  }

  whenIdle() {
    return this.pending;
  }

  toggle(layer) {
    this.visible[layer.key] = !this.visible[layer.key];
    writeStorageItem(this.storage, layer.storageKey, String(this.visible[layer.key]));
    this.renderControls();
    if (this.visible[layer.key]) {
      this.pending = Promise.resolve(
        this.guardNonFatal("chart-areas", () => this.load())
      );
    } else {
      if (!this.anyVisible()) {
        this.abort?.abort();
        this.areas = null;
      }
      this.onChange();
    }
  }

  anyVisible() {
    return Object.values(this.visible).some(Boolean);
  }

  renderControls() {
    for (const layer of LAYERS) {
      const button = this.buttons[layer.button];
      if (!button) {
        continue;
      }
      button.dataset.active = String(this.visible[layer.key]);
      button.setAttribute("aria-pressed", String(this.visible[layer.key]));
    }
  }

  render() {
    this.renderer.render({
      timeframe: this.activeTimeframe(),
      areas: this.areas,
      visible: { ...this.visible }
    });
  }

  async load(interval = this.activeTimeframe()) {
    this.abort?.abort();
    if (!this.anyVisible()) {
      this.areas = null;
      this.onChange();
      return;
    }
    const abort = new this.AbortControllerClass();
    this.abort = abort;
    if (this.areas && this.areas.timeframe !== interval) {
      this.areas = null;
      this.onChange();
    }
    const areas = await this.fetchAreas({
      symbol: this.symbol,
      interval,
      signal: abort.signal
    });
    if (this.abort !== abort || interval !== this.activeTimeframe()) {
      return;
    }
    this.areas = areas;
    this.onChange();
  }

  teardown() {
    for (const layer of LAYERS) {
      this.buttons[layer.button]?.removeEventListener?.("click", this.handlers[layer.key]);
    }
    this.abort?.abort();
    this.renderer.clear();
  }
}
