"""The panel's own assistant, as a DingTalk binding.

Two kinds of test live here, and they guard different things:

* the **wiring** — `/list` shows the entry, `/use` stores the reserved id, and a
  message whose binding is that id reaches `oacp.assistant` instead of A2A. Fast,
  no sockets, no model.
* the **conversation** — one real ``aaas.Server``, the real ``aaas.Caller``, a
  scripted handler that calls one of our tools. Skipped when the optional extra
  is missing: a suite that fails on an absent optional dependency teaches people
  to ignore failures.
"""

from __future__ import annotations

import asyncio
import queue
import threading

import pytest

from oacp import assistant
from oacp.channels import commands
from oacp.channels.dingtalk import (
    ASSISTANT_MEDIA_TEXT,
    ASSISTANT_OFF_TEXT,
    DingTalkChannel,
    _Generation,
)
from oacp.channels.store import DingTalkStore


# --------------------------------------------------------------------- fixtures


class _Registry:
    """Just enough of the registry for `/list` and the read-only tool."""

    def __init__(self, agents: list[dict]) -> None:
        self.agents = agents

    def list_agents(self, *, limit: int = 100, cursor: str | None = None, full: bool = False) -> dict:
        return {"items": self.agents, "nextCursor": None}

    def get(self, agent_id: str, *, include_retired: bool = False):
        return next((agent for agent in self.agents if agent["id"] == agent_id), None)


class _Sessions:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.asked: list[int] = []

    def list_sessions(self, *, agent_id: str | None = None, limit: int = 20) -> dict:
        self.asked.append(limit)
        return {"items": self.rows[:limit]}


AGENTS = [
    {"id": "a_1", "name": "地理智能体", "url": "https://geo.example/a2a", "status": "ok"},
    {"id": "a_2", "name": "天气智能体", "url": "https://sky.example/a2a", "status": "down"},
]

SESSIONS = [
    {
        "id": "s_1",
        "title": "钉钉 · 张三",
        "agentId": "a_1",
        "agentName": "地理智能体",
        "messageCount": 4,
        "updatedAt": "2026-12-14T10:00:00",
    }
]


def _channel(tmp_path, *, link: bool = True, agent_id: str = assistant.ID):
    store = DingTalkStore(tmp_path / "dingtalk.json")
    store.update(
        client_id="ding-id",
        client_secret="ding-secret",
        agent_id=agent_id,
        enabled=True,
    )
    channel = DingTalkChannel(
        store,
        _Registry(AGENTS),
        _Sessions(SESSIONS),
        assistant_link=assistant.Link(url="ws://127.0.0.1:9") if link else None,
    )
    gen = _Generation(
        stop=threading.Event(),
        busy=threading.Event(),
        work=queue.Queue(),
        commands=queue.Queue(),
        config=store.get(),
    )
    # A real channel is applied before it answers; `_answer` writes the peer map
    # only while its own generation is still the current one.
    channel._generation = gen
    return channel, gen


def _replies(channel) -> list[tuple[str, bool]]:
    """Capture what the channel says instead of calling the webhook."""
    said: list[tuple[str, bool]] = []

    def _reply(gen, message, text, *, error: bool = False) -> bool:
        said.append((text, error))
        return True

    channel._reply = _reply  # type: ignore[method-assign]
    return said


def _message(**overrides) -> dict:
    message = {
        "text": "面板里有哪些智能体？",
        "kind": "user",
        "peer_id": "u-1",
        "user_id": "u-1",
        "display": "张三",
        "msg_id": "m-1",
        "reply_token": "https://hook.example/reply",
    }
    message.update(overrides)
    return message


# ------------------------------------------------------------------- the entry


