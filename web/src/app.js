import "./styles.css";
import {
  fetchCandles,
  fetchChartAreas,
  fetchMarkets,
  fetchMarketBias,
  fetchRangeForecast,
  fetchRsiMetrics,
  fetchSupportResistance,
  openMarketStream,
  toChartCandle
} from "./api.js";
import { AccountPanel } from "./account-panel.js";
import { activeOverlayCount } from "./active-overlays.js";
import * as authApi from "./auth-api.js";
import { ensureSignedIn, watchSession } from "./auth-gate.js";
import { CandleCountdown } from "./candle-countdown.js";
import { ChartAreasController } from "./chart-areas-controller.js";
import { ChartAreasRenderer } from "./chart-areas-renderer.js";
import { ChartCardsVisibility } from "./chart-cards-visibility.js";
import { createCandleChart } from "./chart.js";
import { DrawerController } from "./drawer-controller.js";
import { shouldDismissDrawers } from "./drawer-dismissal.js";
import { HistoryReplayController } from "./history-replay.js";
import { DecisionCard } from "./decision-card.js";
import { MarketChartController } from "./lifecycle.js";
import { HistoryDrawer } from "./history-drawer.js";
import { MarketMetricsController } from "./market-metrics-controller.js";
import {
  createScalpingAuditSnapshot,
  fetchScalpingAuditComparison,
  fetchMonitoringSnapshot,
  fetchScalpingAuditSnapshots,
  fetchScalpingDashboard,
  fetchVirtualTrade,
  fetchVirtualTrades,
  openMonitoringStream
} from "./monitoring-api.js";
import { MonitoringStore, chartCardTimeframes } from "./monitoring-store.js";
import { MarketMetricsCards } from "./market-metrics-card.js";
import { MonitoringController } from "./monitoring-controller.js";
import { NonFatalErrorReporter } from "./non-fatal-errors.js";
import { NotificationCenter } from "./notifications.js";
import { ActiveOverlayNotifier, createOverlaySoundPlayer, eventBelongsToTimeframe } from "./overlay-notifier.js";
import { buildPlanOverlays } from "./plan-overlay-projection.js";
import { PlanOverlayRenderer } from "./overlay-renderer.js";
import { PlansDrawer } from "./plans-drawer.js";
import { createTransientOutput, renderOutputMessage } from "./status-output.js";
import { SupportResistanceController } from "./support-resistance-controller.js";
import { SupportResistanceRenderer } from "./support-resistance-renderer.js";
import { switchTimeframeView } from "./timeframe-switch.js";
import { TimeframeOverlayCard } from "./timeframe-overlay-card.js";

const SYMBOL = "XAUUSD";
const DEFAULT_INTERVAL = "1m";
const RSI_REFRESH_INTERVAL_MS = 60_000;
const HISTORY_LIMIT_BY_TIMEFRAME = Object.freeze({
  "1m": 1_000,
  "5m": 1_000,
  "15m": 1_000,
  "30m": 1_000,
  "1h": 2_000,
  "4h": 5_000,
  "1d": 5_000
});

