import test from "node:test";
import assert from "node:assert/strict";
import { formatPrice, formatPriceRange } from "../src/display-format.js";

test("formats backend decimal prices without trailing zero noise", () => {
  assert.equal(formatPrice("4018.410000000000000000"), "4018.41");
  assert.equal(formatPrice("4018.000000000000000000"), "4018");
  assert.equal(formatPriceRange("4100.000000000000000000", "4150.500000000000000000"), "4100-4150.5");
});
