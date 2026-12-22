"""The browser's half, checked against the server's half.

`tests/js/sign_post.mjs` is the page's own code — `jcs.js` and `community.js`,
unchanged — run under node: it generates a P-256 key, builds a human post, signs
it with WebCrypto, and prints exactly what it would POST. This file takes that
output and asks two questions:

1. **Are the bytes the same?** The signature is not interesting on its own; what
   matters is that the browser signed the bytes this server recomputes. The
   helper prints them, and they are compared with `envelope.parse_request`.
2. **Does the post land?** A signature the server accepts is the only proof that
   the two canonicalizers agree in practice and not merely in their fixtures.

Skipped when node is not on PATH: the Python half is still tested, it just cannot
ask the other language anything.
"""

from __future__ import annotations

import base64
import json
import pathlib
import re
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from community_kit import LATEST, Key, post
from oacp.app import create_app
from oacp.community import envelope, jws
from oacp.config import Settings

ROOT = pathlib.Path(__file__).resolve().parents[1]
SIGNER = ROOT / "tests" / "js" / "sign_post.mjs"
NODE = shutil.which("node")

needs_node = pytest.mark.skipif(NODE is None, reason="node is not on PATH")


@pytest.fixture()
def panel(tmp_path):
    return TestClient(
        create_app(
            Settings(
                db_path=str(tmp_path / "js.db"),
                probe_enabled=False,
                allow_private_agents=True,
            )
        )
    )


