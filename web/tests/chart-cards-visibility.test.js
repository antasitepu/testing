import test from "node:test";
import assert from "node:assert/strict";
import {
  CHART_CARDS_VISIBLE_KEY,
  ChartCardsVisibility
} from "../src/chart-cards-visibility.js";

test("hides and restores left chart cards and persists the choice", () => {
  const storage = memoryStorage();
  const container = { hidden: false };
  const button = fakeButton();
  const visibility = new ChartCardsVisibility({ container, button, storage });

  assert.equal(container.hidden, false);
  assert.equal(button.dataset.active, "true");
  assert.equal(button.ariaPressed, "true");
  assert.equal(button.title, "Hide left cards");

  button.dispatch("click");
  assert.equal(container.hidden, true);
  assert.equal(button.dataset.active, "false");
  assert.equal(button.ariaPressed, "false");
  assert.equal(button.title, "Show left cards");
  assert.equal(storage.getItem(CHART_CARDS_VISIBLE_KEY), "false");

  const restoredContainer = { hidden: false };
  const restoredButton = fakeButton();
  const restored = new ChartCardsVisibility({
    container: restoredContainer,
    button: restoredButton,
    storage
  });
  assert.equal(restoredContainer.hidden, true);
  restoredButton.dispatch("click");
  assert.equal(restoredContainer.hidden, false);
  assert.equal(storage.getItem(CHART_CARDS_VISIBLE_KEY), "true");
  restored.teardown();
  visibility.teardown();
});

test("storage failures keep card visibility working in memory", () => {
  const container = { hidden: false };
  const button = fakeButton();
  const visibility = new ChartCardsVisibility({
    container,
    button,
    storage: {
      getItem() {
        throw new Error("SecurityError");
      },
      setItem() {
        throw new Error("QuotaExceededError");
      }
    }
  });

  button.dispatch("click");
  assert.equal(container.hidden, true);
  button.dispatch("click");
  assert.equal(container.hidden, false);
  visibility.teardown();
});

function memoryStorage() {
  const values = new Map();
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value)
  };
}

function fakeButton() {
  return {
    dataset: {},
    listeners: new Map(),
    title: "",
    addEventListener(name, handler) {
      this.listeners.set(name, handler);
    },
    removeEventListener(name, handler) {
      if (this.listeners.get(name) === handler) {
        this.listeners.delete(name);
      }
    },
    setAttribute(name, value) {
      if (name === "aria-pressed") {
        this.ariaPressed = value;
      }
    },
    dispatch(name) {
      return this.listeners.get(name)?.();
    }
  };
}