def test_the_entry_is_a_registry_row_in_every_way_that_matters() -> None:
    # `/list` and `/use` already read `id`/`name`; shaped like a row, the
    # assistant needs no second resolution rule to keep in sync.
    row = assistant.record()
    assert row["id"] == assistant.ID
    assert row["name"] == "智能体面板助手"
    assert commands.label(row) == assistant.NAME
    assert commands.resolve([row], "智能体面板助手") == (assistant.ID, "")
    assert commands.resolve([row], "1") == (assistant.ID, "")


def test_the_assistant_is_listed_last_so_the_numbers_stay_put(tmp_path) -> None:
    channel, _gen = _channel(tmp_path)
    listed = channel._agents()
    assert [row["id"] for row in listed] == ["a_1", "a_2", assistant.ID]
    text = commands.list_text(listed, assistant.ID)
    assert "3. 智能体面板助手（当前）" in text


def test_a_channel_with_no_assistant_never_offers_one(tmp_path, monkeypatch) -> None:
    no_link, _gen = _channel(tmp_path, link=False)
    assert [row["id"] for row in no_link._agents()] == ["a_1", "a_2"]

    # Also absent when the optional caller is missing: an entry that cannot work
    # is worse than no entry, because `/use` would then bind a dead target.
    monkeypatch.setattr(assistant, "available", lambda: False)
    no_lib, _gen = _channel(tmp_path / "second")
    assert [row["id"] for row in no_lib._agents()] == ["a_1", "a_2"]


def test_use_stores_the_reserved_id(tmp_path) -> None:
    channel, gen = _channel(tmp_path, agent_id="a_1")
    said = _replies(channel)
    channel._command(gen, _message(), {"name": commands.USE, "arg": "智能体面板助手"})
    assert channel.store.get().agent_id == assistant.ID
    assert said and "智能体面板助手" in said[0][0]


# ------------------------------------------------------------------ the answer


def test_a_message_reaches_the_assistant_and_is_remembered(tmp_path, monkeypatch) -> None:
    channel, gen = _channel(tmp_path)
    said = _replies(channel)
    seen: dict = {}

    def fake_answer(link, text, *, functions=(), history=(), session_id=""):
        seen.update(
            {"url": link.url, "text": text, "history": list(history), "functions": list(functions)}
        )
        return assistant.Answer(text="两个：地理智能体、天气智能体。", session="aaas-1")

    monkeypatch.setattr(assistant, "answer", fake_answer)
    channel._answer(_message(), gen)

    assert seen["text"] == "面板里有哪些智能体？"
    assert seen["url"] == "ws://127.0.0.1:9"
    # Two read-only windows, not the drawer's 26: what this side cannot do is
    # never declared.
    assert [tool.name for tool in seen["functions"]] == [
        "panel_agents_list",
        "panel_sessions_recent",
    ]
    assert said == [("两个：地理智能体、天气智能体。", False)]
    # The next turn gets this one back, and the server's session is recorded so a
    # restarted server can be noticed rather than answered from thin air.
    key = "panel:assistant|u-1"
    assert channel.assistant_history[key] == [
        ("user", "面板里有哪些智能体？"),
        ("assistant", "两个：地理智能体、天气智能体。"),
    ]
    assert channel.store.get().peers[key] == "aaas-1"


def test_a_picture_is_refused_out_loud_not_swallowed(tmp_path, monkeypatch) -> None:
    channel, gen = _channel(tmp_path)
    said = _replies(channel)
    monkeypatch.setattr(
        assistant,
        "answer",
        lambda link, text, **kwargs: assistant.Answer(text="收到。"),
    )
    channel._answer(_message(text="这张图里是什么", media=[{"kind": "image", "download": "c"}]), gen)
    assert [text for text, _error in said] == [ASSISTANT_MEDIA_TEXT, "收到。"]


