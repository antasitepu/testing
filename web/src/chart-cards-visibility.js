import { defaultStorage, readStorageItem, writeStorageItem } from "./browser-storage.js";

export const CHART_CARDS_VISIBLE_KEY = "gold-monitoring.chartLeftCards.visible";

export class ChartCardsVisibility {
  constructor({ container, button, storage = defaultStorage() }) {
    this.container = container;
    this.button = button;
    this.storage = storage;
    this.visible = readStorageItem(storage, CHART_CARDS_VISIBLE_KEY) !== "false";
    this.onClick = () => this.toggle();
    this.button.addEventListener("click", this.onClick);
    this.apply();
  }

  toggle() {
    this.setVisible(!this.visible);
  }

  setVisible(visible) {
    this.visible = Boolean(visible);
    writeStorageItem(this.storage, CHART_CARDS_VISIBLE_KEY, String(this.visible));
    this.apply();
  }

  apply() {
    this.container.hidden = !this.visible;
    this.button.dataset.active = String(this.visible);
    this.button.setAttribute("aria-pressed", String(this.visible));
    this.button.title = this.visible ? "Hide left cards" : "Show left cards";
  }

  teardown() {
    this.button.removeEventListener("click", this.onClick);
  }
}
