export class DrawerController {
  constructor({
    plansButton,
    monitoringButton,
    plansDrawer,
    monitoringDrawer,
    document = globalThis.document,
    protectedElements,
    shouldDismiss,
    renderMonitoring,
    onMonitoringOpen
  }) {
    this.plansButton = plansButton;
    this.monitoringButton = monitoringButton;
    this.plansDrawer = plansDrawer;
    this.monitoringDrawer = monitoringDrawer;
    this.document = document;
    this.protectedElements = protectedElements;
    this.shouldDismiss = shouldDismiss;
    this.renderMonitoring = renderMonitoring;
    this.onMonitoringOpen = onMonitoringOpen;
    this.onPlansClick = () => {
      this.monitoringDrawer.close();
      this.plansDrawer.toggle();
      this.renderMonitoring();
    };
    this.onMonitoringClick = () => {
      this.plansDrawer.close();
      this.monitoringDrawer.toggle();
      return this.onMonitoringOpen();
    };
    this.onPointerDown = (event) => {
      if (
        (this.plansDrawer.isOpen || this.monitoringDrawer.isOpen) &&
        this.shouldDismiss(event.target, this.protectedElements)
      ) {
        this.plansDrawer.close();
        this.monitoringDrawer.close();
      }
    };
  }

  bind() {
    this.plansButton.addEventListener("click", this.onPlansClick);
    this.monitoringButton.addEventListener("click", this.onMonitoringClick);
    this.document.addEventListener("pointerdown", this.onPointerDown);
  }

  teardown() {
    this.plansButton.removeEventListener("click", this.onPlansClick);
    this.monitoringButton.removeEventListener("click", this.onMonitoringClick);
    this.document.removeEventListener("pointerdown", this.onPointerDown);
  }
}
