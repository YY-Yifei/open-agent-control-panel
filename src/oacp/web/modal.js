/**
 * 「这一下点在了对话框外面吗」—— 只有这一份判据。
 *
 * 2026-12-09 用户报的真故障：设置面板里点**任何**一个控件（复选框、下拉、
 * 音量滑块、试听按钮），整个面板当场消失。
 *
 * 根因在判据本身。关闭逻辑原先写的是 `event.target.closest("[data-close]")`，
 * 而 `data-close` 挂在遮罩上、对话框又是遮罩的**子节点** —— 于是面板里的每一次
 * 点击都会顺着祖先链找到遮罩，被当成「点到了关闭处」。同一个错判从 2026-11
 * 起就存在于**所有**弹窗（改名、注册智能体、口令框、助手确认框），只是那些
 * 弹窗点一下就提交/关闭、没人需要连点，所以一直没露出来；设置面板是第一个
 * 需要连续操作好几个控件的弹窗，一用就撞上了。
 *
 * 所以判据不能是「祖先里有 data-close」，只能是**落点就是遮罩本身**。
 *
 * 第二条：按下的地方也得是遮罩。在面板里按住、拖到遮罩上松手（拖音量滑块
 * 最容易这样）时，click 的落点是按下点与松开点的公共祖先 —— 正是遮罩，
 * 可人从来没有想「点外面」。`pressed` 就是给这条用的：它是 pointerdown 的
 * 落点，没记到（键盘触发、程序合成的事件）时按「不是点外面」处理 —— 宁可
 * 少关一次，也不在一段操作中间把面板抽走。
 *
 * 这个模块不碰 DOM：判据能被 node 直接测，页面只负责把两个节点喂进来。
 */

/**
 * 遮罩的选择器 —— 与 `openModal()` 写下的标记**同源**。
 *
 * 属性名散落在两处是个静默的坑：markup 改了、这里没改，`closest()` 就返回
 * null，于是「点外面关窗」永远不生效，而控制台一句错也不报。页面从这取，
 * `tests/test_web_modal.py` 再钉住 markup 用的也是同一个名字。
 *
 * **只覆盖 `#modal-root` 的弹窗遮罩。** 灯箱（附件预览）在另一个根节点上，用下面
 * 那个自己的常量 —— 别把这两个选择器互换：换错了 `closest()` 恒返回 null，
 * 那种弹层就永远点不关，而且不报错。
 */
export const BACKDROP_SELECTOR = "[data-backdrop]";

/**
 * 灯箱（附件预览）遮罩的选择器 —— 与弹窗遮罩同样的理由，只是另一个根节点。
 *
 * `openPreview()` 的标记是 `class="lightbox-backdrop"`（在 app.js 里，模板没法
 * 插值成常量），所以两边仍靠 `tests/test_web_modal.py` 钉在一起；但至少判据这一
 * 侧不再各抄一份名字。
 */
export const LIGHTBOX_BACKDROP_SELECTOR = ".lightbox-backdrop";

/**
 * 这一次点击属于哪一次按下 —— 绑不上就返回 null（按「没记录」处理）。
 *
 * click 自己不携带 pointerId，只能靠「最后一次 pointerup」把它绑到某次按下。
 * 三条都满足才采信：
 *   * `detail !== 0`：键盘 Enter/Space（以及程序合成的事件）没有按下动作；
 *   * 记过一个按下点；
 *   * 那次按下的 pointerId 正是最后抬起的那一根 —— 多指时别借别人的落点
 *     （手指 B 按在遮罩上会和手指 A 的按下点抢同一个槽）。
 *
 * 失败方向一律是**不关**：宁可少关一次，也不在一段操作中间把面板抽走。
 * 这条规则和 `isOutsideClick` 一样是最容易改错的地方，所以它也是纯函数、
 * 也有单测 —— 别把它内联回那个四十行的点击处理器里。
 *
 * @param {number} detail    click 事件的 detail（0 = 没有按下动作）
 * @param {{id: number, target: EventTarget} | null} press 记录下来的按下点
 * @param {number | null} releasedId 最后一次 pointerup 的 pointerId
 * @returns {EventTarget | null} 采信的落点，或 null（= 不采信）
 */
export function pressedTarget(detail, press, releasedId) {
  if (!detail) return null;
  if (!press) return null;
  if (press.id !== releasedId) return null;
  return press.target ?? null;
}

/**
 * 这一下点击是否点在对话框外面。
 *
 * 按下与抬起**两头**都要校验：按 DOM 规范，click 派发在 press 与 release 的
 * 最近公共祖先上，所以「按在遮罩上、松在面板里」（或在遮罩留白处开始选文字、
 * 拖过对话框）也会让 `target === backdrop && pressed === backdrop` —— 只校验
 * 按下点的话，弹层仍会在手势中途被抽走。宁可少关一次。
 *
 * @param {EventTarget | null} target   click 的落点
 * @param {Element | null} backdrop     当前弹层的遮罩（弹窗：`[data-backdrop]`；灯箱：`.lightbox-backdrop`）
 * @param {EventTarget | null} pressed  pointerdown 的落点；没记录时为 null
 * @param {EventTarget | null} released pointerup 的落点；没记录时为 null
 * @returns {boolean} 只有「按下与抬起都落在遮罩上」才是 true
 */
export function isOutsideClick(target, backdrop, pressed, released) {
  // 没有遮罩就没有「外面」可言：`openPreview` 的灯箱刻意用另一个根节点，
  // 这里若把 null 当成「点到外面」会把两种弹层互相关掉。
  if (!target || !backdrop) return false;
  // 只有落点就是遮罩本身才算。对话框是遮罩的子节点，`target !== backdrop`
  // 这一条把「点面板里的任何东西」一次性排除掉。
  if (target !== backdrop) return false;
  // 按下点与抬起点都得在遮罩上：
  //   * 拖滑块松手落在遮罩上 —— click 落点是公共祖先，按下点不在遮罩上；
  //   * 从遮罩留白处按下、拖到面板里松手 —— 按下点在遮罩上，抬起点不在。
  // 两头都在，才是「在遮罩上点了一下」。
  return pressed === backdrop && released === backdrop;
}
