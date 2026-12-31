"""本体图页（/ontology）：一个独立文档，从文本查看器里新开标签页进来。

文本型的本体查看器保持原样；这一页把同一份模型画成图。这里钉的是便宜而关键的
几条：路由能开、页面加载的模块在那儿、查看器里的链接在**顶部**（不用滚到底才
看得见）且确实新开标签页、地址参数只有一个真源（`ontology.js` 的
`ONTOLOGY_AGENT_PARAM`）、这一页自己不设口令门（它取数的 API 才有），
以及这一页带着**自己的**本体助手（容器不叫 #agent-drawer —— 那会被 Esc 藏掉）。

真正的「画得对不对」在 tests/js/ontologygraph.test.mjs（图的数据与布局），
助手能力的判据在 tests/js/catalog.test.mjs 的「本体图页」一节。
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from oacp.app import create_app
from oacp.config import Settings

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "src" / "oacp" / "web"


def test_the_ontology_page_is_served(client) -> None:
    page = client.get("/ontology")
    assert page.status_code == 200
    assert "ontology-page" in page.text
    assert "/static/ontologypage.js" in page.text
    assert "/static/styles.css" in page.text
    # 这一页的助手：容器是 ontology-agent（不是面板抽屉的 agent-drawer），
    # 里面仍是 panel.js 认的那套 #agent-* 节点。
    assert 'id="ontology-agent"' in page.text
    assert 'id="agent-log"' in page.text and 'id="agent-input"' in page.text
    assert 'id="agent-drawer"' not in page.text, "本体图页的助手是常驻一列，不是那个会被 Esc 藏掉的抽屉"


def test_the_page_modules_are_served(client) -> None:
    for name in (
        "ontologypage.js",
        "ontologygraph.js",
        "ontology.js",
        "theme.js",
        "html.js",
        "agent/panel.js",
        "agent/catalog.js",
        "agent/client.js",
        "agent/tablock.js",
        "agent/wire.js",
    ):
        response = client.get(f"/static/{name}")
        assert response.status_code == 200, f"{name} is not served"


def test_the_viewer_links_to_the_graph_page_in_a_new_tab() -> None:
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert "ontologyGraphUrl" in app, "查看器应该用 ontology.js 的 ontologyGraphUrl 造链接"
    assert 'target="_blank"' in app, "本体图要在新标签页里打开"
    assert 'rel="noopener"' in app, "新标签页的链接要带 noopener"
    assert "ontology-graph-link" in app, "查看器里的图表链接不见了"


def test_the_graph_link_sits_at_the_top_not_in_the_footer() -> None:
    """链接在顶部条里（标题下面就能看见），不在 footer —— 以前要滚到底才看得见。"""
    app = (WEB / "app.js").read_text(encoding="utf-8")
    topbar = app.index('class="ontology-topbar"')
    link = app.index("${ontologyGraphLink(agent)}")
    footer = app.index("<footer>", link)
    assert topbar < link < footer, "图表视图链接应该出现在顶部条里，而不是 footer 里"
    assert app.count("${ontologyGraphLink(agent)}") == 1, "只该有一处渲染这条链接"


def test_the_graph_page_boots_its_own_assistant_scoped_to_this_ontology() -> None:
    page = (WEB / "ontologypage.js").read_text(encoding="utf-8")
    assert "./agent/panel.js" in page, "本体助手复用同一套抽屉（连接 / 重连 / 转录 / tablock）"
    assert "./agent/catalog.js" in page, "声明与指令来自 catalog.js 的 ontology 那一页"
    assert "ONTOLOGY_INSTRUCTIONS" in page
    assert 'page: "ontology"' in page, "只声明本体图页那 8 条，不是面板页的 37 条"
    assert "oacp.ontology.agent.owner" in page, "与面板页的助手各用一把锁（两页可以同时用）"
    assert "oacp.ontology.agent.log" in page, "转录按 agentId 分开"
    # 助手的词（panel.js 认的 agent.* 键）在这本字典里也得有。
    assert '"agent.title"' in page and '"agent.online"' in page


def test_the_link_and_the_page_agree_on_the_url_shape() -> None:
    ontology = (WEB / "ontology.js").read_text(encoding="utf-8")
    assert 'ONTOLOGY_AGENT_PARAM = "agent"' in ontology
    assert 'ONTOLOGY_GRAPH_PATH = "/ontology"' in ontology
    page = (WEB / "ontologypage.js").read_text(encoding="utf-8")
    assert "ONTOLOGY_AGENT_PARAM" in page, "页面必须读 ontology.js 里的同一个参数名"


def test_the_graph_page_is_open_while_the_api_stays_gated(tmp_path) -> None:
    settings = Settings(
        db_path=str(tmp_path / "graph.db"),
        probe_enabled=False,
        panel_token="correct-horse-battery-staple",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        # 页面本身只是静态文档：数据从 API 取，那一道门由 API 把着
        assert client.get("/ontology").status_code == 200
        assert client.get("/api/panel/agents/a_x/ontology").status_code == 401
