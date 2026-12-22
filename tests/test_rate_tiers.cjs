#!/usr/bin/env node
"use strict";
/* 速率色阶单测：从 overlay.js 抽取 RATE_TIERS 与 rateTone 验证分档边界与图例数量。 */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const overlayPath = path.join(__dirname, "..", "plugins", "zcode-token-monitor", "overlay.js");
const src = fs.readFileSync(overlayPath, "utf8");
const m = src.match(/  \/\* 速率色阶[\s\S]*?function rateTone\(tps\) \{[\s\S]*?\n  \}/);
if (!m) {
  console.error("RATE_TIERS / rateTone block not found in overlay.js");
  process.exit(1);
}
const sandbox = {};
vm.runInNewContext(m[0] + "\nthis.tiers = RATE_TIERS; this.rateTone = rateTone;", sandbox);

const assert = require("assert");
assert.strictEqual(sandbox.tiers.length, 4, "expected exactly 4 rate tiers");

const cases = [
  [0, "—"], [null, "—"], [-5, "—"],
  [0.1, "慢"], [15, "慢"], [50, "慢"], [79.9, "慢"],
  [80, "一般"], [100, "一般"], [159.9, "一般"],
  [160, "快"], [200, "快"], [239.9, "快"],
  [240, "极快"], [300, "极快"], [1000, "极快"],
];
for (const [tps, label] of cases) {
  assert.strictEqual(sandbox.rateTone(tps).label, label, `tps=${tps} should be ${label}`);
}
const ranges = Array.from(sandbox.tiers, (t) => `${t.label}: ${t.range}`);
assert.deepStrictEqual(ranges, ["慢: < 80 t/s", "一般: 80 ~ 160 t/s", "快: 160 ~ 240 t/s", "极快: ≥ 240 t/s"]);
console.log(`Rate tiers OK (${cases.length} cases): ${ranges.join(" / ")}`);
