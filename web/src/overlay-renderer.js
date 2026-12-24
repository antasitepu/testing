import {
  buildPlanOverlays,
  planOverlayLayers
} from "./plan-overlay-projection.js";

export class PlanOverlayRenderer {
  constructor(adapter) {
    this.adapter = adapter;
    this.owned = new Map();
  }

  render({
    timeframe,
    overlays = null,
    recommendations = [],
    virtualTrades = [],
    visibility = {},
    selectedId = null
  }) {
    const projected = Array.isArray(overlays)
      ? overlays
      : buildPlanOverlays({ recommendations, virtualTrades, visibility });
    this.reconcile(planOverlayLayers(projected, { timeframe, selectedId }));
  }

  clear() {
    for (const handle of this.owned.values()) {
      this.remove(handle);
    }
    this.owned.clear();
  }

  reconcile(layers) {
    const nextIds = new Set();
    for (const layer of layers) {
      nextIds.add(layer.id);
      const signature = layerSignature(layer);
      const existing = this.owned.get(layer.id);
      if (existing?.signature === signature) {
        continue;
      }
      if (existing) {
        this.remove(existing);
      }
      this.owned.set(layer.id, this.create(layer, signature));
    }
    for (const [id, handle] of [...this.owned.entries()]) {
      if (!nextIds.has(id)) {
        this.remove(handle);
        this.owned.delete(id);
      }
    }
  }

  create(layer, signature = layerSignature(layer)) {
    if (layer.type === "zone") {
      return {
        type: "zone",
        value: this.adapter.createPriceZone(layer),
        signature
      };
    }
    return {
      type: "line",
      value: this.adapter.createPriceLine(layer),
      signature
    };
  }

  remove(handle) {
    if (handle.type === "zone") {
      this.adapter.removePriceZone(handle.value);
    } else {
      this.adapter.removePriceLine(handle.value);
    }
  }
}

function layerSignature(layer) {
  return JSON.stringify({
    type: layer.type,
    low: layer.low,
    high: layer.high,
    price: layer.price,
    startTime: layer.startTime,
    endTime: layer.endTime,
    label: layer.label,
    levelKind: layer.levelKind,
    endPlacement: layer.endPlacement,
    minHeight: layer.minHeight,
    anchorLow: layer.anchorLow,
    anchorHigh: layer.anchorHigh,
    color: layer.color,
    lineStyle: layer.lineStyle,
    fillOpacity: layer.fillOpacity,
    labelColor: layer.labelColor,
    labelPlacement: layer.labelPlacement,
    startAnchor: layer.startAnchor,
    source: layer.source,
    timeframe: layer.timeframe,
    emphasis: layer.emphasis
  });
}