const chart = createCandleChart(document.querySelector("#chart"));
const timeframe = document.querySelector("#timeframe");
const status = document.querySelector("#live-status");
const monitoring = new MonitoringStore({ symbol: SYMBOL });
const notifications = new NotificationCenter();
const errors = new NonFatalErrorReporter();
const overlayNotifier = new ActiveOverlayNotifier({
  notify: showNotification,
  playSound: createOverlaySoundPlayer(),
  renderStatus: renderOverlayStatus
});
const overlayRenderer = new PlanOverlayRenderer(chart);
const supportResistanceRenderer = new SupportResistanceRenderer(chart);
const chartAreasRenderer = new ChartAreasRenderer(chart);
const chartLeftStack = document.createElement("div");
const timeframeOverlayRoot = document.createElement("section");
const decisionRoot = document.createElement("section");
const marketMetricsRoot = document.createElement("section");
let scalpingDashboardAbort = null;
let scalpingAuditSnapshotsAbort = null;
let scalpingAuditComparisonAbort = null;
let scalpingDashboard = null;
let scalpingAuditSnapshots = [];
let scalpingAuditSnapshotsNextCursor = null;
let scalpingAuditComparison = null;
let marketTimeframes = [];
const drawerControls = document.createElement("div");
const liveStatusGroup = document.createElement("div");
const candleCountdownOutput = document.createElement("output");
const supportResistanceButton = document.createElement("button");
const supportResistanceHtfButton = document.createElement("button");
const bollingerButton = document.createElement("button");
const chartAreasButton = document.createElement("button");
const chartAreasPanel = document.createElement("div");
const chartAreaFvgButton = document.createElement("button");
const chartAreaSupplyDemandButton = document.createElement("button");
const chartAreaLiquidityButton = document.createElement("button");
const chartAreaStructureButton = document.createElement("button");
const chartAreaSessionRangeButton = document.createElement("button");
const chartAreaDivergenceButton = document.createElement("button");
const chartAreaPatternButton = document.createElement("button");
const chartAreaIchimokuButton = document.createElement("button");
const chartAreaFibonacciButton = document.createElement("button");
const chartAreaPivotButton = document.createElement("button");
const chartCardsButton = document.createElement("button");
const plansButton = document.createElement("button");
const monitoringButton = document.createElement("button");
const toastRegion = document.createElement("output");
const overlayStatusRegion = document.createElement("output");
const showToast = createTransientOutput(toastRegion);
const candleCountdown = new CandleCountdown(candleCountdownOutput);
const plansPanel = document.createElement("aside");
const historyPanel = document.createElement("aside");
const marketMetricsCards = new MarketMetricsCards(marketMetricsRoot);
const decisionCard = new DecisionCard(decisionRoot);
const supportResistance = new SupportResistanceController({
  symbol: SYMBOL,
  activeTimeframe: () => timeframe.value,
  marketTimeframes: () => marketTimeframes,
  fetchZones: fetchSupportResistance,
  renderer: supportResistanceRenderer,
  visibleButton: supportResistanceButton,
  htfButton: supportResistanceHtfButton,
  guardNonFatal: (scope, operation) => errors.guard(scope, operation),
  onChange: renderMonitoringUi
});
const marketMetrics = new MarketMetricsController({
  symbol: SYMBOL,
  timeframes: chartMetricTimeframes,
  cards: marketMetricsCards,
  fetchRsi: fetchRsiMetrics,
  fetchRangeForecast,
  fetchMarketBias,
  timeframe: () => timeframe.value,
  intervalMs: RSI_REFRESH_INTERVAL_MS,
  guardNonFatal: (scope, operation) => errors.guard(scope, operation),
  reportError: (scope, error) => errors.report(scope, error)
});
let chartAreas = null;

function renderStatus(value) {
  status.value = value === "MARKET_CLOSED" ? "MARKET CLOSED" : value;
  status.dataset.state = value;
}

/** Filled after HistoryReplayController is constructed. */
const replayRef = { current: null };

const controller = new MarketChartController({
  chart,
  fetchCandles,
  openMarketStream,
  toChartCandle,
  shouldAcceptLiveChartUpdate: () =>
    !replayRef.current || replayRef.current.acceptLiveChartUpdate(),
  onActiveCandle: (interval, candle) => {
    if (interval === timeframe.value) {
      candleCountdown.setActiveCandle(interval, candle);
    }
  },
  onStatus: renderStatus,
  onClosedCandle: () => {
    if (replayRef.current && !replayRef.current.acceptLiveChartUpdate()) {
      return;
    }
    errors.guard("support-resistance", () =>
      supportResistance.load(timeframe.value)
    );
    errors.guard("chart-areas", () => chartAreas?.load(timeframe.value));
    errors.guard("rsi", () => marketMetrics.loadRsi());
  },
  guardNonFatal: (scope, operation) => errors.guard(scope, operation),
  historyLimit: (interval) => HISTORY_LIMIT_BY_TIMEFRAME[interval] ?? 1_000,
  symbol: SYMBOL
});

