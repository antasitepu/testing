export function startMetricRefresh({
  refresh,
  intervalMs,
  onError,
  setInterval = globalThis.setInterval,
  clearInterval = globalThis.clearInterval
}) {
  let stopped = false;
  const intervalId = setInterval(() => {
    if (stopped) {
      return;
    }
    Promise.resolve(refresh()).catch((error) => onError?.(error));
  }, intervalMs);

  return () => {
    if (stopped) {
      return;
    }
    stopped = true;
    clearInterval(intervalId);
  };
}
