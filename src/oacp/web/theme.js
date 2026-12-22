/* 主题：一个 key、一条规则，两处读。
 *
 * 面板（`app.js`）与社区页（`community.js`）都要把「人选的主题」变成
 * `<html data-theme>`。抄第二遍的失效方向很坏：规则一改（多一个取值、默认变
 * 一下），社区页静默地留在旧行为上 —— 症状是「面板里选了浅色、点进社区还是
 * 深色」，没有报错、没有测试变红。
 *
 * 所以 key 与规则都只在这里写一份，两个入口都从这里取。
 */

/** 主题偏好存在哪（面板与社区页共用同一个 key）。 */
export const THEME_KEY = "oacp.theme";

/** 三个取值；其余一律当 `auto`。冻结：它会被交给 schema 构造器。 */
export const THEME_VALUES = Object.freeze(["light", "dark", "auto"]);

/** 每个取值的说法（schema 的 description 由它拼，别在别处再写一遍三种）。 */
export const THEME_HINTS = Object.freeze({
  light: "浅色",
  dark: "深色",
  auto: "跟随系统",
});

/** `localStorage` 在隐私模式下**取属性**就抛，不是取不到值才抛。 */
export function safeStorage() {
  try {
    return globalThis.localStorage;
  } catch {
    return null;
  }
}

/**
 * 读存下来的主题；读不到（没存过 / 隐私模式 / 存储被拦）一律 `null` = 没选过。
 *
 * 「取存储、取不到 = 没选过」这一步两个入口共用一份：抄第二遍的话，以后改回退
 * 行为（比如「值非法时保留上一次的主题」）要改两处，社区页还会静默漂移。
 */
export function readStoredTheme(storage = safeStorage()) {
  try {
    return storage ? storage.getItem(THEME_KEY) : null;
  } catch {
    return null;
  }
}

/** 写回主题偏好；写不进（隐私模式 / 存储被拦）就静默 —— 本次浏览仍然生效。 */
export function storeTheme(value, storage = safeStorage()) {
  const theme = normalizeTheme(value);
  try {
    if (storage) storage.setItem(THEME_KEY, theme);
  } catch {
    /* no storage: the choice still holds for this page view */
  }
  return theme;
}

/**
 * 把存下来的主题选择搬到 `<html>` 上，返回真正生效的取值。
 *
 * 两个入口（面板 `app.js` 与社区页 `community.js`）都调它：读存储、取不到 =
 * 没选过、`auto` = 删属性 —— 这三条规则只有这一份。`storage` / `root` 可注入，
 * 判据能在没有浏览器的进程里被钉住。
 */
export function applyStoredTheme(options = {}) {
  const { storage, root } = options || {};
  const store = storage === undefined ? safeStorage() : storage;
  const element =
    root === undefined ? (globalThis.document && globalThis.document.documentElement) : root;
  return applyThemeValue(element, readStoredTheme(store));
}

/** 把任意输入收敛成三个取值之一（由 `THEME_VALUES` 推，不另写一份字面量）。 */
export function normalizeTheme(value) {
  return THEME_VALUES.includes(value) ? value : "auto";
}

/**
 * 把主题写到 `<html>` 上，返回真正生效的取值。
 *
 * `auto` = **删掉属性**，交给 `styles.css` 的 `prefers-color-scheme` 块；
 * 写成 `data-theme="auto"` 会让 `:root[data-theme="dark"]` 与
 * `:root:not([data-theme="light"])` 两条都不成立 —— 深色系统上反而变浅。
 *
 * `element` 可以是 `null`（没有 document 的进程）：那时只做归一化，不碰 DOM。
 */
export function applyThemeValue(element, value) {
  const theme = normalizeTheme(value);
  if (!element || !element.dataset) return theme;
  if (theme === "auto") delete element.dataset.theme;
  else element.dataset.theme = theme;
  return theme;
}