chart.subscribeVisibleRange((range) => controller.handleVisibleRange(range));

drawerControls.id = "drawer-controls";
liveStatusGroup.className = "live-status-group";
candleCountdownOutput.id = "candle-countdown";
candleCountdownOutput.setAttribute("aria-live", "polite");
liveStatusGroup.append(candleCountdownOutput, status);
drawerControls.append(liveStatusGroup);
supportResistanceButton.type = "button";
supportResistanceButton.className = "chart-toggle";
supportResistanceButton.title = "Support Resistance";
supportResistanceButton.textContent = "S/R";
supportResistanceHtfButton.type = "button";
supportResistanceHtfButton.className = "chart-toggle";
supportResistanceHtfButton.title = "Higher Timeframe Support Resistance";
supportResistanceHtfButton.textContent = "HTF";
bollingerButton.type = "button";
bollingerButton.className = "chart-toggle";
bollingerButton.title = "Bollinger Bands (20, 2)";
bollingerButton.textContent = "BB";
bollingerButton.dataset.active = "true";
bollingerButton.setAttribute("aria-pressed", "true");
bollingerButton.addEventListener("click", () => {
  const visible = bollingerButton.dataset.active !== "true";
  chart.setBollingerVisible(visible);
  bollingerButton.dataset.active = String(visible);
  bollingerButton.setAttribute("aria-pressed", String(visible));
});
function configureChartAreaButton(button, id, text, title) {
  button.type = "button";
  button.id = id;
  button.className = "chart-toggle";
  button.textContent = text;
  button.title = title;
  button.dataset.active = "false";
  button.setAttribute("aria-pressed", "false");
}
configureChartAreaButton(chartAreaFvgButton, "chart-fvg-toggle", "FVG", "Fair Value Gaps");
configureChartAreaButton(
  chartAreaSupplyDemandButton,
  "chart-supply-demand-toggle",
  "S/D",
  "Supply and demand zones"
);
configureChartAreaButton(
  chartAreaLiquidityButton,
  "chart-liquidity-toggle",
  "LIQ",
  "Liquidity pools and sweeps"
);
configureChartAreaButton(
  chartAreaStructureButton,
  "chart-structure-toggle",
  "STR",
  "Market structure: BOS and CHoCH"
);
configureChartAreaButton(
  chartAreaSessionRangeButton,
  "chart-session-range-toggle",
  "ORB",
  "Asia session range"
);
configureChartAreaButton(
  chartAreaDivergenceButton,
  "chart-divergence-toggle",
  "DIV",
  "RSI regular divergence"
);
chartAreasButton.type = "button";
chartAreasButton.id = "chart-areas-toggle";
chartAreasButton.className = "chart-toggle";
chartAreasButton.title = "Chart areas";
chartAreasButton.textContent = "Areas";
chartAreasButton.setAttribute("aria-expanded", "false");
chartAreasButton.setAttribute("aria-controls", "chart-areas-menu");
chartAreasPanel.id = "chart-areas-menu";
chartAreasPanel.className = "chart-areas-menu";
chartAreasPanel.hidden = true;
chartAreasPanel.setAttribute("role", "group");
chartAreasPanel.setAttribute("aria-label", "Chart areas");
configureChartAreaButton(
  chartAreaPatternButton,
  "chart-pattern-toggle",
  "PAT",
  "Candlestick patterns"
);
configureChartAreaButton(
  chartAreaIchimokuButton,
  "chart-ichimoku-toggle",
  "ICHI",
  "Ichimoku cloud and lines"
);
configureChartAreaButton(
  chartAreaFibonacciButton,
  "chart-fibonacci-toggle",
  "FIB",
  "Automatic Fibonacci retracement"
);
configureChartAreaButton(
  chartAreaPivotButton,
  "chart-pivot-toggle",
  "PIV",
  "Classic pivot points from previous day"
);
chartAreasPanel.append(
  chartAreaFvgButton,
  chartAreaSupplyDemandButton,
  chartAreaLiquidityButton,
  chartAreaStructureButton,
  chartAreaSessionRangeButton,
  chartAreaDivergenceButton,
  chartAreaPatternButton,
  chartAreaIchimokuButton,
  chartAreaFibonacciButton,
  chartAreaPivotButton
);
function setChartAreasMenuOpen(open) {
  chartAreasPanel.hidden = !open;
  chartAreasButton.setAttribute("aria-expanded", String(open));
  chartAreasButton.dataset.active = String(open);
}
function dismissChartAreasMenu(event) {
  if (chartAreasPanel.hidden) {
    return;
  }
  if (chartAreasPanel.contains(event.target) || chartAreasButton.contains(event.target)) {
    return;
  }
  setChartAreasMenuOpen(false);
}
function closeChartAreasMenuOnEscape(event) {
  if (event.key !== "Escape" || chartAreasPanel.hidden) {
    return;
  }
  setChartAreasMenuOpen(false);
  chartAreasButton.focus();
}
chartAreasButton.addEventListener("click", () => {
  setChartAreasMenuOpen(chartAreasPanel.hidden);
});
document.addEventListener("pointerdown", dismissChartAreasMenu);
document.addEventListener("keydown", closeChartAreasMenuOnEscape);
chartCardsButton.type = "button";
chartCardsButton.id = "chart-cards-toggle";
chartCardsButton.className = "chart-toggle";
chartCardsButton.textContent = "Cards";
drawerControls.append(
  supportResistanceButton,
  supportResistanceHtfButton,
  bollingerButton,
  chartAreasButton,
  chartCardsButton
);
plansButton.type = "button";
plansButton.className = "drawer-toggle";
plansButton.title = "Plans";
plansButton.textContent = "Plans";
monitoringButton.type = "button";
monitoringButton.className = "drawer-toggle";
monitoringButton.title = "Monitoring";
monitoringButton.textContent = "Monitoring";
drawerControls.append(plansButton, monitoringButton);
toastRegion.id = "notification-region";
toastRegion.setAttribute("aria-live", "polite");
toastRegion.hidden = true;
overlayStatusRegion.id = "overlay-status-region";
overlayStatusRegion.setAttribute("aria-live", "polite");
overlayStatusRegion.hidden = true;
plansPanel.id = "plans-drawer";
plansPanel.setAttribute("aria-label", "Plans");
historyPanel.id = "history-drawer";
historyPanel.setAttribute("aria-label", "Monitoring");
chartLeftStack.className = "chart-left-stack";
chartLeftStack.append(timeframeOverlayRoot, decisionRoot, marketMetricsRoot);
const chartCardsVisibility = new ChartCardsVisibility({
  container: chartLeftStack,
  button: chartCardsButton
});
chartAreas = new ChartAreasController({
  symbol: SYMBOL,
  activeTimeframe: () => timeframe.value,
  fetchAreas: fetchChartAreas,
  renderer: chartAreasRenderer,
  buttons: {
    fvg: chartAreaFvgButton,
    supplyDemand: chartAreaSupplyDemandButton,
    liquidity: chartAreaLiquidityButton,
    structure: chartAreaStructureButton,
    sessionRange: chartAreaSessionRangeButton,
    divergence: chartAreaDivergenceButton,
    pattern: chartAreaPatternButton,
    ichimoku: chartAreaIchimokuButton,
    fibonacci: chartAreaFibonacciButton,
    pivot: chartAreaPivotButton
  },
  guardNonFatal: (scope, operation) => errors.guard(scope, operation),
  onChange: renderMonitoringUi
});
document.querySelector("#app").append(drawerControls, chartAreasPanel, toastRegion, overlayStatusRegion, plansPanel, historyPanel);
document.querySelector("#app").append(chartLeftStack);

