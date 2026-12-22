/* 主题规则的行为测试。
 *
 * `theme.js` 是纯逻辑：归一化、`auto` 必须**删掉**属性、存储读不到 = 没选过。
 * 这三条是面板与社区页共用的判据 —— 只 grep 字符串证明不了它们，所以这里
 * 用假 storage / 假元素把每条规则钉住。
 */

import test from "node:test";
import assert from "node:assert/strict";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const WEB = join(HERE, "..", "..", "src", "oacp", "web");

const theme = await import(pathToFileURL(join(WEB, "theme.js")).href);
const {
  THEME_KEY,
  THEME_VALUES,
  THEME_HINTS,
  normalizeTheme,
  applyThemeValue,
  readStoredTheme,
  storeTheme,
  applyStoredTheme,
} = theme;

/** 一个只认 `oacp.theme` 的假 storage；`throws` 模拟隐私模式。 */
function fakeStorage(value, { throws = false } = {}) {
  const writes = [];
  return {
    writes,
    getItem(key) {
      if (throws) throw new Error("SecurityError: storage is blocked");
      return key === THEME_KEY ? value : null;
    },
    setItem(key, next) {
      if (throws) throw new Error("SecurityError: storage is blocked");
      writes.push([key, next]);
    },
  };
}

test("the key and the three values are declared once", () => {
  assert.equal(THEME_KEY, "oacp.theme");
  assert.deepEqual(THEME_VALUES, ["light", "dark", "auto"]);
  // 每个取值都要有说法：schema 的 description 由这两张表拼，缺一条就会把
  // `x=undefined` 发给模型，而没有任何测试会红。
  assert.deepEqual(Object.keys(THEME_HINTS), [...THEME_VALUES]);
});

test("anything that is not light or dark normalises to auto", () => {
  assert.equal(normalizeTheme("light"), "light");
  assert.equal(normalizeTheme("dark"), "dark");
  assert.equal(normalizeTheme("auto"), "auto");
  for (const value of [null, undefined, "", "blue", 0, false, {}, ["dark"]]) {
    assert.equal(normalizeTheme(value), "auto", `${String(value)} must normalise to auto`);
  }
});

test("auto deletes the attribute instead of writing data-theme=auto", () => {
  // 写成 `data-theme="auto"` 会让 `:root[data-theme="dark"]` 与
  // `:root:not([data-theme="light"])` 两条都不成立 —— 深色系统上反而变浅。
  const root = { dataset: { theme: "dark" } };
  assert.equal(applyThemeValue(root, "auto"), "auto");
  assert.ok(!("theme" in root.dataset), "auto 必须把已有属性删掉");

  const other = { dataset: {} };
  assert.equal(applyThemeValue(other, "dark"), "dark");
  assert.equal(other.dataset.theme, "dark");
  assert.equal(applyThemeValue(other, "light"), "light");
  assert.equal(other.dataset.theme, "light");
});

test("no element is not a crash", () => {
  // 这个模块在 node 里被 import（没有 document）：函数必须能安全地什么都不做。
  assert.equal(applyThemeValue(null, "dark"), "dark");
  assert.equal(applyThemeValue(undefined, "blue"), "auto");
});

test("reading a stored choice: absent or blocked both mean 'never chosen'", () => {
  assert.equal(readStoredTheme(fakeStorage("dark")), "dark");
  assert.equal(readStoredTheme(fakeStorage(null)), null);
  assert.equal(readStoredTheme(fakeStorage("dark", { throws: true })), null);
  assert.equal(readStoredTheme(null), null);
});

test("writing a choice normalises it, and a blocked storage stays silent", () => {
  const storage = fakeStorage(null);
  assert.equal(storeTheme("dark", storage), "dark");
  assert.deepEqual(storage.writes, [[THEME_KEY, "dark"]]);
  // 非法值写回的是归一化后的 auto，不是原样写进去。
  assert.equal(storeTheme("blue", storage), "auto");
  assert.deepEqual(storage.writes[1], [THEME_KEY, "auto"]);

  // 隐私模式：写不进也不抛 —— 本次浏览仍然生效。
  assert.equal(storeTheme("dark", fakeStorage(null, { throws: true })), "dark");
  assert.equal(storeTheme("dark", null), "dark");
});

test("applyStoredTheme reads and applies in one step, for both entry points", () => {
  const root = { dataset: { theme: "light" } };
  assert.equal(applyStoredTheme({ storage: fakeStorage("dark"), root }), "dark");
  assert.equal(root.dataset.theme, "dark");

  // 没存过 / 读不到：删掉属性，交给 prefers-color-scheme。
  const fresh = { dataset: { theme: "dark" } };
  assert.equal(applyStoredTheme({ storage: fakeStorage(null), root: fresh }), "auto");
  assert.ok(!("theme" in fresh.dataset));

  // 没有 document 的进程：只归一化，不碰 DOM。
  assert.equal(applyStoredTheme({ storage: fakeStorage("dark"), root: null }), "dark");
  assert.equal(applyStoredTheme(), "auto");
  assert.equal(applyStoredTheme(null), "auto");
});

test("a localStorage that throws on property access is 'never chosen'", () => {
  // 隐私模式下**取 `localStorage` 这个属性本身**就抛（不是 `getItem` 才抛）：
  // 这条分支只有无参调用才走得到，而它正是两个入口的那一次调用。
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    get() {
      throw new Error("SecurityError: storage is blocked");
    },
  });
  try {
    assert.equal(applyStoredTheme(), "auto");
    assert.equal(readStoredTheme(), null);
  } finally {
    if (descriptor) Object.defineProperty(globalThis, "localStorage", descriptor);
    else delete globalThis.localStorage;
  }
});
