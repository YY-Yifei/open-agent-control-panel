"""Agent replies are Markdown; everything else stays text.

The renderer lives in ``src/oacp/web/md.js`` — a browser file with no build step.
So the tests import it the way the browser does: through Node. If Node is not
installed the module skips, rather than quietly pretending rendering is covered.

The security assertions here are the point of the file: a reply is untrusted
input, and whatever comes out of ``renderMarkdown`` goes straight into
``innerHTML``.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "src" / "oacp" / "web"
MD = WEB / "md.js"

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

SCRIPT = f"""
const {{ renderMarkdown }} = await import({json.dumps(MD.as_uri())});
const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const cases = JSON.parse(Buffer.concat(chunks).toString("utf8"));
process.stdout.write(JSON.stringify(cases.map((source) => renderMarkdown(source))));
"""


def render(*cases: str) -> list[str]:
    """Render each case in one Node process and return the HTML strings."""
    proc = subprocess.run(
        [NODE, "--input-type=module", "-e", SCRIPT],
        input=json.dumps(list(cases)),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def one(source: str) -> str:
    return render(source)[0]


SCRIPT_OPTIONS = f"""
const {{ renderMarkdown }} = await import({json.dumps(MD.as_uri())});
const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const cases = JSON.parse(Buffer.concat(chunks).toString("utf8"));
process.stdout.write(
  JSON.stringify(cases.map(([source, options]) => renderMarkdown(source, options))),
);
"""


def render_with(cases: list[tuple[str, dict]]) -> list[str]:
    """按 (正文, 选项) 渲染，用来钉住 `images` 的那一档。"""
    proc = subprocess.run(
        [NODE, "--input-type=module", "-e", SCRIPT_OPTIONS],
        input=json.dumps(cases),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


# --------------------------------------------------------------- 基本语法


def test_plain_text_becomes_one_paragraph() -> None:
    assert one("hello world") == "<p>hello world</p>"
    assert one("") == ""
    assert one("   \n  ") == ""


def test_single_newlines_are_kept() -> None:
    # 模型很爱用单换行分行；段内换行必须留下，否则两句话会被粘成一行。
    assert one("line one\nline two") == "<p>line one<br>line two</p>"


def test_headings_lists_and_rules() -> None:
    assert one("# Title") == "<h1>Title</h1>"
    assert one("### Three") == "<h3>Three</h3>"
    assert one("- one\n- two") == "<ul><li>one</li><li>two</li></ul>"
    assert one("1. one\n2. two") == "<ol><li>one</li><li>two</li></ol>"
    # 从 3 开始的有序列表要保住起点，否则编号会悄悄从头数。
    assert one("3. three\n4. four") == '<ol start="3"><li>three</li><li>four</li></ol>'
    assert one("a\n\n---\n\nb") == "<p>a</p><hr><p>b</p>"


def test_quote_nests_block_content() -> None:
    assert one("> quoted\n> more") == "<blockquote><p>quoted<br>more</p></blockquote>"
    assert one("> ## h") == "<blockquote><h2>h</h2></blockquote>"


def test_inline_formatting() -> None:
    assert one("a **b** c") == "<p>a <strong>b</strong> c</p>"
    assert one("a __b__ c") == "<p>a <strong>b</strong> c</p>"
    assert one("a *b* c") == "<p>a <em>b</em> c</p>"
    assert one("~~gone~~") == "<p><del>gone</del></p>"
    assert one("use `a*b*` here") == "<p>use <code>a*b*</code> here</p>"


def test_underscores_inside_words_are_not_emphasis() -> None:
    # snake_case_name 这类标识符在 agent 输出里遍地都是，绝不能被当斜体。
    assert one("snake_case_name stays") == "<p>snake_case_name stays</p>"


def test_tables_are_rendered_with_alignment() -> None:
    html = one("| a | b |\n|---|--:|\n| 1 | 2 |")
    assert html == (
        '<table><thead><tr><th>a</th><th class="ta-right">b</th></tr></thead>'
        '<tbody><tr><td>1</td><td class="ta-right">2</td></tr></tbody></table>'
    )


def test_code_blocks_keep_their_content_verbatim() -> None:
    assert one("```py\nprint(1)\n```") == '<pre><code class="lang-py">print(1)</code></pre>'
    # 截断的输出（围栏没闭合）也要成块，而不是把剩下的 ``` 吐在气泡里。
    assert one("```py\nprint(1)") == '<pre><code class="lang-py">print(1)</code></pre>'
    # 块里的 * 与 # 是字面量。
    assert one("```\n*a* #b\n```") == "<pre><code>*a* #b</code></pre>"
    # 多行代码块（2026-11-13 实拍发现）：收尾正则里的 `$` 在 m 下只匹配行尾，
    # 曾让第二行掉出代码块、变成一段普通段落。单行用例永远测不出它。
    assert one("```py\na = 1\nb = 2\n```") == '<pre><code class="lang-py">a = 1\nb = 2</code></pre>'
    # 未闭合的围栏（被截断的输出）：整段都在块里，不是只剩第一行。
    assert one("```py\na = 1\nb = 2") == '<pre><code class="lang-py">a = 1\nb = 2</code></pre>'
    # 代码块之后的内容仍然按块级语法解析：修 bug 不能把后面的段落吃掉。
    assert one("```py\na = 1\n```\n\n段落") == '<pre><code class="lang-py">a = 1</code></pre><p>段落</p>'
    # 空围栏：既没有语言也没有内容，渲染成空串（而不是一个空 <pre>）。
    assert one("```\n```") == ""
    # 两个代码块之间的段落也必须还在：懒惰匹配不能贪到下一个围栏之外。
    assert one("```\n1\n```\n\ntext\n\n```\n2\n```") == (
        "<pre><code>1</code></pre><p>text</p><pre><code>2</code></pre>"
    )


# ------------------------------------------------------------------- 链接


def test_external_links_open_in_a_new_tab() -> None:
    assert one("[docs](https://example.com/a)") == (
        '<p><a href="https://example.com/a" target="_blank" rel="noopener noreferrer">docs</a></p>'
    )
    # 站内地址不开新标签，也没有 rel。
    assert one("[top](#top)") == '<p><a href="#top">top</a></p>'


def test_images_are_lazy_and_leak_no_referrer() -> None:
    assert one("![alt](https://example.com/i.png)") == (
        '<p><img src="https://example.com/i.png" alt="alt" loading="lazy" '
        'referrerpolicy="no-referrer"></p>'
    )


def test_text_is_escaped_once_and_only_once() -> None:
    """转义**只做一次**：在整段的入口处，不是每个 helper 各做一次。

    双转义的表现最隐蔽：`![Tom & Jerry](…)` 的 alt 显示成 `Tom &amp; Jerry`，
    而 `?a=1&b=2` 变成一个永远取不到的实参 —— 两者都不会报错，只是悄悄不对。
    这条盯住的正是「谁在 helper 里又转了一次」。
    """
    image = one("![Tom & Jerry](https://e/x.png)")
    assert 'alt="Tom &amp; Jerry"' in image, "图片 alt 被转义了两次"
    assert "&amp;amp;" not in image

    link = one("[q](https://e.com/?a=1&b=2)")
    assert 'href="https://e.com/?a=1&amp;b=2"' in link, "链接地址被转义了两次"
    assert "&amp;amp;" not in link

    # 换成链接形态也一样：label 来自同一段已转义文本。
    linked_image = render_with([("![Tom & Jerry](https://e/x.png)", {"images": "link"})])[0]
    assert ">Tom &amp; Jerry</a>" in linked_image
    assert "&amp;amp;" not in linked_image

    # 内容里的尖括号仍然只以实体出现（转义没被「修」成不转义）。
    assert "&lt;" in one("![a<b](https://e/x.png)")


def test_deep_quote_nesting_does_not_blow_the_stack() -> None:
    """引用嵌套必须有上限：正文是别人写的，而栈不是无限的。

    8000 个 `>` 曾经直接 `RangeError: Maximum call stack size exceeded` ——
    这不是「排版难看一点」，是社区页整页塌：渲染点在渲染列表的 try 里，
    异常一冒出去光标就不前进，重试还是同一条帖。
    """
    html = one(">" * 20000 + " x")
    assert "x" in html, "内容不能因为太深就丢掉"
    assert html.count("<blockquote>") <= 8, "嵌套深度没有封顶"
    # 到顶之后剩下的 `>` 按字面量站在那里，而不是被吃掉。
    assert "&gt;" in html


def test_an_image_can_be_a_link_instead_of_a_tracking_pixel() -> None:
    """`images: "link"`：把「要不要取这张图」还给读者。

    内嵌的 `<img src>` 是**读者的浏览器**去作者指定的主机发请求 —— 一条帖就能
    把每个读到它的人的 IP、UA 与时间交给出题的人。社区页承诺过零出站请求，
    所以它要的是这个形态：地址保留、内容可见、点开才算数。
    """
    html = render_with([("![alt](https://example.com/i.png)", {"images": "link"})])[0]
    assert "<img" not in html, "社区页上不许出现内嵌图"
    assert html == (
        '<p><a href="https://example.com/i.png" target="_blank" rel="noopener noreferrer">alt</a></p>'
    )

    # 没有替代文字时用地址当标签，内容不丢。
    bare = render_with([("![](https://example.com/i.png)", {"images": "link"})])[0]
    assert ">https://example.com/i.png</a>" in bare

    # 危险地址照旧退化成文字：那个形态下连链接都不成立。
    dangerous = render_with([("![x](javascript:alert(1))", {"images": "link"})])[0]
    assert "<a " not in dangerous and "<img" not in dangerous and "x" in dangerous

    # 默认仍是内嵌：聊天气泡那一份行为一个字都不变。
    assert "<img src=" in render_with([("![alt](https://example.com/i.png)", {})])[0]
    assert "<img src=" in one("![alt](https://example.com/i.png)")


@pytest.mark.parametrize(
    "source",
    [
        "[x](javascript:alert(1))",
        "[x](JAVASCRIPT:alert(1))",
        "[x](java\tscript:alert(1))",
        "[x](data:text/html,<script>alert(1)</script>)",
        "[x](vbscript:msgbox(1))",
        "[x](//evil.example/phish)",
        "![x](javascript:alert(1))",
    ],
)
def test_dangerous_urls_degrade_to_text(source: str) -> None:
    html = one(source)
    assert "<a " not in html
    assert "<img " not in html
    # 内容不能丢：链接不成立，但用户还得看见对方写了什么。
    assert "x" in html


# --------------------------------------------------------------------- XSS


# 渲染器只会产出这些标签。任何别的东西出现，都意味着有一条规则把输入的
# 尖括号原样透了出去 —— 比逐个列黑名单可靠得多。
ALLOWED_TAGS = {
    "a", "b", "blockquote", "br", "code", "del", "em", "h1", "h2", "h3", "h4",
    "h5", "h6", "hr", "img", "li", "ol", "p", "pre", "strong", "table", "tbody",
    "td", "th", "thead", "tr", "ul",
}


@pytest.mark.parametrize(
    "source",
    [
        "<script>alert(1)</script>",
        "<img src=x onerror=alert(1)>",
        "<svg/onload=alert(1)>",
        "**<b>x</b>**",
        "> <script>alert(1)</script>",
        "| <script> |\n|---|\n| x |",
        "```<script>alert(1)</script>```",
        "`<script>alert(1)</script>`",
        "[<script>](https://example.com)",
    ],
)
def test_reply_html_is_never_live_markup(source: str) -> None:
    html = one(source)
    tags = set(re.findall(r"<([a-zA-Z][\w-]*)", html))
    assert tags <= ALLOWED_TAGS, f"渲染出了白名单外的标签：{sorted(tags - ALLOWED_TAGS)}"
    assert "javascript:" not in html.lower()
    # 转义后的形态还在：内容可见，只是不再是指令。
    assert "&lt;" in html


# ------------------------------------------------------------ 前端接线回归


def test_only_agent_replies_and_markdown_files_are_rendered() -> None:
    """用户自己的输入必须留在纯文本。

    否则人打一句「# 标题」会莫名其妙变成大标题，而错误文案本来就是服务端
    拼好的整句，过一遍 Markdown 只会改坏它。

    第二处渲染点是附件灯箱（2026-11-13 起）：一份 **Markdown 文档**按渲染结果打开。
    判据是 `previewView`（名字像 md **且** 字节是文本），不是「这段文本里
    有 `#`」。护栏因此从「只准出现一次」变成「两处都写在条件表达式的分支
    上」—— 渲染仍然是 opt-in，而不是默认。
    """
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert 'import { renderMarkdown } from "./md.js";' in app
    # 正文先过 `messageText()`：agent 的原话原样透传，面板自己写的「码」（远端丢了
    # 任务、本地终止）在那里按当前语言变成句子。渲染分支的判据没有变 —— 仍然只有
    # agent 的回复走 Markdown，错误文案与用户输入都留在纯文本。
    assert 'role === "agent" ? renderMarkdown(body) : esc(body)' in app
    assert "const body = messageText(message);" in app
    assert app.count("renderMarkdown(") == 2
    # 第一处：只有 agent 的角色分支；第二处：只有判定为 Markdown 文档时。
    assert app.count("renderMarkdown(body)") == 1
    # 判据算一次、两个决定（是否渲染 / 用哪种视图）都从它出发，不许各算一遍。
    assert "const view = previewView(file);" in app
    assert 'view === "rendered" ? renderMarkdown(part.text) : ""' in app
    # 加了渲染视图，原文视图也不能退化：非 md 文本仍然只经 textContent。
    assert "pre.textContent = part.text" in app