const timeframeOverlayCard = new TimeframeOverlayCard(timeframeOverlayRoot, {
  onNavigate: async (interval) => {
    timeframe.value = interval;
    await switchTimeframe(interval);
  }
});

const plansDrawer = new PlansDrawer(plansPanel, {
  store: monitoring,
  currentTimeframe: () => timeframe.value,
  onVisibilityChange: (plan, visible) => {
    monitoring.setVisibility(plan, visible);
    renderMonitoringUi();
  },
  onNavigateTimeframe: async (interval) => {
    timeframe.value = interval;
    await switchTimeframe(interval);
  },
  onSelect: (entityId) => {
    monitoring.select(entityId);
    monitoring.markSeen();
    renderMonitoringUi();
  }
});
const replay = new HistoryReplayController({
  chart,
  overlays: overlayRenderer,
  fetchTrade: fetchVirtualTrade,
  fetchCandles,
  toChartCandle,
  refreshLive: () => controller.switchTo(timeframe.value)
});
replayRef.current = replay;
const historyDrawer = new HistoryDrawer(historyPanel, {
  fetchPage: fetchVirtualTrades,
  onError: (scope, error) => errors.report(scope, error),
  onCaptureSnapshot: () =>
    errors.guard("scalping-audit-snapshot", async () => {
      await createScalpingAuditSnapshot({ symbol: SYMBOL });
      await Promise.all([
        loadScalpingDashboard(),
        loadScalpingAuditSnapshots(),
        loadScalpingAuditComparison()
      ]);
    }),
  onLoadMoreSnapshots: () =>
    errors.guard("scalping-audit-snapshots", () =>
      loadScalpingAuditSnapshotsPage({ append: true })
    ),
  onReplay: async (trade) => {
    await replay.start({
      tradeId: trade.virtualTradeId,
      symbol: SYMBOL,
      interval: trade.timeframe || timeframe.value
    });
    renderStatus(replay.statusText);
    renderMonitoringUi();
  }
});
historyDrawer.setFilter("symbol", SYMBOL);
// Click live status while replaying to return to live (parity with Leptos Return Live).
status.style.cursor = "pointer";
status.title = "Click during HISTORY REPLAY to return live";
status.addEventListener("click", () => {
  if (!replay.displaysHistoryReplay()) {
    return;
  }
  errors.guard("return-live", async () => {
    await replay.returnLive();
    renderStatus(replay.statusText);
    renderMonitoringUi();
  });
});

