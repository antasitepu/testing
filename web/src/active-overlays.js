import { buildPlanOverlays } from "./plan-overlay-projection.js";

export function activeOverlayCount(state, currentTimeframe, visibility = {}) {
  const count = activeOverlayItems(state, currentTimeframe, visibility).length;
  return count > 0 ? String(count) : "";
}

export function activeOverlayItems(state, currentTimeframe, visibility = {}) {
  if (Array.isArray(state?.overlays)) {
    return state.overlays.filter((overlay) => overlay.timeframe === currentTimeframe);
  }
  return buildPlanOverlays({
    recommendations: state?.recommendations || [],
    virtualTrades: state?.virtualTrades || [],
    visibility
  }).filter((overlay) => overlay.timeframe === currentTimeframe);
}
