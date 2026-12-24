const WIB_OFFSET_SECONDS = 7 * 60 * 60;

export function formatWibCrosshairTime(time) {
  const date = wibDate(time);
  return `${datePart(date)} ${timePart(date)} WIB`;
}

export function formatWibTick(time, tickMarkType) {
  const date = wibDate(time);
  if (tickMarkType === 0) {
    return String(date.getUTCFullYear());
  }
  if (tickMarkType === 1) {
    return monthName(date);
  }
  if (tickMarkType === 2) {
    return `${pad(date.getUTCDate())} ${monthName(date)}`;
  }
  return timePart(date);
}

function wibDate(time) {
  const seconds = typeof time === "number" ? time : Date.parse(time) / 1000;
  return new Date((seconds + WIB_OFFSET_SECONDS) * 1000);
}

function datePart(date) {
  return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())}`;
}

function timePart(date) {
  return `${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())}`;
}

function monthName(date) {
  return ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"][
    date.getUTCMonth()
  ];
}

function pad(value) {
  return String(value).padStart(2, "0");
}
