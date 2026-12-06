/**
 * 一条回答的用时怎么念出来。
 *
 * 钉住的是三件事，都是会出错的地方：
 *  1. 「没有用时」不能变成「0 秒」——会话里「这一轮没有可测的起点」与「同一秒内
 *     就到了」是两件事，前者该什么都不显示。
 *  2. 精度只在真有的地方露出来：服务端整秒，抽屉里十秒以内有小数。
 *  3. 进位要到下一个单位：59.6 秒是「1 分 00 秒」，不是「60 秒」。
 *
 * Run with `node --test "tests/js/*.test.mjs"`（`tests/test_js.py` 会跑它，所以
 * `pytest` 与 CI 都会执行这个文件）。
 */

import test from "node:test";
import assert from "node:assert/strict";

import { formatDuration, toSeconds } from "../../src/oacp/web/duration.js";

/** 一份最小的翻译函数：只认这几个键，单位词由测试自己给。 */
const LABELS = {
  // 真实 DICT 里这一条**没有**占位符（`不到 1 秒` / `under 1s`），镜像要照抄这一点：
  // 留一个 {n} 在夹具里，等于把「这里该传一个数」写进断言，实现改了也照样绿。
  "dur.under": "under 1s",
  "dur.s": "{n}s",
  "dur.ms": "{m}m {s}s",
  "dur.hm": "{h}h {m}m",
};

const t = (key, vars) => {
  const template = LABELS[key] ?? key;
  if (!vars) return template;
  return template.replace(/\{(\w+)\}/g, (whole, name) =>
    Object.prototype.hasOwnProperty.call(vars, name) ? String(vars[name]) : whole,
  );
};

test("toSeconds only accepts plain non-negative decimal numbers", () => {
  // 抽屉把它存进 localStorage、格式化把它念出来 —— 两处必须同一份判据，
  // 否则会变成「存下来的被丢掉、屏幕上却显示」。
  assert.equal(toSeconds(0), 0);
  assert.equal(toSeconds(3.4), 3.4);
  assert.equal(toSeconds("12"), 12);
  // `"0x10"` / `"1e3"` 也是「不像用时」：`Number()` 会分别读成 16 与 1000，
  // 一个手改过的存储值就会变成像模像样的错数。
  for (const missing of [
    null,
    undefined,
    "",
    "   ",
    "0x10",
    "1e3",
    "12s",
    true,
    false,
    [],
    {},
    Number.NaN,
    -1,
  ]) {
    assert.equal(toSeconds(missing), undefined, `missing=${JSON.stringify(missing)}`);
  }
});

test("no duration is not zero seconds", () => {
  for (const missing of [null, undefined, ""]) {
    assert.equal(formatDuration(missing, t), "", `missing=${String(missing)}`);
  }
});

test("a number that cannot be a duration prints nothing", () => {
  for (const junk of ["soon", Number.NaN, Number.POSITIVE_INFINITY, -1, -0.5]) {
    assert.equal(formatDuration(junk, t), "", `junk=${String(junk)}`);
  }
});

test("under a second says so instead of printing a fake zero", () => {
  assert.equal(formatDuration(0, t), "under 1s");
  assert.equal(formatDuration(0.4, t), "under 1s");
});

test("ten seconds keeps a tenth, and drops it when it is zero", () => {
  // 1~10 秒：抽屉侧的小数是真的（`Date.now()`），所以留着。
  assert.equal(formatDuration(1, t), "1s");
  assert.equal(formatDuration(3.4, t), "3.4s");
  assert.equal(formatDuration(9.94, t), "9.9s");
  // 9.96 还落在小数区，但四舍五入后跨到 10 —— 必须念「10s」，不能漏成「10.0s」
  // （换成 `value.toFixed(1)` 的实现会在这里露出来）。
  assert.equal(formatDuration(9.96, t), "10s");
});

test("beyond ten seconds a tenth is noise", () => {
  assert.equal(formatDuration(10, t), "10s");
  assert.equal(formatDuration(42.4, t), "42s");
  assert.equal(formatDuration(42.6, t), "43s");
});

test("rounding up into the next unit does not print 60 seconds", () => {
  assert.equal(formatDuration(59.6, t), "1m 00s");
  assert.equal(formatDuration(60, t), "1m 00s");
  assert.equal(formatDuration(125, t), "2m 05s");
  assert.equal(formatDuration(3599.7, t), "1h 00m");
  assert.equal(formatDuration(3600, t), "1h 00m");
  assert.equal(formatDuration(7260, t), "2h 01m");
});

test("a string number still works, because JSON says so", () => {
  // 服务端给的是 int，但调用方可能从 DOM / 存储里捡到字符串；两种情况都不该炸。
  assert.equal(formatDuration("12", t), "12s");
  assert.equal(formatDuration(true, t), "", "boolean is missing, not one second");
});
