/* 「这一下点在外面了吗」的判据 —— 纯函数，不需要 DOM。
 *
 * 这些用例来自一次真实的用户报告（2026-12-09）：设置面板里点**任何**一个控件
 * （复选框、下拉、音量滑块、试听），整个面板当场消失。
 *
 * 重点是最后一条：旧写法（祖先链上有 data-close 就算关闭处）在这棵树上返回
 * 「是」，于是面板里的每一次点击都被当成点在外面。判据换成「落点就是遮罩本身」
 * 之后才有下面这些 true/false。
 */

import test from "node:test";
import assert from "node:assert/strict";

import { isOutsideClick, pressedTarget } from "../../src/oacp/web/modal.js";

/* 一棵最小的假 DOM。生产判据只比**对象身份**，所以节点上除了 parent 不需要别的。
 *
 * `closest` 只为最后那条「复刻旧规则」的测试存在（旧判据靠它沿祖先链找
 * `[data-close]`）—— 生产判据一次都没调用过它。没建模的选择器直接抛错，
 * 而不是静默返回 null —— 静默 null 会让断言以错误的理由通过。 */
const MARKERS = new Map([["[data-close]", "close"]]);

function node({ parent = null, close = false } = {}) {
  const self = {
    parent,
    dataset: { ...(close ? { close: "1" } : {}) },
    closest(selector) {
      const marker = MARKERS.get(selector);
      if (!marker) throw new Error(`fake closest does not model selector ${selector}`);
      for (let cursor = self; cursor; cursor = cursor.parent) {
        if (cursor.dataset[marker]) return cursor;
      }
      return null;
    },
  };
  return self;
}

/* 设置面板那棵树：遮罩 > 对话框 > 控件。注意遮罩是**对话框的父节点** ——
 * 这正是旧判据出错的原因。 */
function settingsTree() {
  // 遮罩带 `data-close="1"` —— 用户报告里的 markup 就是这样的（旧规则时代遮罩
  // 自己就是「关闭处」）。新判据从不看它，但 fixture 要忠实建模 bug 现场。
  const backdrop = node({ close: true });
  const dialog = node({ parent: backdrop });
  const checkbox = node({ parent: dialog });
  return { backdrop, dialog, checkbox };
}

test("a click on the backdrop itself is a click outside", () => {
  const { backdrop } = settingsTree();
  assert.equal(isOutsideClick(backdrop, backdrop, backdrop, backdrop), true);
});

test("a click inside the settings panel is NOT a click outside", () => {
  const { backdrop, dialog, checkbox } = settingsTree();
  // 用户报的那一下：按在复选框上、松在复选框上。
  assert.equal(isOutsideClick(checkbox, backdrop, checkbox, checkbox), false);
  // 面板自己的边距也算里面：对话框本身不是遮罩。两个节点取自**同一棵树**，
  // 否则「dialog 是 backdrop 的子节点」这个前提根本不存在，断言通过的理由是错的。
  assert.equal(dialog.parent, backdrop, "前提：对话框是遮罩的子节点");
  assert.equal(isOutsideClick(dialog, backdrop, dialog, dialog), false);
});

test("dragging out of the panel and releasing on the backdrop does not close it", () => {
  const { backdrop, checkbox } = settingsTree();
  // 拖音量滑块拖出面板：按下在滑块上，click 的落点是按下点与松开点的公共
  // 祖先 —— 正是遮罩。人没有想「点外面」，面板不该被抽走。
  assert.equal(isOutsideClick(backdrop, backdrop, checkbox, backdrop), false);
});

test("pressing on the backdrop and releasing over the panel does not close it", () => {
  const { backdrop, dialog, checkbox } = settingsTree();
  // click 的落点是按下点与松开点的**公共祖先**（遮罩）。只校验按下点的话，
  // 「在遮罩留白处开始选文字、拖过对话框」会把面板抽走。
  assert.equal(isOutsideClick(backdrop, backdrop, backdrop, dialog), false);
  assert.equal(isOutsideClick(backdrop, backdrop, backdrop, checkbox), false);
  // 两头都落在遮罩上，才是真的点外面。
  assert.equal(isOutsideClick(backdrop, backdrop, backdrop, backdrop), true);
});

test("a click with no recorded press does not close the dialog", () => {
  const { backdrop } = settingsTree();
  // 键盘触发的 click（detail === 0）与程序合成的事件都没有 pointerdown：
  // 宁可少关一次，也不在一段操作中间把面板抽走。
  assert.equal(isOutsideClick(backdrop, backdrop, null, null), false);
});

test("a click is trusted only when its press is the one that was released", () => {
  const target = { name: "backdrop" };
  // 鼠标与触摸的正常顺序：按下 → 抬起 → 点击，id 对得上。
  assert.equal(pressedTarget(1, { id: 7, target }, 7), target);
  // 键盘 Enter / Space（detail === 0）没有按下动作，不该继承别人的落点。
  assert.equal(pressedTarget(0, { id: 7, target }, 7), null);
  // 没记到按下点（程序合成的 click、按下时弹窗被换掉）。
  assert.equal(pressedTarget(1, null, 7), null);
  // 多指：按下的是另一根手指 —— 别借它的落点，否则手指 A 拖出面板松手时
  // 会拿手指 B 按在遮罩上的位置把面板关掉。
  assert.equal(pressedTarget(1, { id: 3, target }, 7), null);
  // 记了一个没有落点的按下点：不返回 undefined，按「没记录」处理。
  assert.equal(pressedTarget(1, { id: 7 }, 7), null);
});

test("without a backdrop there is no outside", () => {
  const { checkbox } = settingsTree();
  // 灯箱（附件预览）刻意用另一个根节点：把 null 当「外面」会让两种弹层
  // 互相关掉。
  assert.equal(isOutsideClick(checkbox, null, checkbox, checkbox), false);
  assert.equal(isOutsideClick(null, null, null, null), false);
});

test("the old rule (an ancestor with data-close) is what misfired", () => {
  // 旧规则：祖先链上有 [data-close] 就算关闭处。这里**真的**复刻它（不调生产
  // 代码），断言它在用户报的那一下确实返回「是」—— 否则这条用例只是在重复
  // 上一条，永远不会因为注释所说的原因失败。
  const legacyRule = (target) => target.closest("[data-close]") !== null;
  // 同一棵 bug 现场（遮罩带 data-close → 对话框 → 复选框），由 settingsTree() 提供：
  // 再抄一份同形状的树，两份 fixture 迟早会分叉。
  const { backdrop: legacy, checkbox: legacyCheckbox } = settingsTree();
  assert.equal(
    legacyRule(legacyCheckbox),
    true,
    "旧判据在遮罩带 data-close 时确实误判（用户报的那一下）",
  );
  assert.equal(
    isOutsideClick(legacyCheckbox, legacy, legacyCheckbox, legacyCheckbox),
    false,
    "新判据在同一棵树上不误判",
  );
  // 防回潮由 tests/test_web_modal.py 守着：data-close 只许挂在 <button> 上。
});