def test_a_picture_with_no_words_does_not_become_a_question(tmp_path, monkeypatch) -> None:
    """The real callback shape: `extract_text` leaves `[图片]` behind, not "".

    That bracket is a stand-in for bytes this path never sends, so it must not
    become the question a model is asked about a picture it never received.
    """
    channel, gen = _channel(tmp_path)
    said = _replies(channel)
    monkeypatch.setattr(
        assistant,
        "answer",
        lambda *args, **kwargs: pytest.fail("a media-only message is not a turn"),
    )
    channel._answer(_message(text="[图片]", media=[{"kind": "image", "download": "c"}]), gen)
    assert [text for text, _error in said] == [ASSISTANT_MEDIA_TEXT]


def test_words_beside_a_picture_survive_the_dropped_bracket(tmp_path, monkeypatch) -> None:
    channel, gen = _channel(tmp_path)
    _replies(channel)
    seen: dict = {}

    def fake_answer(link, text, *, functions=(), history=(), session_id=""):
        seen["text"] = text
        return assistant.Answer(text="嗯。")

    monkeypatch.setattr(assistant, "answer", fake_answer)
    channel._answer(
        _message(text="[图片]\n这张图里是什么", media=[{"kind": "image", "download": "c"}]), gen
    )
    assert seen["text"] == "这张图里是什么"


def test_a_failure_is_one_true_sentence(tmp_path, monkeypatch) -> None:
    channel, gen = _channel(tmp_path)
    said = _replies(channel)
    monkeypatch.setattr(
        assistant,
        "answer",
        lambda *args, **kwargs: assistant.Answer(problem="面板助手连不上 ws://127.0.0.1:9（ConnectionRefusedError）。"),
    )
    channel._answer(_message(), gen)
    assert said and said[0][1] is True  # a turn that produced nothing ends in error
    assert said[0][0].startswith("面板助手连不上")


def test_a_forgotten_session_is_retried_once_with_a_fresh_one(tmp_path, monkeypatch) -> None:
    channel, gen = _channel(tmp_path)
    _replies(channel)
    channel.store.set_peer("panel:assistant|u-1", "aaas-gone")
    asked: list[str] = []

    def fake_answer(link, text, *, functions=(), history=(), session_id=""):
        asked.append(session_id)
        if session_id:
            return assistant.Answer(problem="面板助手不认识这个会话了。", session_lost=True)
        return assistant.Answer(text="从头开始也行。", session="aaas-2")

    monkeypatch.setattr(assistant, "answer", fake_answer)
    channel._answer(_message(), gen)
    assert asked == ["aaas-gone", ""]
    assert channel.store.get().peers["panel:assistant|u-1"] == "aaas-2"


def test_a_plain_failure_is_not_retried(tmp_path, monkeypatch) -> None:
    """One dead address must not cost the budget twice.

    A refused connection or a timeout is not a lost session: retrying it would
    spend the whole turn budget again and keep the channel's single worker away
    from every other chat while it does.
    """
    channel, gen = _channel(tmp_path)
    said = _replies(channel)
    channel.store.set_peer("panel:assistant|u-1", "aaas-1")
    attempts = []

    def fake_answer(link, text, *, functions=(), history=(), session_id=""):
        attempts.append(session_id)
        return assistant.Answer(problem="面板助手连不上 ws://127.0.0.1:9（ConnectionRefusedError）。")

    monkeypatch.setattr(assistant, "answer", fake_answer)
    channel._answer(_message(), gen)
    assert attempts == ["aaas-1"], "a connection failure is reported after one attempt"
    assert said and said[0][1] is True


def test_without_a_link_the_channel_says_so(tmp_path, monkeypatch) -> None:
    channel, gen = _channel(tmp_path, link=False)
    said = _replies(channel)
    monkeypatch.setattr(assistant, "is_ours", lambda agent_id: True)
    channel._answer(_message(), gen)
    assert said == [(ASSISTANT_OFF_TEXT, False)]


# ---------------------------------------------------------------- pure helpers


