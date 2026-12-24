const DEFAULT_LABEL_HEIGHT = 24;
const DEFAULT_MINIMUM_GAP = 28;
const DEFAULT_RAIL_WIDTH = 112;
const DEFAULT_HORIZONTAL_PADDING = 16;
const DEFAULT_CHAR_WIDTH = 7;

export function layoutLabels(labels, options = {}) {
  const top = finiteOr(options.top, 0);
  const bottom = Math.max(top, finiteOr(options.bottom, top));
  const minimumGap = finiteOr(options.minimumGap, DEFAULT_MINIMUM_GAP);
  const labelHeight = finiteOr(options.labelHeight, DEFAULT_LABEL_HEIGHT);
  const railWidth = finiteOr(options.railWidth, DEFAULT_RAIL_WIDTH);
  const horizontalPadding = finiteOr(options.horizontalPadding, DEFAULT_HORIZONTAL_PADDING);
  const charWidth = finiteOr(options.charWidth, DEFAULT_CHAR_WIDTH);
  const sorted = labels
    .map((label, index) => {
      const measuredWidth = Math.ceil(String(label.text).length * charWidth + horizontalPadding);
      return {
        ...label,
        index,
        connectorY: finiteOr(label.y, top),
        height: labelHeight,
        width: Math.min(railWidth, measuredWidth),
        wrap: measuredWidth > railWidth
      };
    })
    .sort((left, right) => left.connectorY - right.connectorY || left.index - right.index);

  if (sorted.length === 0) {
    return [];
  }

  for (let index = 0; index < sorted.length; index += 1) {
    const desiredTop = clamp(sorted[index].connectorY - labelHeight / 2, top, bottom - labelHeight);
    sorted[index].top = index === 0
      ? desiredTop
      : Math.max(desiredTop, sorted[index - 1].top + minimumGap);
  }

  const maxTop = bottom - labelHeight;
  if (sorted.at(-1).top > maxTop) {
    sorted.at(-1).top = maxTop;
  }

  for (let index = sorted.length - 2; index >= 0; index -= 1) {
    sorted[index].top = Math.min(sorted[index].top, sorted[index + 1].top - minimumGap);
  }

  if (sorted[0].top < top) {
    sorted[0].top = top;
    for (let index = 1; index < sorted.length; index += 1) {
      sorted[index].top = Math.max(sorted[index].top, sorted[index - 1].top + minimumGap);
    }
  }

  return sorted.map(({ index: _index, ...label }) => label);
}

export class LabelRail {
  constructor(container, options = {}) {
    this.container = container;
    this.requestFrame = options.requestFrame ?? globalThis.requestAnimationFrame?.bind(globalThis) ?? setTimeout;
    this.cancelFrame = options.cancelFrame ?? globalThis.cancelAnimationFrame?.bind(globalThis) ?? clearTimeout;
    this.document = options.document ?? container.ownerDocument ?? globalThis.document;
    this.defaultOptions = {
      labelHeight: DEFAULT_LABEL_HEIGHT,
      minimumGap: DEFAULT_MINIMUM_GAP,
      railWidth: DEFAULT_RAIL_WIDTH,
      ...options.layout
    };
    this.frame = null;
    this.pending = null;
    this.container.classList?.add("chart-label-rail");
  }

  schedule(labels, bounds = {}) {
    this.pending = { bounds, labels };
    if (this.frame !== null) {
      return;
    }
    this.frame = this.requestFrame(() => {
      this.frame = null;
      const next = this.pending;
      this.pending = null;
      if (next) {
        this.render(next.labels, next.bounds);
      }
    });
  }

  render(labels, bounds = {}) {
    const laidOut = layoutLabels(labels, {
      ...this.defaultOptions,
      ...bounds
    });
    const children = laidOut.map((label) => this.createElement(label));
    this.container.hidden = children.length === 0;
    this.container.replaceChildren(...children);
  }

  clear() {
    if (this.frame !== null) {
      this.cancelFrame(this.frame);
      this.frame = null;
    }
    this.pending = null;
    this.container.hidden = true;
    this.container.replaceChildren();
  }

  destroy() {
    this.clear();
  }

  createElement(label) {
    if (this.document?.createElement) {
      const element = this.document.createElement("div");
      element.className = "chart-label-rail__item";
      element.dataset.labelId = String(label.id);
      element.dataset.labelKind = String(label.kind || "");
      element.textContent = label.text;
      element.style.setProperty("--label-top", `${label.top}px`);
      element.style.setProperty("--label-color", label.color);
      element.style.setProperty("--label-width", `${label.width}px`);
      element.style.setProperty("--connector-y", `${label.connectorY}px`);
      element.toggleAttribute("data-wrap", label.wrap);
      return element;
    }
    return {
      className: "chart-label-rail__item",
      dataset: { labelId: String(label.id), labelKind: String(label.kind || "") },
      style: {
        values: new Map(),
        setProperty(name, value) {
          this.values.set(name, value);
        }
      },
      textContent: label.text
    };
  }
}

function finiteOr(value, fallback) {
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
}

function clamp(value, minimum, maximum) {
  if (maximum < minimum) {
    return minimum;
  }
  return Math.min(Math.max(value, minimum), maximum);
}