const drawers = new DrawerController({
  plansButton,
  monitoringButton,
  plansDrawer,
  monitoringDrawer: historyDrawer,
  protectedElements: [drawerControls, plansPanel, historyPanel],
  shouldDismiss: shouldDismissDrawers,
  renderMonitoring: renderMonitoringUi,
  onMonitoringOpen: () => {
    if (historyDrawer.isOpen && historyDrawer.items.length === 0) {
      errors.guard("monitoring-history", () => historyDrawer.loadNext());
    }
    errors.guard("scalping-dashboard", loadScalpingDashboard);
    errors.guard("scalping-audit-snapshots", loadScalpingAuditSnapshots);
    errors.guard("scalping-audit-comparison", loadScalpingAuditComparison);
  }
});
drawers.bind();
supportResistance.bind();
chartAreas.bind();

const monitoringController = new MonitoringController({
  store: monitoring,
  notifications,
  replay,
  symbol: SYMBOL,
  fetchSnapshot: fetchMonitoringSnapshot,
  openStream: openMonitoringStream,
  activeTimeframe: () => timeframe.value,
  eventBelongsToActiveTimeframe: eventBelongsToTimeframe,
  showNotifications,
  primeNotifier: primeOverlayNotifier,
  render: renderMonitoringUi,
  refreshDashboard: loadScalpingDashboard,
  guardNonFatal: (scope, operation) => errors.guard(scope, operation)
});

