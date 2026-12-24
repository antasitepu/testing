export function renderOutputMessage(element, message) {
  const value = String(message || "");
  element.value = value;
  element.textContent = value;
  element.hidden = value.length === 0;
}

export function createTransientOutput(
  element,
  {
    durationMs = 4000,
    setTimeoutFn = globalThis.setTimeout,
    clearTimeoutFn = globalThis.clearTimeout
  } = {}
) {
  let timer = null;
  return (message) => {
    const value = String(message || "");
    if (!value) {
      return;
    }
    renderOutputMessage(element, value);
    if (timer !== null) {
      clearTimeoutFn(timer);
    }
    timer = setTimeoutFn(() => {
      renderOutputMessage(element, "");
      timer = null;
    }, durationMs);
  };
}
