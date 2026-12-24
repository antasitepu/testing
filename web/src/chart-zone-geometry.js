export function visibleZoneGeometry({
  startCoordinate,
  endCoordinate,
  viewportWidth
}) {
  const start = finiteNumber(startCoordinate);
  const end = finiteNumber(endCoordinate);
  if (start === null || end === null) {
    return null;
  }
  const width = Math.max(0, finiteNumber(viewportWidth) ?? 0);
  if (end <= 0 || start >= width) {
    return null;
  }
  const left = Math.max(0, start);
  const right = width > 0 ? Math.min(width, end) : end;
  if (right <= left) {
    return null;
  }
  return {
    left,
    width: Math.max(3, right - left),
    startOffscreenLeft: start < 0,
    startVisible: start >= 0 && start <= width
  };
}

function finiteNumber(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}