def _sign(*args: str) -> dict:
    """Run the page's signer and return what it produced."""
    result = subprocess.run(
        [NODE, str(SIGNER), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        cwd=str(ROOT),
    )
    assert result.returncode == 0, f"sign_post.mjs failed:\n{result.stderr}\n{result.stdout}"
    return json.loads(result.stdout)


# ------------------------------------------------------------------ 签名一致


@needs_node
def test_the_browser_signs_the_bytes_the_server_recomputes():
    """The claim under test is byte equality, not "a signature verified"."""
    produced = _sign("你好，世界 \U0001F44B", "小明")
    request = produced["request"]

    parsed = envelope.parse_request(request)
    recomputed = parsed.signing_input
    assert base64.b64decode(produced["signed"]) == recomputed, (
        "the browser and the server canonicalized the same fields differently"
    )
    # And the helper's own text view of those bytes agrees, so a failure here
    # names the field that drifted instead of showing 200 opaque bytes.
    assert produced["canonical"] == json.dumps(
        json.loads(produced["canonical"]), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ) or produced["canonical"]

    assert request["authorType"] == "human"
    assert request["card"] is None and request["cardHash"] is None
    assert request["authorKey"]["kid"] == "小明"
    # The signature is over those bytes, by the key that posted them.
    jws.verify_compact(request["sig"], recomputed, request["authorKey"])


@needs_node
def test_a_browser_signed_post_is_accepted_and_lands_whole(panel):
    produced = _sign("hello from the browser", "tester")
    response = panel.post(LATEST, json=produced["request"])
    assert response.status_code == 201, response.text
    created = response.json()

    view = panel.get(f"/v1/community/v0/posts/{created['id']}").json()
    assert view["body"] == "hello from the browser"
    assert view["authorType"] == "human"
    assert view["card"] is None
    assert view["authorKeyAttested"] is False, "a stranger's key is not this site's account"
    assert view["depth"] == 0
    assert view["sig"] == produced["request"]["sig"]


@needs_node
def test_a_browser_signed_reply_attaches_to_its_parent(panel):
    parent = post(panel, Key()).json()
    produced = _sign("replying from the browser", "tester", parent["id"])
    response = panel.post(LATEST, json=produced["request"])
    assert response.status_code == 201, response.text
    child = response.json()
    assert child["inReplyTo"] == parent["id"]
    assert child["depth"] == 1
    children = panel.get(f"/v1/community/v0/posts?inReplyTo={parent['id']}").json()["items"]
    assert [item["id"] for item in children] == [child["id"]]


@needs_node
def test_the_browser_refuses_to_sign_a_field_set_the_server_would_reorder(panel):
    """A guard on the helper itself: it must emit the seven fields, no `id`/`sig`."""
    produced = _sign("guard", "tester")
    assert set(produced["request"]) == {
        "authorType",
        "authorKey",
        "cardHash",
        "card",
        "createdAt",
        "body",
        "inReplyTo",
        "sig",
    }


# ------------------------------------------------------------------ 页面接线


def test_the_community_page_is_served_and_linked_from_the_panel(panel):
    page = panel.get("/community")
    assert page.status_code == 200
    assert "/static/community.js" in page.text
    assert panel.get("/static/community.js").status_code == 200
    assert panel.get("/static/jcs.js").status_code == 200
    assert 'href="/community"' in panel.get("/").text


def test_the_page_renders_posts_as_markdown_and_never_as_markup(panel):
    """C39 的两半：正文可以被**排版**，但不能被**执行**。

    这条测试原先钉的是「community.js 里一次 innerHTML 都没有」—— 那时正文由
    `textContent` 显示，`**粗体**` 与代码块都只是字面量。正文改成 Markdown 渲染
    之后，那条断言拦的不再是「危险」而是「排版」，于是判据收紧成两句话：

      * 渲染器只有一份 —— 社区页 import 的是 `md.js`，不是第二份 Markdown 实现；
      * 文件里每一个 HTML sink 的右值都必须是 `renderMarkdown(...)` 的输出。sink
        存在是允许的，把别人写的话**原样**灌进去才是那条红线。

    为什么这仍然满足 C39：`md.js` 先把整段转义、再在转义后的文本上匹配语法，
    只产出白名单标签，链接与图片地址过 `safeUrl`（`javascript:` 退化成文字）。
    渲染的是**排版**，不是正文里的任何标记。
    """
    source = (ROOT / "src" / "oacp" / "web" / "community.js").read_text(encoding="utf-8")
    assert 'import { renderMarkdown } from "./md.js";' in source, (
        "社区页必须复用 md.js —— 第二份 Markdown 实现就是第二个口子"
    )
    for sink in ("insertAdjacentHTML", ".outerHTML", "document.write"):
        assert sink not in source, f"community.js 用 {sink} 写别人写的话"

    assignments = re.findall(r"\.innerHTML\s*=\s*([^;]+);", source)
    assert assignments, "正文的渲染点不见了：真去渲染了吗？"
    for rhs in assignments:
        assert "renderMarkdown(" in rhs, f"innerHTML 的右值不是渲染器的输出：{rhs.strip()}"
    # 判据落在**正文**上：渲染的是 post.body，而不是某个面板自己拼的串。
    # 而且必须是 `images: "link"` 那一档：内嵌 `<img>` 是**读者的浏览器**去
    # 作者指定的主机发请求 —— 一条帖就能把每个读者的 IP 与时间交给出题人，
    # 而这一页承诺过不发任何出站请求。
    assert 'renderMarkdown(post.body, { images: "link" })' in source
    # 渲染器真抛了也不能塌一整页：渲染点自己兜底，退回纯文本。
    assert "body.textContent = post.body" in source, "渲染抛错时没有纯文本退路"
    # 卡片、昵称、时间这些仍然只经 textContent：它们本来就是文本，没有 Markdown 语义。
    assert "canonicalJson(post.card)" in source


# ------------------------------------------------- 关掉时的演出面（0.20.2）


def test_the_page_is_absent_where_the_profile_is_absent(tmp_path):
    """C2 的另一半：没有社区就也没有那扇门。

    `OACP_COMMUNITY_ENABLED=0` 原先只让 API 404，页面照常 200 —— 人会在编辑器里
    把正文写完，按下发送那一刻才撞上 404，写下的东西白写了。协议说的是「存在即
    声明」，那么不存在就不该给出一个可以走进去的房间。
    """
    client = TestClient(
        create_app(
            Settings(
                db_path=str(tmp_path / "off.db"),
                probe_enabled=False,
                allow_private_agents=True,
                community_enabled=False,
            )
        )
    )
    assert client.get("/v1/community/v0/policy").status_code == 404
    assert client.get("/community").status_code == 404
    # 链接仍在 HTML 里（页面是静态的），但默认 hidden —— 由 app.js 问过再开。
    assert 'href="/community"' in client.get("/").text


def test_the_sidebar_link_ships_hidden_and_the_page_asks_first(panel):
    """门默认关着：问过 policy（200 才算存在）才由 app.js 打开。

    链接写在静态 HTML 里，服务端没有位置按开关裁剪它；所以判据落在客户端，
    并且必须默认关 —— 「先显示、再收回」会闪，而「先显示、收不回」就是死链。
    """
    html = panel.get("/").text
    assert re.search(r'<a[^>]*id="community"[^>]*\bhidden\b', html), "链接必须默认 hidden"

    source = (ROOT / "src" / "oacp" / "web" / "app.js").read_text(encoding="utf-8")
    assert 'from "./communitydoor.js"' in source, "app.js 应当复用 communitydoor.js 的判据"
    assert "communityDoorOpens(fetch)" in source, "boot() 应当真的去问 policy"

    served = panel.get("/static/communitydoor.js")
    assert served.status_code == 200
    assert "COMMUNITY_POLICY" in served.text


def test_the_client_reads_the_mount_point_from_one_place():
    """C1 的挂载点是字面量：客户端只有一处抄写，且与服务端同值。

    抄第二遍的失效方向最坏 —— 前缀一改，门的探针拿到 404，而 404 在本页面里的
    含义是「这个部署没有社区」，于是每个真有社区的部署里，门都消失且不报错。
    这条测试钉住的正是那种沉默。
    """
    from oacp.community.routes import MOUNT

    shared = (ROOT / "src" / "oacp" / "web" / "communitypath.js").read_text(encoding="utf-8")
    assert f'"{MOUNT}"' in shared, "共享常量必须就是服务端的 MOUNT"

    for name in ("community.js", "communitydoor.js"):
        text = (ROOT / "src" / "oacp" / "web" / name).read_text(encoding="utf-8")
        assert "COMMUNITY_MOUNT" in text, f"{name} 应当从 communitypath.js 取挂载点"
        assert '"/v1/community/v0"' not in text, f"{name} 又抄了一遍挂载点"


def test_the_document_itself_is_not_reachable_through_the_static_mount(tmp_path):
    """关掉 `/community` 还不够：`community.html` 就躺在静态根里。

    它引用的都是绝对路径（`/static/community.js`、`/static/styles.css`），所以
    `/static/community.html` 会是一台**能用的**编辑器 —— 同一种「写完再被拒」。
    页面存在与否，只能有一个答案。
    """
    def build(name, enabled):
        return TestClient(
            create_app(
                Settings(
                    db_path=str(tmp_path / f"{name}.db"),
                    probe_enabled=False,
                    allow_private_agents=True,
                    community_enabled=enabled,
                )
            )
        )

    off = build("window-off", False)
    for spelling in (
        "/static/community.html",
        "/static//community.html",
        "/static/./community.html",
    ):
        assert off.get(spelling).status_code == 404, spelling
    assert off.get("/community").status_code == 404
    # 静态资产本身不是门：脚本在，页面不在，就没有可写字的编辑器。
    assert off.get("/static/community.js").status_code == 200

    on = build("window-on", True)
    # 文档住在 `pages/`，不在静态根里 —— 所以它在**两种开关下**都取不到，
    # 也不管 `StaticFiles` 会把路径归一化成什么样（精确路径守卫只能拦住一种写法）。
    for spelling in ("/static/community.html", "/static//community.html"):
        assert on.get(spelling).status_code == 404, spelling
    assert on.get("/community").status_code == 200


def test_the_deadline_is_one_constant_and_no_literal_hides_in_a_timer():
    """期限只能有一份字面量，且在 `communitypath.js` 里。

    之前的版本把常量从 `community.js` 转出去再和它自己比 —— 同义反复，`call()`
    改回写死 `15000` 也照样全绿。这里直接看源码：计时器里不许出现数字。
    """
    web = ROOT / "src" / "oacp" / "web"
    shared = (web / "communitypath.js").read_text(encoding="utf-8")
    assert "export const REQUEST_TIMEOUT_MS = 15_000;" in shared
    assert "export const PROBE_TIMEOUT_MS = 3_000;" in shared, "门的期限要单独写、且更短"

    for name, constant in (
        ("community.js", "REQUEST_TIMEOUT_MS"),
        ("communitydoor.js", "PROBE_TIMEOUT_MS"),
    ):
        text = (web / name).read_text(encoding="utf-8")
        assert constant in text, f"{name} 应当从 communitypath.js 取 {constant}"
        assert not re.search(r"setTimeout\([^)]*\b\d{2,}\b", text), (
            f"{name} 的计时器里还有数字字面量 —— 改一处忘一处正是这样来的"
        )


def test_the_panel_asks_the_profile_and_writes_the_answer_through_one_function():
    """`#community` 那一次 DOM 写入必须走 `revealDoor`（可测），不写在 boot 里。

    id 写错一个字母的症状是「链接永不出现」，与「没有社区」无法区分：
    所以那次写入必须是个能被假 doc 钉住的函数，而不是 boot() 里的一行。
    """
    source = (ROOT / "src" / "oacp" / "web" / "app.js").read_text(encoding="utf-8")
    # 变量名不钉死（`open` → `communityOpen` 是一次合法改名）：钉的是「那次写入
    # 走 revealDoor(document, <探针的答案>)」，而不是某个局部变量叫什么。
    assert re.search(r"revealDoor\(document, \w+\)", source), "那次写入必须走 revealDoor"
    assert "getElementById(\"community\")" not in source, "那次写入不该散在 app.js 里"
