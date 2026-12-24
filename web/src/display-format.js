export function formatPrice(value) {
  if (value === undefined || value === null || value === "") {
    return "";
  }
  const number = Number(value);
  if (!Number.isFinite(number)) {
    return String(value);
  }
  return number.toLocaleString("en-US", {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
    useGrouping: false
  });
}

export function formatPriceRange(low, high) {
  const formattedLow = formatPrice(low);
  const formattedHigh = formatPrice(high);
  if (!formattedLow || !formattedHigh) {
    return formattedLow || formattedHigh;
  }
  return formattedLow === formattedHigh ? formattedLow : `${formattedLow}-${formattedHigh}`;
}
