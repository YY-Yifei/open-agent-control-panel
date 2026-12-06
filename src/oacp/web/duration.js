/* 用时怎么念出来 —— 会话里的每个回答与助手抽屉的每一轮共用这一处。
 *
 * 输入是**秒**（允许小数）。两个调用方给它的精度本来就不一样：会话里的数字
 * 来自服务端秒级时钟（永远整秒），抽屉里的是浏览器 `Date.now()` 量的。所以
 * 十秒以内保留一位小数（那里的小数是真的），十秒以上舍掉（那里的小数是噪声），
 * 并且舍完要进位到下一个单位 —— 否则会出现「60 秒」这种该说「1 分」的数。
 *
 * `t` 是页面的翻译函数（`(key, vars) => string`），单位词只活在 DICT 里，不在这
 * 个文件里抄第二份。
 */

const pad = (value) => String(value).padStart(2, "0");

/**
 * 「这个值是不是一个可用的用时」——只有这一处判据。
 *
 * 抽屉要把它**存进 localStorage**，格式化要把它**念出来**；两处如果各写一份，
 * 迟早就分叉成「存下来的被丢掉、屏幕上的却显示」。所以两处都用这一个函数：
 * 认数字与**十进制**数字字符串（JSON / DOM 里捡到的是字符串），其余（`null`、
 * `undefined`、空串、`true`、对象）一律 `undefined` —— `Number(true)` 是 1、
 * `Number([])` 是 0，靠 `Number()` 硬转会把一个误传进来的是非题念成「1 秒」。
 * 字符串还要看形状：`Number("0x10")` 是 16、`Number("1e3")` 是 1000，一个被人手改过
 * 的存储值不该变成「16 秒」这种像模像样的错数 —— 只收 `12` / `3.4` 这种写法。
 *
 * @param {unknown} value 候选用时（秒）
 * @returns {number | undefined} 有效则返回秒数（可为小数），否则 `undefined`
 */
export function toSeconds(value) {
  let seconds;
  if (typeof value === "number") {
    seconds = value;
  } else if (typeof value === "string" && /^\d+(?:\.\d+)?$/.test(value.trim())) {
    seconds = Number(value);
  } else {
    return undefined;
  }
  if (!Number.isFinite(seconds) || seconds < 0) return undefined;
  return seconds;
}

/**
 * 秒 → 「不到 1 秒 / 3 秒 / 3.4 秒 / 1 分 05 秒 / 2 小时 10 分」。
 *
 * 没有可用数值（见 `toSeconds`）就是**没有用时**，返回空串 —— 不是 0 秒。会话里
 * 「这一轮没有可测的起点」与「同一秒内就到了」必须能分开：前者什么都不显示，后者
 * 说「不到 1 秒」。
 *
 * @param {unknown} seconds 用时（秒），可以是小数或字符串数字
 * @param {(key: string, vars?: object) => string} t 翻译函数
 * @returns {string} 一句话；没有可用数值时是空串
 */
export function formatDuration(seconds, t) {
  const value = toSeconds(seconds);
  if (value === undefined) return "";
  if (value < 1) return t("dur.under");
  if (value < 10) return t("dur.s", { n: Math.round(value * 10) / 10 });
  const whole = Math.round(value);
  if (whole < 60) return t("dur.s", { n: whole });
  const minutes = Math.floor(whole / 60);
  if (minutes < 60) return t("dur.ms", { m: minutes, s: pad(whole % 60) });
  return t("dur.hm", { h: Math.floor(minutes / 60), m: pad(minutes % 60) });
}
