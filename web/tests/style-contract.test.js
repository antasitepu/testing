import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const cssFiles = [
  join(here, "../src/styles.css"),
  ...distCssFiles()
];

test("frontend entrypoint carries the latest cache token", () => {
  const html = readFileSync(join(here, "../index.html"), "utf8");
  assert.match(html, /src="\/src\/app\.js\?v=11"/);
});

test("toast and open drawers do not occupy the overlay label rail", () => {
  for (const file of cssFiles) {
    const css = normalizeCss(readFileSync(file, "utf8"));

    assert(
      css.includes("#notification-region{right:auto") &&
        css.includes("left:max(10px,env(safe-area-inset-left))"),
      `${file} must keep notifications away from the right label rail`
    );
    assert(
      css.includes(":has(.side-drawer[data-open=true])") &&
        css.includes(".chart-label-rail{display:none"),
      `${file} must hide the label rail while a side drawer owns that space`
    );
  }
});

test("chart price zone labels stay lowercase and single line", () => {
  for (const file of cssFiles) {
    const css = readFileSync(file, "utf8");
    const zoneBlocks = cssBlocks(css, /\.chart-price-zone\s*\{/g);
    const labelBlocks = cssBlocks(css, /\.chart-price-zone(?:::after|:after)\s*\{/g);

    assert(
      zoneBlocks.every((block) => !compact(block).includes("text-transform:uppercase")),
      `${file} must not uppercase plan overlay labels`
    );
    assert(
      labelBlocks.some((block) => compact(block).includes("white-space:nowrap")),
      `${file} must keep plan overlay labels on one line`
    );
  }
});

test("chart price zones expose start anchors and edge labels", () => {
  for (const file of cssFiles) {
    const css = readFileSync(file, "utf8");
    const normalized = normalizeCss(css);

    assert(
      normalized.includes(".chart-price-zone[data-zone-start-anchor=true]:before"),
      `${file} must draw a visible start marker for plan zones`
    );
    assert(
      normalized.includes(".chart-zone-edge-anchor"),
      `${file} must include the offscreen edge anchor marker`
    );
    assert(
      normalized.includes("content:attr(data-anchor-label)"),
      `${file} must render the offscreen anchor label from data-anchor-label`
    );
  }
});

test("chart overlay labels live in a column beside the price axis", () => {
  for (const file of cssFiles) {
    const css = readFileSync(file, "utf8");
    const normalized = normalizeCss(css);

    assert(
      normalized.includes("--chart-price-axis-width:56px"),
      `${file} must reserve a fixed price axis column`
    );
    assert(
      normalized.includes("--chart-overlay-label-column-width:112px"),
      `${file} must reserve a compact overlay label column`
    );
    assert(
      normalized.includes("right:var(--chart-price-axis-width)"),
      `${file} must place overlay labels immediately left of the price axis`
    );
  }
});

test("left cards use the same normal width", () => {
  for (const file of cssFiles) {
    const css = readFileSync(file, "utf8");
    const normalized = normalizeCss(css);

    assert(
      normalized.includes("--chart-left-card-normal-width:136px"),
      `${file} must define the shared normal left-card width`
    );
    assert(
      normalized.includes(
        ".timeframe-overlays,.decision-card,.market-metric-card{width:min(var(--chart-left-card-normal-width),100%)"
      ),
      `${file} must apply the shared normal width to overlay, decision and metric cards`
    );
    const marketMetrics = normalized.match(/\.market-metrics\{[^}]*\}/)?.[0] ?? "";
    assert(
      marketMetrics.includes("display:flex")
        && marketMetrics.includes(
          "width:min(var(--chart-left-card-normal-width),100%)"
        ),
      `${file} must size the metric stack to the shared left-card width`
    );
    assert(
      normalized.includes(".decision-card__header{grid-template-columns:1fr"),
      `${file} must render Decision header without a visible timeframe column`
    );
    assert(
      normalized.includes(".decision-card__row{grid-template-columns:1fr"),
      `${file} must stack decision row content inside the shared card width`
    );
  }
});

test("timeframe overlay card keeps the visible timeframe column", () => {
  for (const file of cssFiles) {
    const css = readFileSync(file, "utf8");
    const normalized = normalizeCss(css);

    assert(
      !normalized.includes(".timeframe-overlays__header,.timeframe-overlays__row{grid-template-columns:1fr"),
      `${file} must keep TF Overlay as TF plus Overlay columns`
    );
    assert(
      normalized.includes("grid-template-columns:34pxminmax(0,1fr)"),
      `${file} must keep the shared two-column card grid available for TF Overlay`
    );
    assert(
      normalized.includes("overflow-wrap:anywhere")
        && normalized.includes("text-overflow:clip"),
      `${file} must wrap card values instead of truncating them`
    );
  }
});

test("plan overlay zones expose level kind hooks and stay plan-colored", () => {
  for (const file of cssFiles) {
    const css = readFileSync(file, "utf8");
    const normalized = normalizeCss(css);

    assert(
      normalized.includes("data-zone-level-kind"),
      `${file} must expose overlay level kind hooks for entry target stop`
    );
    assert(
      normalized.includes(".chart-price-zone[data-zone-source=plan-overlay]"),
      `${file} must target plan overlay zones without affecting other zone types`
    );
    assert(
      normalized.includes(".chart-label-rail__item:before"),
      `${file} must keep label connectors tied to the plan label color`
    );
    assert(
      normalized.includes("--zone-anchor-offset-top") && normalized.includes("--zone-anchor-height"),
      `${file} must size the visible plan anchor from the full overlay group bounds`
    );
    assert(
      normalized.includes("border-left:0"),
      `${file} must let the shared anchor draw the plan start instead of per-level left borders`
    );
    assert(
      normalized.includes(".chart-price-zone[data-zone-label-placement=none]:after"),
      `${file} must hide internal group-zone labels from the chart surface`
    );
    const groupSelector = ".chart-price-zone[data-zone-source=plan-overlay][data-zone-level-kind=group]{";
    assert(normalized.includes(groupSelector), `${file} must style plan overlay group zones explicitly`);
    assert(
      normalized.includes("data-zone-level-kind=group]{z-index:7"),
      `${file} must keep plan overlay group zones behind level bands`
    );
    assert(
      normalized.includes("background:transparent") || normalized.includes("background:00"),
      `${file} must keep plan overlay group zones unfilled`
    );
    assert(
      normalized.includes("border-top:0") && normalized.includes("border-bottom:0") && normalized.includes("box-shadow:none"),
      `${file} must remove group zone border and shadow so only entry target stop areas are colored`
    );
  }
});

test("support resistance zones use a separate subdued visual layer", () => {
  for (const file of cssFiles) {
    const css = readFileSync(file, "utf8");
    const normalized = normalizeCss(css);

    assert(
      normalized.includes(".chart-price-zone[data-zone-source=support-resistance]"),
      `${file} must style support resistance independently from plan overlays`
    );
    assert(
      normalized.includes("data-zone-source=support-resistance]{z-index:6"),
      `${file} must keep support resistance behind plan overlay levels`
    );
    assert(
      normalized.includes("border-style:dashed"),
      `${file} must render support resistance as a subdued reference area`
    );
  }
});

function distCssFiles() {
  const distAssets = join(here, "../dist/assets");
  if (!existsSync(distAssets)) {
    return [];
  }
  return readdirSync(distAssets)
    .filter((file) => file.endsWith(".css"))
    .map((file) => join(distAssets, file));
}

function cssBlocks(css, selectorPattern) {
  const blocks = [];
  let match;
  while ((match = selectorPattern.exec(css)) !== null) {
    const bodyStart = match.index + match[0].length;
    const bodyEnd = css.indexOf("}", bodyStart);
    if (bodyEnd !== -1) {
      blocks.push(css.slice(bodyStart, bodyEnd));
    }
  }
  return blocks;
}

function compact(value) {
  return value.replace(/\s+/g, "");
}

function normalizeCss(value) {
  return compact(value)
    .replace(/::/g, ":")
    .replaceAll("\"", "")
    .replaceAll("'", "");
}
