import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  LineSeries,
  createChart
} from "lightweight-charts";
import {
  DEFAULT_BOLLINGER_DEVIATION_MULTIPLIER,
  DEFAULT_BOLLINGER_PERIOD,
  calculateBollingerBands
} from "./bollinger-bands.js";
import { createChartCandles } from "./chart-candles.js";
import { formatWibCrosshairTime, formatWibTick } from "./chart-time.js";
import { visibleZoneGeometry } from "./chart-zone-geometry.js";
import { LabelRail } from "./label-rail.js";

export function createCandleChart(container) {
  const candles = createChartCandles();
  const priceZones = new Set();
  const overlayLines = new Map();
  const labelRailRoot = container.ownerDocument.createElement("div");
  const labelRail = new LabelRail(labelRailRoot);
  labelRailRoot.hidden = true;
  container.append(labelRailRoot);
  const chart = createChart(container, {
    autoSize: true,
    layout: {
      background: { type: ColorType.Solid, color: "#0b0d10" },
      textColor: "#d5d9df",
      attributionLogo: true
    },
    grid: {
      vertLines: { color: "#1b1f24" },
      horzLines: { color: "#1b1f24" }
    },
    crosshair: {
      mode: CrosshairMode.Normal,
      vertLine: { color: "#69727d", labelBackgroundColor: "#343a40" },
      horzLine: { color: "#69727d", labelBackgroundColor: "#343a40" }
    },
    localization: {
      locale: "id-ID",
      timeFormatter: formatWibCrosshairTime
    },
    timeScale: {
      timeVisible: true,
      secondsVisible: false,
      borderColor: "#343a40",
      rightOffset: 8,
      tickMarkFormatter: formatWibTick
    },
    rightPriceScale: {
      borderColor: "#343a40"
    }
  });

  const series = chart.addSeries(CandlestickSeries, {
    upColor: "#26a69a",
    downColor: "#ef5350",
    borderVisible: false,
    wickUpColor: "#26a69a",
    wickDownColor: "#ef5350",
    priceLineColor: "#8b949e"
  });
  const bollingerOptions = Object.freeze({
    period: DEFAULT_BOLLINGER_PERIOD,
    deviationMultiplier: DEFAULT_BOLLINGER_DEVIATION_MULTIPLIER
  });
  const bollinger = {
    upper: chart.addSeries(LineSeries, {
      color: "#38bdf8",
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false
    }),
    middle: chart.addSeries(LineSeries, {
      color: "#f59e0b",
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false
    }),
    lower: chart.addSeries(LineSeries, {
      color: "#38bdf8",
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false
    })
  };
  const resizeObserver =
    typeof ResizeObserver === "function"
      ? new ResizeObserver(() => refreshPriceZones())
      : null;
  resizeObserver?.observe(container);

  const api = {
    setHistory(history) {
      candles.replace(history);
      updateDiagnostics(container, candles);
      series.setData(history);
      setBollingerData(history);
      refreshPriceZones();
    },
    update(candle) {
      const previousLatest = candles.lastTime();
      candles.upsert(candle);
      updateDiagnostics(container, candles);
      if (previousLatest !== null && candle.time < previousLatest) {
        const history = candles.values();
        series.setData(history);
        setBollingerData(history);
      } else {
        series.update(candle);
        updateBollingerData();
      }
      refreshPriceZones();
    },
    setBollingerVisible(visible) {
      const next = Boolean(visible);
      for (const line of Object.values(bollinger)) {
        line.applyOptions({ visible: next });
      }
    },
    visibleRange() {
      return chart.timeScale().getVisibleLogicalRange();
    },
    setVisibleRange(range) {
      chart.timeScale().setVisibleLogicalRange(range);
      refreshPriceZones();
    },
    subscribeVisibleRange(handler) {
      chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
        if (range) {
          container.dataset.visibleFrom = String(range.from);
          container.dataset.visibleTo = String(range.to);
        }
        refreshPriceZones();
        handler(range);
      });
    },
    barsInRange(range) {
      return series.barsInLogicalRange(range);
    },
    createPriceLine(line) {
      return series.createPriceLine({
        price: line.price,
        color: line.color,
        lineWidth: line.emphasis ? 2 : 1,
        lineStyle: 2,
        axisLabelVisible: true,
        title: line.label
      });
    },
    removePriceLine(handle) {
      series.removePriceLine(handle);
    },
    createPriceZone(zone) {
      const element = container.ownerDocument.createElement("div");
      element.className = "chart-price-zone";
      element.dataset.zoneId = zone.id;
      element.dataset.zoneKind = zone.label;
      element.dataset.zoneLabelPlacement = zone.labelPlacement || "zone";
      element.dataset.zoneLevelKind = zone.levelKind || "";
      element.dataset.zoneLineStyle = zone.lineStyle || "solid";
      element.dataset.zoneFillOpacity = String(zone.fillOpacity ?? "");
      element.dataset.zoneStartAnchor = zone.startAnchor ? "true" : "false";
      element.dataset.zoneAnchorState = "hidden";
      if (zone.endPlacement) {
        element.dataset.zoneEndPlacement = zone.endPlacement;
      }
      if (zone.source) {
        element.dataset.zoneSource = zone.source;
      }
      element.setAttribute("aria-label", zone.label);
      element.style.setProperty("--zone-color", zone.color);
      element.style.setProperty("--zone-label-color", zone.labelColor || zone.color);
      const anchorElement = zone.startAnchor ? container.ownerDocument.createElement("div") : null;
      if (anchorElement) {
        anchorElement.className = "chart-zone-edge-anchor";
        anchorElement.dataset.zoneId = zone.id;
        anchorElement.dataset.anchorLabel = zone.startAnchorLabel || zone.label;
        anchorElement.hidden = true;
      }
      const handle = { anchorElement, element, zone };
      priceZones.add(handle);
      container.append(element);
      if (anchorElement) {
        container.append(anchorElement);
      }
      positionPriceZone(handle);
      refreshLabelRail();
      return handle;
    },
    removePriceZone(handle) {
      priceZones.delete(handle);
      handle.element.remove();
      handle.anchorElement?.remove();
      refreshLabelRail();
    },
    setLineSeries(id, options, points) {
      let entry = overlayLines.get(id);
      if (!entry) {
        entry = chart.addSeries(LineSeries, {
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
          ...options
        });
        overlayLines.set(id, entry);
      } else {
        entry.applyOptions(options);
      }
      entry.setData(points);
    },
    removeLineSeries(id) {
      const series = overlayLines.get(id);
      if (!series) {
        return;
      }
      chart.removeSeries(series);
      overlayLines.delete(id);
    },
    fitContent() {
      chart.timeScale().fitContent();
      refreshPriceZones();
    },
    showLatest(count = null) {
      const total = candles.values().length;
      if (total === 0) {
        return;
      }
      const width = container.clientWidth || globalThis.innerWidth || 0;
      const defaultCount = width > 0 && width < 600 ? 50 : 100;
      const requested = count === null || count === undefined ? defaultCount : Number(count);
      const target = Number.isFinite(requested) && requested >= 1 ? requested : defaultCount;
      if (total <= target) {
        chart.timeScale().fitContent();
      } else {
        chart.timeScale().setVisibleLogicalRange({
          from: total - target,
          to: total - 1
        });
      }
      refreshPriceZones();
    },
    destroy() {
      for (const handle of priceZones) {
        handle.element.remove();
        handle.anchorElement?.remove();
      }
      priceZones.clear();
      overlayLines.clear();
      labelRail.destroy();
      labelRailRoot.remove();
      resizeObserver?.disconnect();
      chart.remove();
    }
  };

  function setBollingerData(history) {
    const points = calculateBollingerBands(history, bollingerOptions);
    bollinger.upper.setData(points.map((point) => ({ time: point.time, value: point.upper })));
    bollinger.middle.setData(points.map((point) => ({ time: point.time, value: point.middle })));
    bollinger.lower.setData(points.map((point) => ({ time: point.time, value: point.lower })));
  }

  function updateBollingerData() {
    const recent = candles.values().slice(-bollingerOptions.period);
    const point = calculateBollingerBands(recent, bollingerOptions).at(-1);
    if (!point) {
      return;
    }
    bollinger.upper.update({ time: point.time, value: point.upper });
    bollinger.middle.update({ time: point.time, value: point.middle });
    bollinger.lower.update({ time: point.time, value: point.lower });
  }

  function refreshPriceZones() {
    for (const handle of priceZones) {
      positionPriceZone(handle);
    }
    refreshLabelRail();
  }

  function refreshLabelRail() {
    const labels = [...priceZones]
      .map(priceZoneLabel)
      .filter(Boolean);
    labelRail.render(labels, {
      top: 46,
      bottom: container.clientHeight || globalThis.innerHeight || 0
    });
  }

  function priceZoneLabel(handle) {
    if (handle.element.hidden || handle.zone.labelPlacement !== "rail") {
      return null;
    }
    const y = handle.labelY;
    if (!Number.isFinite(y)) {
      return null;
    }
    return {
      id: handle.zone.id,
      kind: handle.zone.levelKind || "",
      y,
      text: handle.zone.label,
      color: handle.zone.labelColor || handle.zone.color
    };
  }

  function positionPriceZone(handle) {
    const low = series.priceToCoordinate(handle.zone.low);
    const high = series.priceToCoordinate(handle.zone.high);
    const left = zoneStartCoordinate(handle.zone);
    const right = zoneEndCoordinate(handle.zone);
    if (low === null || high === null || left === null || right === null) {
      hidePriceZone(handle);
      return;
    }
    const geometry = visibleZoneGeometry({
      startCoordinate: left,
      endCoordinate: right,
      viewportWidth: container.clientWidth || globalThis.innerWidth || 0
    });
    if (!geometry) {
      hidePriceZone(handle);
      return;
    }
    const zoneStartTime = finiteTime(handle.zone.startTime);
    const firstLoaded = firstCandleTime();
    if (zoneStartTime !== null && firstLoaded !== null && zoneStartTime < firstLoaded) {
      // The start candle is older than loaded history; mark it as offscreen
      // instead of pinning the start anchor to the earliest loaded candle.
      geometry.startOffscreenLeft = true;
      geometry.startVisible = false;
    }
    const rawTop = Math.min(low, high);
    const rawBottom = Math.max(low, high);
    const rawHeight = rawBottom - rawTop;
    const minHeight = Math.max(2, finiteNumber(handle.zone.minHeight) ?? 2);
    const height = Math.max(minHeight, rawHeight);
    const midpoint = (rawTop + rawBottom) / 2;
    const top = height > rawHeight ? midpoint - height / 2 : rawTop;
    const viewportHeight = container.clientHeight || globalThis.innerHeight || 0;
    if (viewportHeight > 0 && (top + height < 0 || top > viewportHeight)) {
      // Price levels are outside the visible price scale; keep the zone and
      // its rail label hidden instead of clamping labels to the chart edge.
      hidePriceZone(handle);
      return;
    }
    const anchorBox = anchorBoxForZone(handle.zone, { top, height });
    handle.labelY = midpoint;
    handle.element.hidden = false;
    handle.element.dataset.zoneAnchorState = geometry.startOffscreenLeft ? "edge" : "visible";
    handle.element.style.setProperty("--zone-left", `${geometry.left}px`);
    handle.element.style.setProperty("--zone-width", `${geometry.width}px`);
    handle.element.style.setProperty("--zone-top", `${top}px`);
    handle.element.style.setProperty("--zone-height", `${height}px`);
    if (anchorBox) {
      handle.element.style.setProperty("--zone-anchor-offset-top", `${anchorBox.top - top}px`);
      handle.element.style.setProperty("--zone-anchor-height", `${anchorBox.height}px`);
    }
    positionEdgeAnchor(handle, {
      hidden: !geometry.startOffscreenLeft,
      top: anchorBox?.top ?? top,
      height: anchorBox?.height ?? height,
      color: handle.zone.labelColor || handle.zone.color
    });
  }

  return api;

  function zoneStartCoordinate(zone) {
    const startTime = finiteTime(zone.startTime) ?? firstCandleTime();
    if (startTime === null) {
      return null;
    }
    const latest = latestCandleTime();
    if (latest !== null && startTime > latest) {
      return null;
    }
    const coordinate = chart.timeScale().timeToCoordinate(startTime);
    if (coordinate !== null) {
      return coordinate;
    }
    const first = firstCandleTime();
    if (first !== null && startTime < first) {
      return chart.timeScale().timeToCoordinate(first);
    }
    return null;
  }

  function zoneEndCoordinate(zone) {
    if (zone.endPlacement === "label-column") {
      const start = zoneStartCoordinate(zone);
      const labelLeft = labelColumnLeftCoordinate();
      if (start !== null && start >= labelLeft) {
        return labelColumnRightCoordinate();
      }
      return labelLeft;
    }
    const endTime = finiteTime(zone.endTime) ?? latestCandleTime();
    if (endTime === null) {
      return null;
    }
    const coordinate = chart.timeScale().timeToCoordinate(endTime);
    if (coordinate !== null) {
      return coordinate;
    }
    const latest = latestCandleTime();
    if (latest !== null && endTime > latest) {
      return chart.timeScale().timeToCoordinate(latest);
    }
    return null;
  }

  function labelColumnLeftCoordinate() {
    const width = container.clientWidth || globalThis.innerWidth || 0;
    return Math.max(0, width - priceAxisWidth() - overlayLabelColumnWidth());
  }

  function labelColumnRightCoordinate() {
    const width = container.clientWidth || globalThis.innerWidth || 0;
    return Math.max(labelColumnLeftCoordinate(), width - priceAxisWidth());
  }

  function priceAxisWidth() {
    return cssPixelVariable("--chart-price-axis-width", 56);
  }

  function overlayLabelColumnWidth() {
    return cssPixelVariable("--chart-overlay-label-column-width", 112);
  }

  function cssPixelVariable(name, fallback) {
    const root = container.ownerDocument?.documentElement;
    if (!root || typeof globalThis.getComputedStyle !== "function") {
      return fallback;
    }
    const value = Number.parseFloat(globalThis.getComputedStyle(root).getPropertyValue(name));
    return Number.isFinite(value) ? value : fallback;
  }

  function firstCandleTime() {
    return candles.firstTime();
  }

  function latestCandleTime() {
    return candles.lastTime();
  }

  function finiteTime(value) {
    const time = Number(value);
    return Number.isFinite(time) ? time : null;
  }

  function finiteNumber(value) {
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  }

  function hidePriceZone(handle) {
    handle.labelY = null;
    handle.element.hidden = true;
    handle.element.dataset.zoneAnchorState = "hidden";
    hideEdgeAnchor(handle);
  }

  function hideEdgeAnchor(handle) {
    if (handle.anchorElement) {
      handle.anchorElement.hidden = true;
    }
  }

  function anchorBoxForZone(zone, fallback) {
    if (!zone.startAnchor) {
      return null;
    }
    const anchorLow = finiteNumber(zone.anchorLow);
    const anchorHigh = finiteNumber(zone.anchorHigh);
    if (anchorLow === null || anchorHigh === null) {
      return fallback;
    }
    const low = series.priceToCoordinate(anchorLow);
    const high = series.priceToCoordinate(anchorHigh);
    if (low === null || high === null) {
      return fallback;
    }
    const rawTop = Math.min(low, high);
    const rawBottom = Math.max(low, high);
    const padding = Math.max(0, (finiteNumber(zone.minHeight) ?? fallback.height) / 2);
    return {
      top: rawTop - padding,
      height: Math.max(fallback.height, rawBottom - rawTop + padding * 2)
    };
  }

  function positionEdgeAnchor(handle, { hidden, top, height, color }) {
    if (!handle.anchorElement) {
      return;
    }
    handle.anchorElement.hidden = hidden;
    if (hidden) {
      return;
    }
    handle.anchorElement.style.setProperty("--anchor-top", `${top}px`);
    handle.anchorElement.style.setProperty("--anchor-height", `${height}px`);
    handle.anchorElement.style.setProperty("--anchor-color", color);
  }
}

function updateDiagnostics(container, candles) {
  container.dataset.candleCount = String(candles.size);
  const latest = candles.latest();
  if (latest) {
    container.dataset.lastCandleTime = String(latest.time);
    container.dataset.lastCandleClose = String(latest.close);
  }
}