function renderMonitoringUi() {
  const state = monitoringUiState();
  const activeCount = activeOverlayCount(state, timeframe.value);
  plansButton.dataset.unread = activeCount;
  monitoringButton.dataset.unread = activeCount;
  plansDrawer.render(state);
  historyDrawer.setLiveEvents(monitoring.events);
  timeframeOverlayCard.render({
    timeframes: chartMetricTimeframes(),
    overlays: state.overlays,
    currentTimeframe: timeframe.value
  });
  if (replay.displaysHistoryReplay()) {
    // Match Leptos: decision follows replayed trade, not live monitoring.
    decisionCard.render({
      timeframe: replay.replayInterval || timeframe.value,
      recommendations: replay.replayDecisionOverlays?.recommendations || [],
      virtualTrades: replay.replayDecisionOverlays?.virtualTrades || [],
      visibility: {}
    });
  } else {
    decisionCard.render({
      timeframe: timeframe.value,
      overlays: state.overlays
    });
  }
  if (replay.acceptLiveChartUpdate()) {
    overlayRenderer.render({
      timeframe: timeframe.value,
      overlays: state.overlays,
      selectedId: monitoring.selectedId
    });
    overlayNotifier.sync({
      timeframe: timeframe.value,
      overlays: state.overlays
    });
    supportResistance.render();
    chartAreas.render();
  }
  marketMetrics.render();
}

function monitoringUiState() {
  const recommendations = [...monitoring.recommendations.values()];
  const virtualTrades = [...monitoring.virtualTrades.values()];
  return {
    recommendations,
    virtualTrades,
    overlays: buildPlanOverlays({
      recommendations,
      virtualTrades,
      visibility: monitoring.visibility
    }),
    summaries: monitoring.summaries,
    health: monitoring.health
  };
}

function primeOverlayNotifier() {
  const state = monitoringUiState();
  overlayNotifier.prime({
    timeframe: timeframe.value,
    overlays: state.overlays
  });
}

function showNotifications(messages) {
  if (messages.length === 0) {
    return;
  }
  showNotification(messages.at(-1));
}

function showNotification(message) {
  showToast(message);
}

function renderOverlayStatus(message) {
  renderOutputMessage(overlayStatusRegion, message);
}

function chartMetricTimeframes() {
  return chartCardTimeframes(marketTimeframes);
}

async function bootstrap() {
  const markets = await fetchMarkets();
  const market = markets.find((item) => item.symbol === SYMBOL);
  if (!market) {
    throw new Error(`${SYMBOL} is not available`);
  }

  marketTimeframes = [...market.intervals];
  for (const interval of marketTimeframes) {
    timeframe.add(new Option(interval, interval));
  }
  timeframe.value = DEFAULT_INTERVAL;
  timeframe.addEventListener("change", () => {
    errors.guard("timeframe-switch", () => switchTimeframe(timeframe.value));
  });
  await switchTimeframe(timeframe.value);
  await marketMetrics.loadRsi();
  await errors.guard("market-bias", () => marketMetrics.loadBias());
  marketMetrics.startRefresh();
  await monitoringController.start({
    loadInitialData: async () => {
      await loadScalpingDashboard();
      await errors.guard("scalping-audit-snapshots", loadScalpingAuditSnapshots);
      await errors.guard("scalping-audit-comparison", loadScalpingAuditComparison);
    }
  });
}

async function switchTimeframe(interval) {
  candleCountdown.clear();
  await switchTimeframeView(interval, {
    controller,
    replay,
    clearSupportResistance: () => {
      supportResistance.clear();
    },
    renderMonitoringUi,
    loadSupportResistance: (timeframe) => supportResistance.load(timeframe),
    renderMarketMetrics: () => marketMetrics.render()
  });
  errors.guard("range-forecast", () => marketMetrics.loadRangeForecast());
  errors.guard("chart-areas", () => chartAreas.load(interval));
}

