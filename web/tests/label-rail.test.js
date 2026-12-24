import test from "node:test";
import assert from "node:assert/strict";
import {
  LabelRail,
  layoutLabels
} from "../src/label-rail.js";

const REQUIRED_OVERLAY_LABELS = [
  "ict - buy", "smc - sell", "ict - entry", "smc - tp", "rsi - sl", "trend - trailing sl"
];

test("layout separates overlapping labels and preserves connector targets", () => {
  const labels = [
    label("entry", 100, "ict - entry"),
    label("target", 104, "ict - tp"),
    label("stop", 108, "ict - sl")
  ];

  const result = layoutLabels(labels, {
    top: 40,
    bottom: 180,
    minimumGap: 28,
    labelHeight: 24
  });

  assert.deepEqual(result.map((item) => item.id), ["entry", "target", "stop"]);
  assert(result[1].top - result[0].top >= 28);
  assert(result[2].top - result[1].top >= 28);
  assert.deepEqual(result.map((item) => item.connectorY), [100, 104, 108]);
});

test("layout clamps labels inside viewport while keeping stable order", () => {
  const result = layoutLabels(
    [
      label("a", 4, "ict - buy"),
      label("b", 9, "smc - sell"),
      label("c", 11, "rsi - tp"),
      label("d", 118, "qm - trailing sl")
    ],
    { top: 10, bottom: 130, minimumGap: 24, labelHeight: 20 }
  );

  assert.deepEqual(result.map((item) => item.id), ["a", "b", "c", "d"]);
  assert.equal(result[0].top, 10);
  assert(result.at(-1).top + result.at(-1).height <= 130);
  for (let index = 1; index < result.length; index += 1) {
    assert(result[index].top - result[index - 1].top >= 24);
  }
});

test("layout resizes deterministically and fits the longest required label", () => {
  const desktop = layoutLabels(
    [label("long", 80, "trend - trailing sl")],
    { top: 0, bottom: 200, minimumGap: 24, railWidth: 220 }
  );
  const mobile = layoutLabels(
    [label("long", 80, "trend - trailing sl")],
    { top: 0, bottom: 200, minimumGap: 24, railWidth: 128 }
  );

  assert(desktop[0].width > mobile[0].width);
  assert.equal(mobile[0].width, 128);
  assert.equal(mobile[0].wrap, true);
  for (const text of REQUIRED_OVERLAY_LABELS) {
    assert(layoutLabels([label(text, 80, text)], { top: 0, bottom: 200, railWidth: 220 })[0].width <= 220);
  }
});

test("layout supports the compact overlay label column beside the price axis", () => {
  const result = layoutLabels(
    [label("entry", 80, "qm - sell")],
    { top: 0, bottom: 200, railWidth: 112 }
  );

  assert.equal(result[0].width <= 112, true);
  assert.equal(result[0].wrap, false);
});

test("required overlay labels use lowercase single-line wording", () => {
  for (const text of REQUIRED_OVERLAY_LABELS) {
    assert.equal(text, text.toLowerCase());
    assert(!text.includes("\n"));
    assert(text.includes(" - "));
  }
});

test("label rail coalesces rendering to one frame and renders latest labels", () => {
  const frames = [];
  const root = fakeRoot();
  const rail = new LabelRail(root, {
    requestFrame(callback) {
      frames.push(callback);
      return frames.length;
    },
    cancelFrame() {}
  });

  rail.schedule([label("old", 90, "ict - buy")], { top: 0, bottom: 200 });
  rail.schedule([label("new", 90, "smc - sell")], { top: 0, bottom: 200 });

  assert.equal(frames.length, 1);
  frames[0]();

  assert.deepEqual(root.children.map((child) => child.dataset.labelId), ["new"]);
  assert.equal(root.children[0].textContent, "smc - sell");
  assert.equal(root.hidden, false);
});

test("label rail hides when it has no labels or is cleared", () => {
  const root = fakeRoot();
  const rail = new LabelRail(root, {
    requestFrame(callback) {
      callback();
      return 1;
    },
    cancelFrame() {}
  });

  rail.render([label("old", 90, "ict - buy")], { top: 0, bottom: 200 });
  assert.equal(root.hidden, false);

  rail.render([], { top: 0, bottom: 200 });
  assert.equal(root.hidden, true);
  assert.deepEqual(root.children, []);
});

test("label rail clears scheduled work on timeframe switch or destroy", () => {
  let canceled = 0;
  const root = fakeRoot();
  const rail = new LabelRail(root, {
    requestFrame() {
      return 9;
    },
    cancelFrame(id) {
      assert.equal(id, 9);
      canceled += 1;
    }
  });

  rail.schedule([label("old", 90, "ict - buy")], { top: 0, bottom: 200 });
  rail.clear();
  rail.destroy();

  assert.equal(canceled, 1);
  assert.deepEqual(root.children, []);
});

function label(id, y, text) {
  return {
    id,
    y,
    text,
    color: "#22D3EE"
  };
}

function fakeRoot() {
  return {
    children: [],
    classList: { add() {} },
    hidden: false,
    replaceChildren(...children) {
      this.children = children;
    }
  };
}
