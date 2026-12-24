export async function switchTimeframeView(
  interval,
  {
    controller,
    replay = null,
    resetActiveVolume,
    clearSupportResistance,
    renderMonitoringUi,
    loadSupportResistance,
    renderMarketMetrics
  }
) {
  resetActiveVolume?.();
  clearSupportResistance?.();
  renderMonitoringUi();
  // Changing timeframe leaves history replay: returnLive reloads the live chart
  // for the selected timeframe, so live candles never land under replay mode.
  const leavingReplay = replay?.displaysHistoryReplay() ?? false;
  if (!leavingReplay) replay?.cancelPendingReplay();
  const switched = leavingReplay
    ? await replay.returnLive()
    : await controller.switchTo(interval);
  if (switched === false) {
    return false;
  }
  if (leavingReplay) {
    renderMonitoringUi();
  }

  await loadSupportResistance(interval);
  renderMarketMetrics();
  return true;
}