def test_history_is_trimmed_from_the_tail() -> None:
    history = [("user", "一"), ("assistant", "二"), ("user", "三"), ("assistant", "四")]
    assert assistant.trim(history) == history

    monkeypatch_limit = assistant.HISTORY_MESSAGES
    try:
        assistant.HISTORY_MESSAGES = 2
        assert assistant.trim(history) == [("user", "三"), ("assistant", "四")]
    finally:
        assistant.HISTORY_MESSAGES = monkeypatch_limit


def test_the_character_cap_is_what_protects_the_context() -> None:
    history = [("user", "x" * 100), ("assistant", "y" * 100), ("user", "z" * 100)]
    original = assistant.HISTORY_CHARS
    try:
        assistant.HISTORY_CHARS = 150
        # The newest message is always kept — an empty history would be worse
        # than a long one — and everything older that does not fit is dropped.
        assert assistant.trim(history) == [("user", "z" * 100)]
    finally:
        assistant.HISTORY_CHARS = original


def test_the_newest_message_is_kept_but_cut_to_its_tail() -> None:
    """An exemption would make HISTORY_CHARS a cap the first big message breaks.

    The drawer cuts the same way (`historyForModel` slices the last `chars`), so
    the two callers agree about what one oversized message costs.
    """
    original = assistant.HISTORY_CHARS
    try:
        assistant.HISTORY_CHARS = 10
        assert assistant.trim([("user", "很" * 100)]) == [("user", "很" * 10)]
    finally:
        assistant.HISTORY_CHARS = original


def test_a_bad_limit_is_a_caller_mistake_not_a_broken_source() -> None:
    """`limit="ten"` is the model's error, and saying "读不到会话列表" would be a lie."""

    class _Sessions:
        def list_sessions(self, *, agent_id=None, limit=20):  # pragma: no cover - not reached
            raise AssertionError("the argument is checked before the data source")

    assert assistant._sessions(_Sessions(), "ten") == "limit 要一个整数，收到 'ten'。"


def test_a_url_is_only_ws_or_wss() -> None:
    assert assistant.is_url("ws://127.0.0.1:8888")
    assert assistant.is_url("wss://agent.example/ws")
    assert not assistant.is_url("http://127.0.0.1:8888")
    assert not assistant.is_url("")


def test_the_name_is_the_one_documented() -> None:
    # The name is user-facing vocabulary: `/list` prints it, `/use` accepts it,
    # and the docs promise it. One spelling, one place.
    assert assistant.NAME == "智能体面板助手"
    assert assistant.ID == "panel:assistant"


# --------------------------------------------------------------- a real server

aaas = pytest.importorskip("aaas", reason="the live assistant check needs the aaas extra")


class _LiveServer:
    """One real ``aaas.Server`` on its own loop thread, reachable by URL."""

    def __init__(self, handler) -> None:
        self.loop = asyncio.new_event_loop()
        self.server = aaas.Server(handler)
        self.url = ""
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self.server.start("127.0.0.1", 0))
        self.url = f"ws://127.0.0.1:{self.server.port}"
        self.ready.set()
        self.loop.run_forever()

    def __enter__(self) -> "_LiveServer":
        self.thread.start()
        assert self.ready.wait(15), "the aaas server did not start"
        return self

    def __exit__(self, *exc) -> None:
        done = asyncio.run_coroutine_threadsafe(self.server.close(), self.loop)
        try:
            done.result(10)
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(timeout=10)


def test_a_real_turn_calls_our_read_only_tool() -> None:
    """The one thing a fake caller cannot prove: the frames are the server's."""

    async def handler(ctx) -> None:
        ctx.delta("让我看看…")
        result = await ctx.call("panel_agents_list", {})
        # `FunctionResult` carries parts, not one string: joining them here is how
        # the server-side model would read the tool's answer.
        text = "".join(part.text for part in result.parts if part.text)
        ctx.reply(f"面板里有：{text}")

    with _LiveServer(handler) as server:
        answer = assistant.answer(
            assistant.Link(url=server.url, timeout=60),
            "面板里有哪些智能体？",
            functions=assistant.tools(_Registry(AGENTS), _Sessions(SESSIONS)),
        )

    assert answer.problem == "", answer.problem
    assert answer.session, "a session id is what lets a restarted server be noticed"
    assert "地理智能体" in answer.text
    assert "天气智能体" in answer.text


