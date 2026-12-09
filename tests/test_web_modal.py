"""弹窗关闭判据的源码守卫。

它守护的是一次真实的用户报告（2026-12-09）：设置面板里点**任何**一个控件，面板
当场消失。

根因不在设置面板，而在弹窗共用的那条判据：遮罩上挂着 `data-close="1"`，对话框
又是遮罩的**子节点**，于是「祖先链上有 data-close 就算关闭处」这套写法，把面板里
的每一次点击都认成了点在外面。同一个错判从 2026-11 起就存在于所有弹窗（改名、
注册智能体、口令框、助手确认框），只是那些弹窗点一下就提交/关闭、没人需要连点，
一直没露出来。

所以这里只钉两件结构上的事（行为判据在 `tests/js/modal.test.mjs` 里钉）：

1. 遮罩带 `data-backdrop`、**不带** `data-close` —— 谁把 `data-close` 挂回遮罩，
   就又会「点哪儿都关」；
2. `data-close` 只出现在 `<button>` 标签上 —— 它能安全地用 `closest` 找，正因为
   最近的 `<button>` 就是那个按钮本身，而不是某个包住整片面板的容器。

浏览器里的复现/取证（本仓库不带浏览器依赖，手工跑）：
  ``.openthree/scratch/probe_modal_click.py`` 起真服务 + headless Chrome，点开
  设置面板再点一个复选框。修前弹窗数 1 → 0，修后 1 → 1。
"""

from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "src" / "oacp" / "web"

#: 一个开始标签（可跨行）。只认挂在**标签上**的 data-close：注释里的
#: `[data-close]` 与 `closest("[data-close]")` 是选择器，不是挂点。
TAG = re.compile(r"<[a-zA-Z][^<>]*>", re.S)


def _sources() -> list[Path]:
    """页面里所有会产出弹窗的模块（含内置助手的面板）。"""
    return [WEB / "app.js", WEB / "agent" / "panel.js"]


def _code(text: str) -> str:
    """只留代码行。

    注释里常常**引用**旧写法（「这里当年写的是 …」），那是说明，不是违规。
    按整份文件做子串检查会把这种说明判成回归 —— 守卫先被自己绊倒。
    """
    return "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith(("//", "*", "/*"))
    )


def test_the_backdrop_is_not_a_close_target() -> None:
    """遮罩不是「关闭按钮」：它必须靠 data-backdrop 认，不能靠 data-close。"""
    app = (WEB / "app.js").read_text(encoding="utf-8")
    match = re.search(r'<div class="modal-backdrop"[^>]*>', app)
    assert match, "遮罩的标记没找到：这条守则要重写（是不是改了 openModal？）"
    tag = match.group(0)
    assert 'data-backdrop="1"' in tag, (
        "遮罩要靠 data-backdrop 被认出来：点遮罩关窗的判据在 modal.js，"
        "它拿到的第二个参数是这个标记"
    )
    assert "data-close" not in tag, (
        "遮罩上不能有 data-close：对话框是遮罩的子节点，"
        'closest("[data-close]") 会把面板里每一次点击都算成「点到了关闭处」'
        "（2026-12-09 用户报告：设置面板里点一下复选框，整个面板消失）"
    )


def test_only_buttons_carry_data_close() -> None:
    """`data-close` 只出现在 `<button>` 标签上。

    `closest` 能安全地找关闭按钮，前提是最近的 `<button>` 就是它自己；一旦
    这个标记落到容器上，容器里的所有东西都会变成关闭区 —— 遮罩就是这么出事的。
    """
    offenders: list[str] = []
    for source in _sources():
        text = source.read_text(encoding="utf-8")
        for match in TAG.finditer(text):
            tag = match.group(0)
            if "data-close" not in tag:
                continue
            if not tag.startswith("<button"):
                line = text.count("\n", 0, match.start()) + 1
                offenders.append(f"{source.name}:{line}: {tag.splitlines()[0].strip()}")
    assert not offenders, (
        "data-close 只许挂在 <button> 上，这些地方挂在别处了：\n" + "\n".join(offenders)
    )


def test_the_selector_comes_from_the_same_place_as_the_markup() -> None:
    """属性名只写一处：selector 从 modal.js 导出，markup 用它认。

    名字在两处分叉是**静默**故障：`closest("[data-backdrop]")` 返回 null，
    于是「点外面关窗」永远不生效，控制台一句错也不报。
    """
    modal = (WEB / "modal.js").read_text(encoding="utf-8")
    assert 'export const BACKDROP_SELECTOR = "[data-backdrop]"' in modal, (
        "遮罩选择器要从 modal.js 导出，页面与测试都用它"
    )
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert "BACKDROP_SELECTOR" in app, "app.js 应当 import 并复用这个选择器"
    assert 'closest("[data-backdrop]")' not in _code(app), (
        "属性名不要在选择器里再抄一份：markup 改了它不会跟着改"
    )


def test_the_lightbox_shares_the_judgement_too() -> None:
    """附件预览（灯箱）用同一条判据，不留第二份。

    它当年写的是 `event.target === closest(".lightbox-backdrop")` —— 只解决了
    「后代不算」，没解决「在预览里按下、松手落在遮罩上」。两份判据就是两种行为。
    """
    modal = (WEB / "modal.js").read_text(encoding="utf-8")
    assert 'export const LIGHTBOX_BACKDROP_SELECTOR = ".lightbox-backdrop"' in modal, (
        "灯箱遮罩的选择器要从 modal.js 导出，页面与测试都用它"
    )
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert 'class="lightbox-backdrop"' in app, "灯箱的标记没找到：这条守则要重写"
    assert "LIGHTBOX_BACKDROP_SELECTOR" in app, "app.js 应当复用这个选择器"
    assert 'closest(".lightbox-backdrop")' not in _code(app), (
        "选择器不要在页面里再抄一份：markup 改了它不会跟着改"
    )
    # 抬起点可以是 `released`（resetPress 前的快照）或 `releasedOn`：真正要守的
    # 是「按下与抬起两个落点都交给了共享判据」，不是某个变量名。
    assert (
        "event.target.closest(LIGHTBOX_BACKDROP_SELECTOR), pressed, released" in _code(app)
    ), "灯箱的点击关闭必须走 modal.js 的判据（带按下与抬起的落点）"
    assert 'event.target === event.target.closest(".lightbox-backdrop")' not in _code(app), (
        "旧写法还在：它没有按下守卫，拖动松手会把预览抽走"
    )


def test_the_page_uses_the_shared_judgement() -> None:
    """关闭判据只有一份：走 modal.js，而不是各写一个 closest。"""
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert 'from "./modal.js"' in app, "app.js 应当从 modal.js 取判据"
    assert "isOutsideClick(" in app, "点遮罩关窗必须走 isOutsideClick"
    # 显式关闭按钮仍然有效：那条 closest 分支不能被顺手删掉。
    assert 'closest("[data-close]")' in app, "关闭/取消按钮的接线被删了"
    # 判据必须拿得到「按下」与「抬起」两头，否则两种拖拽都会误关：
    # 拖滑块松手落在遮罩上（按下点在外）、从遮罩按下拖进面板（抬起点在外）。
    assert "pointerdown" in app, "没有记录 pointerdown 的落点，拖动松手会关掉面板"
    assert "releasedOn" in _code(app), (
        "没有记录 pointerup 的落点：从遮罩按下、拖进面板松手会把面板关掉"
    )
