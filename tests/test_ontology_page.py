"""本体图页（/ontology）：一个独立文档，从文本查看器里新开标签页进来。

文本型的本体查看器保持原样；这一页把同一份模型画成图。这里钉的是便宜而关键的
几条：路由能开、页面加载的模块在那儿、查看器里的链接确实新开标签页、地址参数
只有一个真源（`ontology.js` 的 `ONTOLOGY_AGENT_PARAM`），以及这一页自己不设
口令门（它取数的 API 才有）。

真正的「画得对不对」在 tests/js/ontologygraph.test.mjs（图的数据与布局）。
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


def test_the_page_modules_are_served(client) -> None:
    for name in ("ontologypage.js", "ontologygraph.js", "ontology.js", "theme.js", "html.js"):
        response = client.get(f"/static/{name}")
        assert response.status_code == 200, f"{name} is not served"


def test_the_viewer_links_to_the_graph_page_in_a_new_tab() -> None:
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert "ontologyGraphUrl" in app, "查看器应该用 ontology.js 的 ontologyGraphUrl 造链接"
    assert 'target="_blank"' in app, "本体图要在新标签页里打开"
    assert 'rel="noopener"' in app, "新标签页的链接要带 noopener"
    assert "ontology-graph-link" in app, "查看器 footer 里的图表链接不见了"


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
