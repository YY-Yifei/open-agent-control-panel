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

import re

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


# ---------------------------------------------------------------- 主题（2026-12-22）

def _tokens(block: str) -> dict[str, str]:
    """一个声明块里的自定义属性，逐条取出（顺序无关，值原样）。"""
    return {
        name: value.strip()
        for name, value in re.findall(r"(--[a-z-]+)\s*:\s*([^;]+);", block)
    }


def test_the_two_dark_palettes_must_stay_identical():
    """深色 token 写了两份（纯 CSS 的极限，见 styles.css 的注释），所以必须逐条相等。

    漂移的方向很坏：改一处、忘一处，症状是「深色系统上某个颜色悄悄不对」——
    没有报错、没有测试变红，只有人觉得哪里怪。这条测试就是那个「变红」。
    """
    css = (WEB / "styles.css").read_text(encoding="utf-8")
    explicit = _rule(css, ':root[data-theme="dark"]')
    system = _rule(css, ':root:not([data-theme="light"])')
    assert explicit and system, "前提变了：两条深色规则不再同时存在"

    assert _tokens(explicit) == _tokens(system), (
        "两份深色 token 漂了：`[data-theme=dark]` 与 `prefers-color-scheme` 块必须逐条相等"
    )
    assert "color-scheme: dark" in explicit
    assert "color-scheme: dark" in system


def test_the_root_declares_which_scheme_native_controls_use():
    """没有 `color-scheme`，深色页面里的滚动条、光标、选区仍是浅色的。

    输入框背景被 `--bg` 盖住了，这三样盖不住 —— 于是深色页面上出现一条亮白
    滚动条，而没有任何 CSS 变量能修它。
    """
    css = (WEB / "styles.css").read_text(encoding="utf-8")
    root = _rule(css, ":root")
    assert "color-scheme: light" in root, "`:root` 必须声明 color-scheme: light"


def test_the_community_page_follows_the_panel_theme_choice():
    """社区页没有自己的主题开关，所以它必须读面板那**一个**偏好。

    key 与「auto = 删掉属性」这条规则都只在 `theme.js` 里写一份：抄第二遍的
    失效方向是「规则一改，社区页静默地留在旧行为上」—— 症状是「面板里选了
    浅色、点进社区还是深色」，没有报错、没有测试变红。
    """
    app = (WEB / "app.js").read_text(encoding="utf-8")
    community = (WEB / "community.js").read_text(encoding="utf-8")
    theme = (WEB / "theme.js").read_text(encoding="utf-8")

    assert re.search(r'THEME_KEY\s*=\s*"oacp\.theme"', theme), "theme.js 必须声明唯一的 key"
    for name, text in (("app.js", app), ("community.js", community)):
        assert 'from "./theme.js"' in text, f"{name} 必须从共享的 theme.js 取主题规则"
        assert 'THEME_KEY = "oacp.theme"' not in text, f"{name} 不许再抄一份 key"
    # 写入规则（归一化 + auto 删属性）在 app.js 的 applyTheme 里；读取 + 应用
    # 在社区页的 boot() 里 —— 两者都来自 theme.js。
    assert "applyThemeValue" in app
    assert "applyStoredTheme" in community
    # 光有函数不算：boot() 里真的调了它，第一屏才会是选过的那一套。
    assert "applyStoredTheme();" in community, "boot() 必须真的应用存下来的主题"


def test_the_confirm_gate_can_show_a_whole_post_body():
    """社区发帖的确认门要把**整段**正文原样给用户看。

    两件事缺一不可：`.sub` 保留换行（否则多行正文被压成一行，人确认的不是
    他要发的东西），弹窗自己限高并滚动（否则正文比视口高时，footer 连着
    「确认」被顶到视野外，人就被锁在一个点不到确认的弹窗里）。
    """
    css = (WEB / "styles.css").read_text(encoding="utf-8")
    sub = _rule(css, ".modal .sub")
    assert "pre-wrap" in sub, "`.modal .sub` 必须保留换行"
    modal = _rule(css, ".modal")
    assert "max-height" in modal and "overflow-y: auto" in modal, (
        "弹窗必须自己限高并滚动，否则长正文会把确认按钮顶出视野"
    )
