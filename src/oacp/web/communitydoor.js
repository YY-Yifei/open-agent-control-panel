/* The sidebar's community link is a door. A door that opens onto a 404 is worse
 * than no door at all: a person meets an editor, writes a post, presses send, and
 * only then learns the room does not exist — the text they wrote is gone.
 *
 * So the page asks the one question the profile itself says defines whether a
 * community is here (C2): does `GET /v1/community/v0/policy` answer 200?
 *
 * Two answers must not be confused, because their consequences differ:
 *   · 404 — this deployment has no community; the door is shut and that is the
 *     right conclusion, quietly;
 *   · anything else that is not a live 200 — a 5xx in front of the profile, a
 *     401 from an auth front, a 204, a network failure, a socket that hangs —
 *     is a *fault*. The door is still shut (fail closed), but it leaves a trace:
 *     otherwise a broken probe makes the door vanish on every deployment that
 *     does have a community, and nothing anywhere says why.
 *
 * Kept out of `app.js` because this is the whole decision, plus the one DOM write
 * it results in — small, pure, and testable without a page or a browser.
 */

import {
  COMMUNITY_MOUNT,
  COMMUNITY_POLICY_PATH,
  PROBE_TIMEOUT_MS,
} from "./communitypath.js";

/** The profile's own governance declaration — the address C2 hangs existence on. */
export const COMMUNITY_POLICY = `${COMMUNITY_MOUNT}${COMMUNITY_POLICY_PATH}`;

/** The one message every fault is reported with, so a field report is greppable.
 *
 * Exported: `app.js` attaches its own handler around the probe, and a second
 * hand-written copy of this string would make a field report greppable by only
 * one of the two — the drift mode this module exists to prevent. */
export const DOOR_TRACE = "community door probe failed";

/**
 * Does this deployment offer the community profile?
 *
 * Only a live `200` opens the door. A `404` is the deployment saying "no
 * community here"; every other outcome is a fault that shuts the door and warns.
 *
 * @param {typeof fetch} fetchImpl the page's fetch (injected: tests pass a stub)
 * @param {{timeoutMs?: number}} [options] deadline override, in milliseconds
 * @returns {Promise<boolean>} true only when the profile answered 200
 */
export async function communityDoorOpens(fetchImpl, options) {
  // 默认参数只兜 `undefined`：`communityDoorOpens(fetch, null)` 会在解构时抛，
  // 而那一刻还没进 try —— 契约是「永不抛、永远返回布尔」。
  const timeoutMs = Number.isFinite(options?.timeoutMs) ? options.timeoutMs : PROBE_TIMEOUT_MS;
  const controller = new AbortController();
  const deadline = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetchImpl(COMMUNITY_POLICY, {
      headers: { accept: "application/json" },
      // 门问的是「**现在**这个部署提供什么」，所以答案不能来自任何缓存：
      // 一个在开启前被缓存的 404 会让门永远关着（而且还是安静的那一支），
      // 一个在关闭前被缓存的 200 会让死链永远挂在侧栏。
      cache: "no-store",
      signal: controller.signal,
    });
    if (response && response.status === 200) return true;
    // 404 是结论（这个部署没有社区），安静；其余非 200 是故障，必须留痕。
    if (!response || response.status !== 404) {
      const seen = response ? `HTTP ${response.status}` : "no response";
      console.warn(DOOR_TRACE, seen);
    }
    return false;
  } catch (error) {
    // 失败关闭，但要说出来：裸 catch 会把「网络抖了一下」「fetchImpl 不是函数」
    // 全压成同一个 false，而 false 只意味着「隐藏链接」—— 静默。
    console.warn(DOOR_TRACE, error);
    return false;
  } finally {
    clearTimeout(deadline);
  }
}

/**
 * The one DOM write this decision results in: show the door only if it opened.
 *
 * It lives here rather than in `app.js` so the rule can be pinned by a test with a
 * fake document. The failure it prevents is invisible in a browser: a typo in the
 * element id (`#community`) means the link *never appears*, which looks exactly
 * like "this deployment has no community" — the same silent disappearance the
 * rest of this module exists to make loud.
 *
 * @param {Document} doc the page (injected: tests pass a stub)
 * @param {boolean} open what the probe said
 * @returns {boolean} whether the element was found at all
 */
export function revealDoor(doc, open) {
  const door = doc && typeof doc.getElementById === "function" ? doc.getElementById("community") : null;
  if (!door) {
    // id 写错（`#community` → `#commmunity`）也是故障：症状是「链接永不出现」，
    // 与「这个部署没有社区」长得一模一样 —— 正是本模块要让它变响的那种沉默。
    console.warn(DOOR_TRACE, "no #community element");
    return false;
  }
  door.hidden = !open;
  return true;
}