def test_an_unreachable_server_is_a_sentence_not_a_crash() -> None:
    # Port 9 is the discard port: never a model, and a connect that fails fast.
    answer = assistant.answer(
        assistant.Link(url="ws://127.0.0.1:9", timeout=5),
        "在吗？",
        functions=assistant.tools(_Registry(AGENTS), _Sessions(SESSIONS)),
    )
    assert answer.text == ""
    assert "面板助手连不上" in answer.problem or "面板助手出错了" in answer.problem


def test_no_address_is_named_rather_than_guessed() -> None:
    answer = assistant.answer(assistant.Link(url="http://127.0.0.1:8888"), "在吗？", functions=[])
    assert "没有地址" in answer.problem


# ------------------------------------------------------- the gates the review found


def test_assistant_here_asks_three_questions_not_one(tmp_path) -> None:
    """`available()` alone is not "this deployment can serve it"."""
    ok, _gen = _channel(tmp_path)
    assert ok.assistant_here() is True

    no_link, _gen = _channel(tmp_path / "a", link=False)
    assert no_link.assistant_here() is False

    # A link to something that is not a WebSocket address cannot answer either:
    # the entry must be absent, not present-and-refused-on-every-message.
    from oacp.channels.dingtalk import DingTalkChannel
    from oacp.channels.store import DingTalkStore

    store = DingTalkStore(tmp_path / "b/dingtalk.json")
    bad = DingTalkChannel(
        store, _Registry(AGENTS), _Sessions(SESSIONS), assistant_link=assistant.Link(url="http://x")
    )
    assert bad.assistant_here() is False
    assert [row["id"] for row in bad._agents()] == ["a_1", "a_2"]


def test_a_capped_listing_says_it_is_capped() -> None:
    """A tool that stopped at the first page would answer a bigger question than it asked."""

    class _Endless:
        def __init__(self) -> None:
            self.calls = 0

        def list_agents(self, *, limit=100, cursor=None, full=False):
            self.calls += 1
            return {"items": [{"id": f"a_{self.calls}", "name": f"Agent {self.calls}"}],
                    "nextCursor": "more"}

    registry = _Endless()
    lines = assistant._agents(registry)
    assert isinstance(lines, list)
    assert registry.calls == assistant.AGENT_PAGES
    # At the **head**: `panel_agents_list` clips the joined text, and a note at
    # the tail of ten pages is the first thing cut — losing the disclosure
    # exactly when the list is long enough to need it.
    assert lines[0].startswith("（只列出了前")
    assert len(lines) == assistant.AGENT_PAGES + 1


def test_the_settings_page_reports_the_channels_own_answer(client) -> None:
    got = client.get("/api/panel/dingtalk")
    assert got.status_code == 200
    body = got.json()
    assert body["assistant"]["id"] == assistant.ID
    assert body["assistant"]["name"] == assistant.NAME
    # The `client` fixture builds a panel with the assistant enabled and a default
    # `aaas_url`, so this deployment *can* serve it.
    assert body["assistant"]["available"] is True


def test_binding_the_assistant_survives_a_save(client) -> None:
    """`/use 智能体面板助手` writes the id, then the operator opens the form.

    The registry check would then answer "no such agent" about an entry this very
    page offered — the save has to accept it.
    """
    put = client.put(
        "/api/panel/dingtalk",
        json={
            "clientId": "id",
            "clientSecret": "secret",
            "agentId": assistant.ID,
            "enabled": False,
            "cardMode": False,
            "cardTemplateId": "",
        },
    )
    assert put.status_code == 200, put.text
    assert put.json()["settings"]["agentId"] == assistant.ID