async function loadScalpingDashboard() {
  scalpingDashboardAbort?.abort();
  const abort = new AbortController();
  scalpingDashboardAbort = abort;
  const dashboard = await fetchScalpingDashboard({
    symbol: SYMBOL,
    signal: abort.signal
  });
  if (scalpingDashboardAbort !== abort) {
    return;
  }
  scalpingDashboard = dashboard;
  historyDrawer.setDashboard(scalpingDashboard);
}

async function loadScalpingAuditSnapshots() {
  return loadScalpingAuditSnapshotsPage({ append: false });
}

async function loadScalpingAuditSnapshotsPage({ append = false } = {}) {
  scalpingAuditSnapshotsAbort?.abort();
  const abort = new AbortController();
  scalpingAuditSnapshotsAbort = abort;
  const page = await fetchScalpingAuditSnapshots({
    symbol: SYMBOL,
    cursor: append ? scalpingAuditSnapshotsNextCursor : null,
    limit: 8,
    signal: abort.signal
  });
  if (scalpingAuditSnapshotsAbort !== abort) {
    return;
  }
  scalpingAuditSnapshots = append
    ? [...scalpingAuditSnapshots, ...page.items]
    : page.items;
  scalpingAuditSnapshotsNextCursor = page.nextCursor;
  historyDrawer.setAuditSnapshots(scalpingAuditSnapshots);
  historyDrawer.setAuditSnapshotPaging(scalpingAuditSnapshotsNextCursor !== null);
}

async function loadScalpingAuditComparison() {
  scalpingAuditComparisonAbort?.abort();
  const abort = new AbortController();
  scalpingAuditComparisonAbort = abort;
  const comparison = await fetchScalpingAuditComparison({
    symbol: SYMBOL,
    signal: abort.signal
  });
  if (scalpingAuditComparisonAbort !== abort) {
    return;
  }
  scalpingAuditComparison = comparison;
  historyDrawer.setAuditComparison(scalpingAuditComparison);
}

/** Adds the account button once a login is in force; local loopback use has none. */
function mountAccount(session) {
  if (!session.authRequired) {
    return;
  }
  const reload = () => window.location.reload();
  const panel = new AccountPanel({
    document,
    api: authApi,
    session,
    onSignedOut: reload,
    confirm: (text) => window.confirm(text)
  });
  const accountButton = document.createElement("button");
  accountButton.type = "button";
  accountButton.className = "drawer-toggle";
  accountButton.title = "Account";
  accountButton.textContent = "Account";
  accountButton.addEventListener("click", () => panel.open());
  drawerControls.append(accountButton);
  watchSession({
    api: authApi,
    onLost: reload,
    setInterval: (callback, ms) => window.setInterval(callback, ms),
    clearInterval: (timer) => window.clearInterval(timer)
  });
}

ensureSignedIn({ document, api: authApi })
  .then((session) => {
    mountAccount(session);
    return bootstrap();
  })
  .catch((error) => {
    console.error("Gold monitoring bootstrap failed", error);
    renderStatus("DEGRADED");
  });
window.addEventListener("beforeunload", () => {
  document.removeEventListener("pointerdown", dismissChartAreasMenu);
  document.removeEventListener("keydown", closeChartAreasMenuOnEscape);
  monitoringController.stop();
  chartCardsVisibility.teardown();
  drawers.teardown();
  supportResistance.teardown();
  chartAreas.teardown();
  marketMetrics.teardown();
  scalpingDashboardAbort?.abort();
  scalpingAuditSnapshotsAbort?.abort();
  scalpingAuditComparisonAbort?.abort();
  controller.teardown();
  candleCountdown.destroy();
  chart.destroy();
});
