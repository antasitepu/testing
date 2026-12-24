export function shouldDismissDrawers(target, protectedElements) {
  if (!target) {
    return false;
  }
  return protectedElements.every((element) => !element?.contains?.(target));
}
