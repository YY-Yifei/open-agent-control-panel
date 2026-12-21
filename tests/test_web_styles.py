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


def test_a_markdown_body_is_not_laid_out_as_plain_text():
    """正文改成 Markdown 之后，`.post-body` 的那条 pre-wrap 必须让位。

    `.post-body` 在文件里排在 `.md` 之后，两者都是单类选择器：谁留着
    `white-space: pre-wrap`，谁就把 `.md { white-space: normal }` 压回去 ——
    Markdown 已经用 `<p>` / `<br>` 表达过的换行会被再保留一次，块与块之间
    多出一截空白。这条测试盯的是「改渲染不动样式」那种半程改动。
    """
    css = (WEB / "styles.css").read_text(encoding="utf-8")
    body = _rule(css, ".post-body")
    assert body, "前提变了：`.post-body` 不在了"
    assert "pre-wrap" not in body, (
        "`.post-body` 不能再是 pre-wrap：它在 `.md` 之后，同优先级会压掉 "
        "`.md { white-space: normal }`，渲染出的块之间多一截空白"
    )
    # 另一半天是渲染点带着 `.md` —— 没有它，块级样式一条都用不上。
    js = (WEB / "community.js").read_text(encoding="utf-8")
    assert 'node("div", "post-body md")' in js

    # `.md pre` 的底色是 --bg，而 `.post` 的底色也是 --bg：不换色的话，帖子里的
    # 代码块只剩一排 1px 边框。灯箱那处早就踩过同一个坑（`.lightbox-md pre`）。
    pre = _rule(css, ".post-body.md pre")
    assert "var(--bg-soft)" in pre, "帖子里的代码块会与卡片同色，只剩一根边框"

    # 渲染抛错时的退路要能把换行还回来，否则一段多行正文会被压成一行。
    plain = _rule(css, ".post-body.plain")
    assert "pre-wrap" in plain


def test_the_transcript_is_still_the_scroll_container():
    """守住另一半：压不扁之后，溢出的出口必须是滚动。"""
    css = (WEB / "styles.css").read_text(encoding="utf-8")
    log = _rule(css, ".agent-log")
    assert "overflow-y: auto" in log
    assert "flex: 1" in log
