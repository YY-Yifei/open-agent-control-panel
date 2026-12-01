"""样式里那条「会话不该被压」的规矩，值得有一条测试盯着。

它守护的是一次真实的故障（2026-12-01，用户截图）：内置助手回答过程中，抽屉里
19 条能力调用被压成 10px 高——只剩上下 1px 边框与 4px 内边距，文字行高被压成 0，
整片转录看上去就是一堆虚线，谁也读不出跑了什么。

机制是这样咬合的：
  * `.agent-log` 是「定高（flex: 1）+ 纵向 flex」的容器；
  * `.agent-chip` 自己带 `overflow: hidden`（为了省略号）；
  * 于是它是 flex 子项、且 overflow ≠ visible，`min-height: auto` 被解析成 0 ——
    盒子装不下时，浏览器先把它压扁，再滚动。

所以真正的规矩不是「chip 别设 overflow」，而是**这两件事同时存在时，父级必须
把 flex-shrink 关掉**。这条测试盯的就是这个耦合：谁把 `.agent-log > *` 的
`flex: none` 拿掉，而 chip 还留着 overflow: hidden，它就会红。

浏览器里的复现/验收（本仓库不带浏览器依赖，手工跑）：
  ``.openthree/scratch/probe_chips.html`` 用真实 styles.css 摆出 19 条 chip，
  修前每条量到 10.00px，修后 26.50px。
"""

from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "src" / "oacp" / "web"


def _rule(css: str, selector: str) -> str:
    """取出某个选择器的声明块（只认第一个，够用；取不到返回空串）。"""
    at = css.find(selector + "{")
    if at < 0:
        at = css.find(selector.strip() + " {")
    if at < 0:
        return ""
    start = css.find("{", at)
    end = css.find("}", start)
    return css[start + 1 : end] if start >= 0 and end > start else ""


def test_the_transcript_scrolls_instead_of_crushing_its_rows():
    css = (WEB / "styles.css").read_text(encoding="utf-8")

    chip = _rule(css, ".agent-chip")
    assert "overflow: hidden" in chip, "前提变了：chip 不再裁切，这条守则要重写"

    rows = _rule(css, ".agent-log > *")
    assert "flex: none" in rows or "flex-shrink: 0" in rows, (
        "会话的每一条都必须按自己的高度站好：`.agent-chip` 带 overflow: hidden，"
        "在纵向 flex 里它的自动最小尺寸会被解析成 0，装不下时整条被压成一条虚线"
    )


def test_the_transcript_is_still_the_scroll_container():
    """守住另一半：压不扁之后，溢出的出口必须是滚动。"""
    css = (WEB / "styles.css").read_text(encoding="utf-8")
    log = _rule(css, ".agent-log")
    assert "overflow-y: auto" in log
    assert "flex: 1" in log
