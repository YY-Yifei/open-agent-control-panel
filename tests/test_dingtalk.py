"""The DingTalk channel: the rules it runs by, and the settings it exposes.

Two halves, deliberately tested apart: everything that *decides* something is a
pure function (which frame, whose words, how a reply is shaped, which agent
``/use`` meant), and everything that *stores* something goes through the panel
API. No test here opens a socket — the connection itself is the one part that
cannot be pinned without the platform, and it is the part with the least logic.
"""

from __future__ import annotations

import json
import pathlib
import queue
import sys
import threading
import time
import types

import pytest

from conftest import make_card

from oacp.channels import commands
from oacp.channels.dingtalk import (
    BOT_TOPIC,
    CARD_KEY,
    CARD_PENDING,
    OAUTH_TOKEN_API,
    ack_payload,
    answer_files,
    answer_of,
    available,
    card_body,
    card_finalize_body,
    card_refused,
    card_space_id,
    card_target,
    card_track_id,
    extract_text,
    media_note,
    missing_fields,
    open_payload,
    parse_callback,
    parse_frame,
    peer_key,
    redact,
    split_chunks,
    strip_at,
    webhook_body,
    webhook_refused,
)
from oacp.channels.store import DingTalkConfig, DingTalkStore, path_for
from oacp.errors import PanelError
from oacp.sessions import DONE, WORKING

CARD_URL = "https://agent.example.com/.well-known/agent-card.json"


def register(client, fetcher, *, name: str = "Geo Agent") -> dict:
    """Register an agent served by the fake fetcher and return its record."""
    fetcher.cards[CARD_URL] = make_card(name=name, url=CARD_URL)
    return client.post("/v1/agents", json={"url": CARD_URL}).json()


# ------------------------------------------------------------------ the frames


def test_a_frame_says_exactly_one_thing() -> None:
    assert parse_frame({"type": "CALLBACK", "headers": {"topic": BOT_TOPIC}}) == "ack"
    assert parse_frame({"type": "CALLBACK", "headers": {"topic": "/v1.0/other"}}) == "ignore"
    assert parse_frame({"type": "SYSTEM", "headers": {"topic": "disconnect"}}) == "disconnect"
    assert parse_frame({"type": "SYSTEM", "headers": {"topic": "ping"}}) == "ack"
    assert parse_frame({"type": "EVENT"}) == "ignore"


def test_the_ack_carries_back_the_ids_it_was_given() -> None:
    payload = ack_payload("m_1", BOT_TOPIC)
    assert payload["code"] == 200
    assert payload["headers"]["messageId"] == "m_1"
    assert payload["headers"]["topic"] == BOT_TOPIC
    # No id, no header: an ack that names an empty message would be worse than
    # one that names none.
    assert ack_payload("", "")["headers"] == {"contentType": "application/json"}


def test_the_endpoint_request_asks_for_the_one_topic() -> None:
    payload = open_payload("ding-id", "ding-secret", ua="oacp/test", with_ip=False)
    assert payload["clientId"] == "ding-id"
    assert payload["clientSecret"] == "ding-secret"
    assert payload["subscriptions"] == [{"type": "CALLBACK", "topic": BOT_TOPIC}]
    assert payload["ua"] == "oacp/test"
    assert "localIp" not in payload


# -------------------------------------------------------------- incoming words


def test_every_message_type_becomes_text() -> None:
    assert extract_text({"msgtype": "text", "text": {"content": " hi "}}) == "hi"
    assert extract_text({"msgtype": "picture"}) == "[图片]"
    assert extract_text({"msgtype": "video"}) == "[视频]"
    assert extract_text({"msgtype": "file", "content": {"fileName": "a.pdf"}}) == "[文件] a.pdf"
    # Voice carries its own transcript; a message with words is not "[语音]".
    assert extract_text({"msgtype": "audio", "content": {"recognition": "你好"}}) == "你好"
    assert extract_text({"msgtype": "audio", "content": {}}) == "[语音]"
    rich = {
        "msgtype": "richtext",
        "content": {"richText": [{"text": "看这个"}, {"downloadCode": "c1", "type": "picture"}]},
    }
    assert extract_text(rich) == "看这个[图片]"


def test_the_mention_prefix_is_stripped_even_when_repeated() -> None:
    assert strip_at("@小助理 @小助理 你好") == "你好"
    assert strip_at("没有前缀") == "没有前缀"


def test_a_group_message_without_a_mention_is_ignored() -> None:
    data = {
        "conversationType": "2",
        "msgtype": "text",
        "text": {"content": "@小助理 你好"},
        "conversationId": "c_1",
    }
    # `isInAtList` is the only reliable signal; a missing field means "not to us".
    assert parse_callback(data) is None
    data["isInAtList"] = True
    message = parse_callback(data)
    assert message is not None
    assert message["text"] == "你好"
    assert message["kind"] == "room"
    assert message["peer_id"] == "c_1"


def test_a_direct_message_needs_no_mention_and_keeps_its_reply_address() -> None:
    data = {
        "conversationType": "1",
        "msgtype": "text",
        "text": {"content": "你好"},
        "conversationId": "c_2",
        "senderStaffId": "u_1",
        "senderNick": "张三",
        "sessionWebhook": "https://hook.example/abc",
    }
    message = parse_callback(data)
    assert message is not None
    assert message["kind"] == "user"
    assert message["display"] == "张三"
    assert message["reply_token"] == "https://hook.example/abc"


def test_an_empty_message_is_not_a_turn() -> None:
    assert parse_callback({"conversationType": "1", "msgtype": "text", "text": {"content": "  "}}) is None
    assert parse_callback({"conversationType": "1", "msgtype": "unknown"}) is None


def test_a_reply_is_a_plain_text_body() -> None:
    assert webhook_body("hi") == {"msgtype": "text", "text": {"content": "hi"}}


# ------------------------------------------------------------------- the answer


def test_the_answer_is_the_agents_last_word() -> None:
    session = {
        "messages": [
            {"role": "user", "text": "q"},
            {"role": "agent", "text": "a1"},
            {"role": "agent", "text": "a2"},
        ]
    }
    assert answer_of(session) == "a2"
    assert answer_of({"messages": [{"role": "user", "text": "q"}]}) == ""
    assert answer_of({"messages": [{"role": "error", "text": "boom"}]}) == "boom"


def test_a_running_turn_does_not_repeat_the_previous_answer() -> None:
    # A turn that is still running appends no agent message, so a scan over the
    # whole transcript would find the *previous* answer and send it as this one's.
    session = {
        "state": "working",
        "messages": [
            {"role": "user", "text": "q1"},
            {"role": "agent", "text": "a1"},
            {"role": "user", "text": "q2"},
        ],
    }
    assert answer_of(session) == ""


def test_a_verdict_the_panel_wrote_is_spelled_out() -> None:
    # The browser localizes these codes; DingTalk has no browser, so the few a
    # person can meet are said here instead of showing a code at them.
    text = answer_of({"messages": [{"role": "error", "text": "", "code": "msg.cancelled_locally"}]})
    assert "停止" in text
    assert "msg." not in text


def test_a_long_answer_is_split_without_losing_anything() -> None:
    text = "\n".join(f"line {index}" for index in range(2000))
    chunks = split_chunks(text, size=4000)
    assert len(chunks) > 1
    assert all(0 < len(chunk) <= 4000 for chunk in chunks)
    assert "".join(chunks).replace("\n", "") == text.replace("\n", "")
    assert split_chunks("") == []
    assert split_chunks("short") == ["short"]


def test_a_peer_is_always_tied_to_one_agent() -> None:
    # The same person talking to two agents is two conversations, which is what
    # makes `/use` need no invalidation.
    assert peer_key("c_1", "a_1") != peer_key("c_1", "a_2")


def test_missing_fields_are_named() -> None:
    assert missing_fields(DingTalkConfig()) == "clientId, clientSecret, agentId"
    assert missing_fields(DingTalkConfig(client_id="i", client_secret="s")) == "agentId"
    assert missing_fields(DingTalkConfig(client_id="i", client_secret="s", agent_id="a")) == ""


class _PagedRegistry:
    """Pages like the real registry: a hundred at a time, with an opaque cursor."""

    def __init__(self, agents: list[dict]) -> None:
        self.agents = agents
        self.cursors: list[str | None] = []

    def list_agents(self, *, limit: int = 100, cursor: str | None = None, full: bool = False) -> dict:
        self.cursors.append(cursor)
        start = int(cursor or 0)
        page = self.agents[start : start + limit]
        following = start + limit
        return {"items": page, "nextCursor": str(following) if following < len(self.agents) else None}


def test_list_sees_every_page_not_just_the_first(tmp_path) -> None:
    # `/list` that stopped at the first page would say "没找到" about an agent the
    # person can see in the browser.
    from oacp.channels.dingtalk import DingTalkChannel

    agents = [{"id": f"a_{index}", "name": f"Agent {index}"} for index in range(150)]
    registry = _PagedRegistry(agents)
    channel = DingTalkChannel(DingTalkStore(tmp_path / "dingtalk.json"), registry, None)
    assert len(channel._agents()) == 150
    assert registry.cursors == [None, "100"]


def test_both_extras_pin_the_same_websockets() -> None:
    # `agent` 与 `dingtalk` 都靠 websockets；两份约束在下次升版时可能只改一处，
    # 留下「装了 dingtalk 却拿到旧客户端」的组合。让它俩必须是同一条。
    import pathlib
    import tomllib

    root = pathlib.Path(__file__).resolve().parents[1]
    extras = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "optional-dependencies"
    ]
    pinned = {name: [spec for spec in deps if spec.startswith("websockets")] for name, deps in extras.items()}
    assert pinned["agent"] and pinned["agent"] == pinned["dingtalk"]


def test_the_websocket_client_is_reported_not_assumed() -> None:
    # `websockets` is an optional extra: the settings page has to know whether it
    # is there rather than discovering it at connect time.
    assert isinstance(available(), bool)


# ------------------------------------------------------------------- commands


def test_only_known_commands_are_intercepted() -> None:
    assert commands.parse("/list")["name"] == "list"
    assert commands.parse("/use 2")["arg"] == "2"
    assert commands.parse("／USE 名字")["name"] == "use"
    assert commands.parse("/use@小助理 名字")["arg"] == "名字"
    # A full-width space is what a Chinese IME types right after the verb; it has
    # to count as the separator, not as part of the verb.
    assert commands.parse("/use\u3000名字") == {"name": "use", "arg": "名字"}
    assert commands.parse("／list\u3000")["name"] == "list"
    # A path is a question, not a command. Swallowing it would leave the person
    # unable to tell a typo from a dead bot.
    assert commands.parse("/usr/local/lib 里那个是什么") is None
    assert commands.parse("你好 /list") is None
    assert commands.parse("/") is None
    assert commands.parse("") is None


AGENTS = [{"id": "a_1", "name": "Geo"}, {"id": "a_2", "name": "Weather"}]


def test_use_resolves_by_index_id_and_name() -> None:
    assert commands.resolve(AGENTS, "2") == ("a_2", "")
    assert commands.resolve(AGENTS, "a_1") == ("a_1", "")
    assert commands.resolve(AGENTS, "geo") == ("a_1", "")
    assert commands.resolve(AGENTS, "Weather") == ("a_2", "")


def test_use_does_not_crash_on_digits_int_rejects() -> None:
    # `"²".isdigit()` is True while `int("²")` raises: a typo has to read as
    # "没找到", not as "这边出错了：invalid literal for int()".
    agent_id, problem = commands.resolve(AGENTS, "\u00b2")
    assert agent_id == ""
    assert "没找到" in problem


def test_use_refuses_what_it_cannot_resolve() -> None:
    agent_id, problem = commands.resolve(AGENTS, "99")
    assert agent_id == ""
    assert "没有第 99 个" in problem
    agent_id, problem = commands.resolve(AGENTS, "nope")
    assert agent_id == ""
    assert "没找到" in problem
    agent_id, problem = commands.resolve(AGENTS, "")
    assert agent_id == ""
    assert "/use" in problem


def test_an_ambiguous_name_is_refused_with_the_candidates() -> None:
    agents = [{"id": "a_1", "name": "Geo One"}, {"id": "a_2", "name": "Geo Two"}]
    agent_id, problem = commands.resolve(agents, "Geo")
    assert agent_id == ""
    assert "Geo One" in problem and "Geo Two" in problem


def test_list_marks_the_current_agent() -> None:
    text = commands.list_text(AGENTS, "a_2")
    assert "当前：Weather" in text
    assert "1. Geo" in text
    assert "2. Weather（当前）" in text
    assert "/use" in text


def test_list_says_so_when_there_is_nothing_to_list() -> None:
    assert "还没有智能体" in commands.list_text([], "")
    assert "已不在面板里" in commands.list_text(AGENTS, "a_gone")


# ---------------------------------------------------------------------- store


def test_settings_round_trip_and_the_secret_never_leaves(tmp_path) -> None:
    store = DingTalkStore(tmp_path / "dingtalk.json")
    store.update(client_id="ding-id", client_secret="ding-secret", agent_id="a_1", enabled=True)

    reloaded = DingTalkStore(tmp_path / "dingtalk.json").get()
    assert reloaded.client_secret == "ding-secret"
    view = reloaded.view()
    assert "clientSecret" not in view
    assert view["hasSecret"] is True
    assert view["clientId"] == "ding-id"


def test_a_corrupt_file_starts_unset_instead_of_crashing(tmp_path) -> None:
    path = tmp_path / "dingtalk.json"
    path.write_text("{nope", encoding="utf-8")
    config = DingTalkStore(path).get()
    assert config.ready is False
    assert config.peers == {}


def test_a_write_leaves_nothing_but_the_file(tmp_path) -> None:
    store = DingTalkStore(tmp_path / "dingtalk.json")
    store.update(client_id="i", client_secret="s")
    assert [item.name for item in tmp_path.iterdir()] == ["dingtalk.json"]


def test_changing_the_settings_keeps_the_recorded_conversations(tmp_path) -> None:
    # `set_peer` runs on the worker thread at the end of every turn, while the
    # settings page and `/use` write the operator fields. A whole-snapshot write
    # would drop a mapping that landed in between, and that peer would open a
    # fresh conversation next time.
    store = DingTalkStore(tmp_path / "dingtalk.json")
    store.set_peer("a_1|c_1", "s_1")
    store.update(agent_id="a_2")
    assert store.get().peers == {"a_1|c_1": "s_1"}
    assert store.get().agent_id == "a_2"


def test_an_unknown_setting_is_refused(tmp_path) -> None:
    store = DingTalkStore(tmp_path / "dingtalk.json")
    with pytest.raises(AttributeError):
        store.update(peers={"a|c": "s"})


def test_the_peer_map_is_bounded(tmp_path, monkeypatch) -> None:
    import oacp.channels.store as storemod

    monkeypatch.setattr(storemod, "MAX_PEERS", 2)
    store = DingTalkStore(tmp_path / "dingtalk.json")
    for index in range(3):
        store.set_peer(f"k{index}", f"s{index}")
    # Oldest goes first: a bot in a busy group must not grow the file forever.
    assert store.get().peers == {"k1": "s1", "k2": "s2"}


def test_the_settings_file_sits_beside_the_database(tmp_path) -> None:
    assert path_for(str(tmp_path / "oacp.db")).parent == tmp_path
    assert path_for(str(tmp_path / "oacp.db")).name == "dingtalk.json"


# ------------------------------------------------------------------ the panel API


@pytest.fixture()
def offline(app):
    """Keep the channel from opening a real socket during a settings test."""
    app.state.dingtalk.apply = lambda config=None: None
    return app


def test_the_channel_starts_switched_off(client) -> None:
    body = client.get("/api/panel/dingtalk").json()
    assert body["settings"] == {
        "clientId": "",
        "agentId": "",
        "enabled": False,
        "cardMode": False,
        "cardTemplateId": "",
        "hasSecret": False,
    }
    assert body["status"]["state"] == "off"


def test_saving_masks_the_secret_and_keeps_it_when_left_blank(client, offline, fetcher) -> None:
    agent = register(client, fetcher)
    first = client.put(
        "/api/panel/dingtalk",
        json={
            "clientId": "ding-id",
            "clientSecret": "ding-secret",
            "agentId": agent["id"],
            "enabled": True,
            "cardMode": False,
            "cardTemplateId": "",
        },
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["settings"]["hasSecret"] is True
    assert "dingSecret" not in str(body) and "ding-secret" not in str(body)
    assert body["available"] == available()

    # A form showing "saved" hands back an empty secret; that must mean "keep".
    second = client.put(
        "/api/panel/dingtalk",
        json={
            "clientId": "ding-id",
            "clientSecret": "",
            "agentId": agent["id"],
            "enabled": True,
            "cardMode": False,
            "cardTemplateId": "",
        },
    )
    assert second.status_code == 200, second.text
    assert offline.state.dingtalk_store.get().client_secret == "ding-secret"


def test_saving_is_applying(client, offline, fetcher) -> None:
    seen: list[DingTalkConfig] = []
    offline.state.dingtalk.apply = lambda config=None: seen.append(config)
    agent = register(client, fetcher)

    client.put(
        "/api/panel/dingtalk",
        json={
            "clientId": "i",
            "clientSecret": "s",
            "agentId": agent["id"],
            "enabled": True,
            "cardMode": False,
            "cardTemplateId": "",
        },
    )
    assert len(seen) == 1
    assert seen[0].enabled is True
    assert seen[0].agent_id == agent["id"]


def test_enabling_without_credentials_names_what_is_missing(client, offline, fetcher) -> None:
    agent = register(client, fetcher)
    response = client.put(
        "/api/panel/dingtalk",
        json={
            "clientId": "",
            "clientSecret": "",
            "agentId": agent["id"],
            "enabled": True,
            "cardMode": False,
            "cardTemplateId": "",
        },
    )
    assert response.status_code == 400
    payload = response.json()
    assert payload["code"] == "dingtalk_incomplete"
    assert "clientId" in payload["detail"] and "clientSecret" in payload["detail"]


def test_an_agent_that_is_not_here_is_refused(client, offline) -> None:
    response = client.put(
        "/api/panel/dingtalk",
        json={
            "clientId": "i",
            "clientSecret": "s",
            "agentId": "a_missing",
            "enabled": False,
            "cardMode": False,
            "cardTemplateId": "",
        },
    )
    assert response.status_code == 404
    assert response.json()["code"] == "agent_not_found"


# --------------------------------------------------------------------- cards


class _Answer:
    """One HTTP answer, as much of it as the channel reads."""

    def __init__(self, status: int = 200, text: str = '{"success": true}') -> None:
        self.status_code = status
        self.text = text

    def json(self):
        return json.loads(self.text)

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _StubHTTP:
    """A stand-in for ``httpx`` that records every call and answers like the platform.

    The channel only ever makes three kinds of call (a token, a delivery, a
    finish), so the stub keys off the URL: the tests can then say what the
    *platform* does instead of what the code does.
    """

    def __init__(self, deliver=None, finish=None) -> None:
        self.calls: list[tuple[str, str, dict, dict]] = []
        self._deliver = deliver or (lambda url, payload: _Answer())
        self._finish = finish or (lambda url, payload: _Answer())

    def post(self, url, json=None, headers=None, timeout=None):  # noqa: A002 - httpx's name
        from oacp.channels.dingtalk import CARD_API

        self.calls.append(("POST", url, json or {}, headers or {}))
        if url == OAUTH_TOKEN_API:
            return _Answer(text='{"accessToken": "tok-1", "expireIn": 7200}')
        if url == CARD_API:
            return self._deliver(url, json or {})
        # Everything else is the reply webhook: accepted, unless a test says not.
        return _Answer(text='{"errcode": 0}')

    def put(self, url, json=None, headers=None, timeout=None):  # noqa: A002 - httpx's name
        self.calls.append(("PUT", url, json or {}, headers or {}))
        return self._finish(url, json or {})

    def card_calls(self) -> list[tuple[str, str, dict, dict]]:
        """Only the two card APIs — the token and the webhook are not cards."""
        from oacp.channels.dingtalk import CARD_API, CARD_STREAM_API

        return [call for call in self.calls if call[1] in (CARD_API, CARD_STREAM_API)]


def _channel_with_cards(
    tmp_path, *, mode: bool = True, template: str = "tpl-1", confirmed: bool = True
):
    """A channel plus the one generation that owns these credentials.

    ``confirmed`` models the only way this channel ever learns that a template is
    an AI card: it finished one. Until then the "处理中…" card is not posted at
    all, because a template that turns out to be ordinary would keep that text
    forever (see ``_progress``).
    """
    from oacp.channels.dingtalk import DingTalkChannel, _Generation

    store = DingTalkStore(tmp_path / "dingtalk.json")
    store.update(
        client_id="ding-id",
        client_secret="ding-secret",
        agent_id="a_1",
        enabled=True,
        card_mode=mode,
        card_template_id=template,
    )
    channel = DingTalkChannel(store, None, None)
    if confirmed and template:
        channel._confirm_streaming(template)
    gen = _Generation(
        stop=threading.Event(),
        busy=threading.Event(),
        work=queue.Queue(),
        commands=queue.Queue(),
        config=store.get(),
    )
    return channel, gen


def _room_message() -> dict:
    return {
        "text": "你好",
        "kind": "room",
        "peer_id": "cid-1",
        "user_id": "u-1",
        "display": "研发群",
        "msg_id": "m-1",
        "reply_token": "https://hook.example/reply",
    }


def test_a_card_goes_to_the_room_or_to_the_person() -> None:
    assert card_space_id("room", "cid-1", "u-1") == "dtv1.card//IM_GROUP.cid-1"
    assert card_space_id("user", "cid-1", "u-1") == "dtv1.card//IM_ROBOT.u-1"
    # Nothing to deliver to: empty, never a body the platform can only refuse.
    assert card_space_id("room", "", "u-1") == ""
    assert card_space_id("user", "cid-1", "") == ""
    group, space = card_target({"kind": "room", "peer_id": "cid-1"})
    assert group is True and space == "dtv1.card//IM_GROUP.cid-1"
    group, space = card_target({"kind": "user", "peer_id": "u-1", "user_id": "u-1"})
    assert group is False and space == "dtv1.card//IM_ROBOT.u-1"


def test_a_card_name_is_never_reused() -> None:
    # Two cards with one id would make the second overwrite the first.
    assert card_track_id(1700000000000, "aaaa") != card_track_id(1700000000000, "bbbb")
    assert card_track_id(1700000000000, "aaaa").startswith("oacp1700000000000")


def test_a_card_body_binds_the_answer_to_the_template_variable() -> None:
    body = card_body(
        "你好",
        template_id="tpl",
        track_id="t1",
        space_id="dtv1.card//IM_GROUP.c",
        robot_code="dingbot1",
        group=True,
    )
    assert body["cardTemplateId"] == "tpl"
    assert body["outTrackId"] == "t1"
    assert body["openSpaceId"] == "dtv1.card//IM_GROUP.c"
    assert body["cardData"]["cardParamMap"][CARD_KEY] == "你好"
    # Adaptive width: an answer is prose of unknown length.
    assert json.loads(body["cardData"]["cardParamMap"]["config"]) == {"autoLayout": True}
    # Both space models, so a card can be forwarded; one deliver model, exactly.
    assert body["imGroupOpenSpaceModel"] == {"supportForward": True}
    assert body["imRobotOpenSpaceModel"] == {"supportForward": True}
    assert body["imGroupOpenDeliverModel"] == {"robotCode": "dingbot1"}
    assert "imRobotOpenDeliverModel" not in body

    direct = card_body(
        "x",
        template_id="tpl",
        track_id="t2",
        space_id="dtv1.card//IM_ROBOT.u",
        robot_code="dingbot1",
        group=False,
    )
    assert direct["imRobotOpenDeliverModel"] == {"robotCode": "dingbot1"}
    assert "imGroupOpenDeliverModel" not in direct


def test_an_empty_template_is_not_papered_over() -> None:
    # The caller refuses first: inventing an id here would fail later and silently.
    body = card_body("x", template_id="", track_id="t", space_id="s", robot_code="r", group=False)
    assert body["cardTemplateId"] == ""


def test_finishing_a_card_is_full_and_final() -> None:
    body = card_finalize_body("答案", track_id="t1", guid="g1")
    assert body == {
        "outTrackId": "t1",
        "guid": "g1",
        "key": CARD_KEY,
        "content": "答案",
        "isFull": True,
        "isFinalize": True,
    }
    # "Over, and it did not work" is the only case that carries the error bit.
    failed = card_finalize_body("（这一轮没有回来）", track_id="t1", guid="g2", error=True)
    assert failed["isFinalize"] is True and failed["isError"] is True


def test_a_200_that_says_success_false_is_a_failure() -> None:
    assert card_refused('{"success": false}')
    assert not card_refused('{"success": true}')
    # Unparsable means the status code decides — a success is never turned into a
    # failure by a shape we merely do not read.
    assert not card_refused("not json")
    assert not card_refused("")


def test_the_working_card_is_the_card_the_answer_finishes(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    channel, gen = _channel_with_cards(tmp_path)
    message = _room_message()

    channel._progress(gen, message)
    track = message["card_track"]
    assert track

    assert channel._reply(gen, message, "答案") is True

    calls = stub.card_calls()
    assert [call[0] for call in calls] == ["POST", "PUT"]
    deliver, finish = calls
    assert deliver[2]["cardData"]["cardParamMap"][CARD_KEY] == CARD_PENDING
    # The same card: one id, delivered and then finished.
    assert deliver[2]["outTrackId"] == finish[2]["outTrackId"] == track
    assert finish[2]["content"] == "答案"
    assert finish[2]["isFinalize"] is True and "isError" not in finish[2]
    # Both calls carry the token that was bought once, with this generation's key.
    assert {call[3]["x-acs-dingtalk-access-token"] for call in calls} == {"tok-1"}
    token_calls = [call for call in stub.calls if call[1] == OAUTH_TOKEN_API]
    assert len(token_calls) == 1
    assert token_calls[0][2] == {"appKey": "ding-id", "appSecret": "ding-secret"}
    # The track belonged to that card and does not outlive it.
    assert "card_track" not in message


def test_a_card_that_cannot_be_delivered_falls_back_to_text(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP(deliver=lambda url, payload: _Answer(status=500, text="boom"))
    monkeypatch.setattr(module, "httpx", stub)
    channel, gen = _channel_with_cards(tmp_path)
    message = _room_message()

    assert channel._reply(gen, message, "答案") is True

    webhook = [call for call in stub.calls if call[1] == "https://hook.example/reply"]
    assert len(webhook) == 1
    sent = webhook[0][2]["text"]["content"]
    assert "答案" in sent
    # The reason is said out loud: a silently plain reply would make "用卡片回复"
    # a setting nobody can tell is broken.
    assert "改用了文字" in sent


def test_a_template_the_platform_will_not_stream_is_delivered_once(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP(finish=lambda url, payload: _Answer(status=400, text='{"success": false}'))
    monkeypatch.setattr(module, "httpx", stub)
    channel, gen = _channel_with_cards(tmp_path)
    message = _room_message()

    # An ordinary (non-AI) template: the card went in as its final state, so the
    # answer *is* visible and must not be repeated as text.
    assert channel._reply(gen, message, "答案") is True
    assert channel._streams("tpl-1") is False
    assert not [call for call in stub.calls if call[1] == "https://hook.example/reply"]

    # From now on no "处理中…" card: nothing would finish it, so it would spin.
    channel._progress(gen, message)
    assert "card_track" not in message


def test_a_turn_without_an_answer_ends_the_card_in_its_error_state(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    channel, gen = _channel_with_cards(tmp_path)
    message = _room_message()

    channel._progress(gen, message)
    assert channel._reply(gen, message, "（这一轮没有回答）", error=True) is True

    finish = [call for call in stub.calls if call[0] == "PUT"][0]
    assert finish[2]["isError"] is True
    assert finish[2]["content"] == "（这一轮没有回答）"


def test_without_card_mode_the_reply_is_plain_text(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    channel, gen = _channel_with_cards(tmp_path, mode=False)
    message = _room_message()

    channel._progress(gen, message)
    assert "card_track" not in message
    assert channel._reply(gen, message, "答案") is True
    # One call, and it is the webhook: no token, no card.
    assert [call[1] for call in stub.calls] == ["https://hook.example/reply"]


def test_a_card_without_a_conversation_is_refused_before_it_is_sent(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    channel, gen = _channel_with_cards(tmp_path, template="")
    message = _room_message()

    ok, info = channel._deliver_card(gen, message, "x", "tok-1")
    assert ok is False and "模版" in info["error"]
    assert stub.calls == []

    channel2, gen2 = _channel_with_cards(tmp_path / "second", template="tpl-2")
    ok, info = channel2._deliver_card(gen2, {"kind": "room", "peer_id": ""}, "x", "tok-1")
    assert ok is False and "会话" in info["error"]
    assert stub.calls == []


# ------------------------------------------------------------------ card settings


def test_card_settings_are_stored_and_readable(tmp_path) -> None:
    store = DingTalkStore(tmp_path / "dingtalk.json")
    store.update(card_mode=True, card_template_id="tpl-9")
    again = DingTalkStore(tmp_path / "dingtalk.json").get()
    assert again.card_mode is True and again.card_template_id == "tpl-9"
    assert again.view()["cardMode"] is True
    assert again.view()["cardTemplateId"] == "tpl-9"


def test_card_mode_needs_a_template(client, offline, fetcher) -> None:
    agent = register(client, fetcher)
    base = {
        "clientId": "i",
        "clientSecret": "s",
        "agentId": agent["id"],
        "enabled": True,
        "cardMode": True,
    }
    refused = client.put("/api/panel/dingtalk", json={**base, "cardTemplateId": ""})
    assert refused.status_code == 400
    assert refused.json()["code"] == "dingtalk_card_no_template"
    # Nothing was stored: a refused save must not leave a half-configured channel.
    assert offline.state.dingtalk_store.get().card_mode is False

    ok = client.put("/api/panel/dingtalk", json={**base, "cardTemplateId": " tpl-9 "})
    assert ok.status_code == 200
    settings = ok.json()["settings"]
    assert settings["cardMode"] is True and settings["cardTemplateId"] == "tpl-9"
    stored = offline.state.dingtalk_store.get()
    assert stored.card_mode is True and stored.card_template_id == "tpl-9"


def test_an_unproven_template_gets_no_working_card(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    channel, gen = _channel_with_cards(tmp_path, confirmed=False)
    message = _room_message()

    # Nobody can tell from a template id whether it is an AI card, and a card that
    # is delivered as its final state would keep "处理中…" forever. So the first
    # reply arrives as a card that already carries the answer.
    channel._progress(gen, message)
    assert "card_track" not in message
    assert stub.calls == []

    assert channel._reply(gen, message, "答案") is True
    assert channel._confirmed("tpl-1") is True
    deliver, finish = stub.card_calls()
    assert deliver[2]["cardData"]["cardParamMap"][CARD_KEY] == "答案"
    assert finish[2]["content"] == "答案" and finish[2]["isFinalize"] is True

    # Now it is proven, so the *next* message gets the working state too.
    following = _room_message()
    channel._progress(gen, following)
    assert following["card_track"]


def test_a_fallback_never_repeats_a_chunk_a_card_already_showed(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    delivered = {"count": 0}

    def deliver(url, payload):
        delivered["count"] += 1
        # The first card goes out; the second is refused.
        return _Answer() if delivered["count"] == 1 else _Answer(status=500, text="boom")

    stub = _StubHTTP(deliver=deliver)
    monkeypatch.setattr(module, "httpx", stub)
    channel, gen = _channel_with_cards(tmp_path)
    message = _room_message()

    answer = "a" * 4500  # two chunks: 4000 shown in the first card, 500 left over
    assert channel._reply(gen, message, answer) is True

    webhook = [call for call in stub.calls if call[1] == "https://hook.example/reply"]
    assert len(webhook) == 1
    sent = webhook[0][2]["text"]["content"]
    assert "改用了文字" in sent
    # Only the 500 characters no card showed. A character-count slice would have
    # re-emitted text that was already on the person's screen.
    assert sent.count("a") == 500


def test_a_failed_turn_is_an_error_card_even_when_it_is_the_first(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    # Unproven template: the answer arrives with the delivery, so this is the
    # finish frame of a freshly delivered card — the `error` bit must reach it too.
    channel, gen = _channel_with_cards(tmp_path, confirmed=False)
    message = _room_message()

    assert channel._reply(gen, message, "（这一轮没有回答）", error=True) is True
    finish = [call for call in stub.calls if call[0] == "PUT"][0]
    assert finish[2]["isError"] is True


def test_a_card_that_cannot_be_finished_is_closed_once_more(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP(finish=lambda url, payload: _Answer(status=502, text="bad gateway"))
    monkeypatch.setattr(module, "httpx", stub)
    channel, gen = _channel_with_cards(tmp_path)
    message = _room_message()

    channel._progress(gen, message)
    assert channel._reply(gen, message, "答案") is True

    # Two finishes: the answer that failed, then a best effort to stop the card
    # from turning forever. 5xx is not evidence about the template, so the card
    # is retried rather than reclassified.
    puts = [call for call in stub.calls if call[0] == "PUT"]
    assert len(puts) == 2
    assert puts[1][2]["isError"] is True
    assert channel._streams("tpl-1") is True
    # The words still reached the person, as text.
    assert [call for call in stub.calls if call[1] == "https://hook.example/reply"]


def test_a_files_only_answer_is_an_answer(tmp_path) -> None:
    # `sessions` lets an agent answer with pictures or files and no words: calling
    # that "no answer" would report a failure on a turn that did answer. The
    # sentence no longer points at the panel — it names the files, and the channel
    # then actually sends them (`_send_files`), which is the whole point.
    session = {
        "messages": [
            {"role": "user", "text": "画一张图"},
            {
                "role": "agent",
                "text": "",
                "attachments": [{"id": 1, "mime": "image/png", "name": "a.png"}],
            },
        ]
    }
    # No words this person can read: whether the files reach the chat is decided
    # later, by `_answer`, which is the only place that knows the platform.
    assert answer_of(session) == ""
    files, refused = answer_files(session)
    assert [item["id"] for item in files] == [1] and refused == []
    note = media_note(files, refused)
    assert "1 张图片" in note and "面板" not in note


def test_the_two_kinds_of_missing_agent_are_spelled_out() -> None:
    for code in ("msg.agent_gone", "msg.agent_retired"):
        session = {"messages": [{"role": "user", "text": "q"}, {"role": "error", "text": "", "code": code}]}
        answer = answer_of(session)
        assert code not in answer and "智能体" in answer


def test_a_corrupt_settings_file_with_bad_bytes_does_not_stop_the_panel(tmp_path) -> None:
    path = tmp_path / "dingtalk.json"
    # Not UTF-8: a `UnicodeDecodeError` is a `ValueError`, not an `OSError`, and the
    # store is built outside the lifespan's try block — so this used to abort boot.
    path.write_bytes(b'{"clientId": "\xff\xfe"}')
    config = DingTalkStore(path).get()
    assert config.client_id == "" and config.enabled is False


def test_a_bad_connection_answer_does_not_echo_its_payload(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    # The payload carries the Stream ticket and this message reaches the settings
    # page through `status.detail`; a partial answer must not publish it.
    stub = _StubHTTP(deliver=lambda url, payload: _Answer(text='{"endpoint": "wss://x"}'))
    monkeypatch.setattr(module, "httpx", stub)
    channel, gen = _channel_with_cards(tmp_path)

    with pytest.raises(RuntimeError) as raised:
        channel._open(gen.config)
    message = str(raised.value)
    # The reason may *name* what is missing; it must not quote what came back.
    assert "wss://x" not in message
    assert "{" not in message


def test_a_message_waits_for_the_commands_that_came_before_it(tmp_path) -> None:
    from oacp.channels import dingtalk as module

    channel, gen = _channel_with_cards(tmp_path)
    with gen.command_lock:
        gen.dispatched = 1  # one `/use` was queued before this message
    started = time.monotonic()

    def finish_the_command() -> None:
        time.sleep(0.12)
        channel._applied(gen, 1)

    worker = threading.Thread(target=finish_the_command)
    worker.start()
    channel._wait_for_commands(gen, 1)
    worker.join()
    # It returned *after* the command landed, not before it.
    assert time.monotonic() - started >= 0.1


def test_a_hung_command_does_not_swallow_the_message(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    channel, gen = _channel_with_cards(tmp_path)
    monkeypatch.setattr(module, "COMMAND_WAIT", 0.1)
    started = time.monotonic()
    channel._wait_for_commands(gen, 3)  # nothing will ever apply them
    assert time.monotonic() - started < 1.0


def test_a_pending_card_is_closed_even_when_the_template_turns_out_plain(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP(finish=lambda url, payload: _Answer(status=400, text='{"success": false}'))
    monkeypatch.setattr(module, "httpx", stub)
    channel, gen = _channel_with_cards(tmp_path)
    message = _room_message()

    channel._progress(gen, message)
    assert channel._reply(gen, message, "答案") is True

    # The card went out saying "处理中…": a template that turns out to be plain
    # shows exactly that as its final state, so it still needs closing.
    puts = [call for call in stub.calls if call[0] == "PUT"]
    assert len(puts) == 2
    assert puts[1][2]["isError"] is True
    assert channel._streams("tpl-1") is False


def test_a_channel_that_cannot_restart_does_not_look_like_a_failed_save(client, offline, fetcher) -> None:
    def boom(config=None):
        raise RuntimeError("no threads today")

    offline.state.dingtalk.apply = boom
    agent = register(client, fetcher)
    response = client.put(
        "/api/panel/dingtalk",
        json={
            "clientId": "i",
            "clientSecret": "s",
            "agentId": agent["id"],
            "enabled": True,
            "cardMode": False,
            "cardTemplateId": "",
        },
    )
    # The settings are on disk before the channel is restarted, so a restart that
    # failed is not a save that failed — telling the operator otherwise sends them
    # to retype what is already stored.
    assert response.status_code == 200, response.text
    assert offline.state.dingtalk_store.get().client_id == "i"


def _install_websockets(monkeypatch, connect=None):
    """A stand-in for the optional ``websockets`` extra, shaped like `_run` imports it.

    ``ConnectionClosed`` is deliberately a class of its own and **not** a
    ``ConnectionError``: that is what the real client raises once the platform
    hangs up (it descends from ``WebSocketException``), and the channel has to
    catch both shapes.
    """

    class ConnectionClosed(Exception):
        """What ``recv``/``send`` raise after the platform closes the socket."""

    exceptions = types.ModuleType("websockets.exceptions")
    exceptions.ConnectionClosed = ConnectionClosed
    client = types.ModuleType("websockets.sync.client")
    client.connect = connect or (lambda *args, **kwargs: None)
    sync = types.ModuleType("websockets.sync")
    sync.client = client
    root = types.ModuleType("websockets")
    root.exceptions = exceptions
    for name, module in (
        ("websockets", root),
        ("websockets.exceptions", exceptions),
        ("websockets.sync", sync),
        ("websockets.sync.client", client),
    ):
        monkeypatch.setitem(sys.modules, name, module)
    return ConnectionClosed


def test_a_refused_credential_ends_the_generation(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    # `_run` imports the socket client lazily; a stub keeps this test about the
    # generation's lifecycle, not about whether the extra is installed here.
    _install_websockets(monkeypatch)

    channel, gen = _channel_with_cards(tmp_path)

    def refused(config):
        raise module.Denied("HTTP 401: invalidClientId")

    monkeypatch.setattr(channel, "_open", refused)
    channel._run(gen)

    assert channel.status()["state"] == module.DENIED
    # The read thread is the only one that could recover, and it just left: the
    # worker and command threads have to wind down with it.
    assert gen.stop.is_set()


def test_the_settings_form_has_the_card_controls() -> None:
    # The panel is rendered in the browser, so a missing control cannot be caught by
    # a Python test — but "a field with no save body" can: it is the mistake that
    # makes a setting silently reset itself on every save.
    import pathlib

    source = (
        pathlib.Path(__file__).resolve().parents[1] / "src" / "oacp" / "web" / "app.js"
    ).read_text(encoding="utf-8")
    assert 'id="dingtalk-card"' in source
    assert 'id="dingtalk-card-template"' in source
    assert 'cardMode: $("#dingtalk-card").checked' in source
    assert 'cardTemplateId: $("#dingtalk-card-template").value.trim()' in source
    # Three each: the zh dictionary, the en dictionary, and the one place the form
    # uses the key. A missing translation shows an empty label, which is why the
    # count is exact rather than "at least one".
    assert source.count('"settings.dingtalk.card"') == 3
    assert source.count('"settings.dingtalk.cardTemplate"') == 3


def test_a_pending_card_is_closed_when_no_new_token_can_be_bought(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    channel, gen = _channel_with_cards(tmp_path)
    message = _room_message()

    channel._progress(gen, message)  # posts the working card and caches its token
    track = message["card_track"]

    def no_token(gen):
        raise RuntimeError("nope")

    monkeypatch.setattr(channel, "access_token", no_token)
    assert channel._reply(gen, message, "答案") is True

    puts = [call for call in stub.calls if call[0] == "PUT"]
    assert len(puts) == 1
    assert puts[0][2]["outTrackId"] == track
    assert puts[0][2]["isError"] is True
    # The words still arrived, as text.
    assert [call for call in stub.calls if call[1] == "https://hook.example/reply"]


# -------------------------------------------------------------------- waiting
#
# What a person gets while a turn runs. They asked for the answer, not for
# directions to it: the channel used to say "这一条还在处理，到面板里能看到进度和结果"
# after five minutes, which reads as a brush-off and still never delivers the
# answer. So the wait follows the turn's own verdict instead.


class _Clock:
    """A wall clock a test moves: ``sleep`` advances it and nothing really waits."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def time(self) -> float:
        return self.now


def _fake_time(monkeypatch, module) -> _Clock:
    """Make ``waiting`` measurable: a turn of ten minutes costs no test time."""
    clock = _Clock()
    monkeypatch.setattr(
        module,
        "time",
        types.SimpleNamespace(
            monotonic=clock.monotonic, sleep=clock.sleep, time=clock.time
        ),
    )
    return clock


def _snapshot(state: str, text: str = "") -> dict:
    """One conversation snapshot, shaped like what ``sessions.get`` returns."""
    messages = [{"role": "user", "text": "你好"}]
    if text:
        messages.append({"role": "agent", "text": text})
    return {"id": "s-1", "state": state, "messages": messages}


class _Turns:
    """A stand-in for the session service: the turn here has a life of its own.

    ``snapshots`` is what ``sync`` returns, one per call, the last one repeating:
    a turn that is still working is exactly "the same snapshot, forever".
    ``fail`` makes that many ``sync`` calls raise first — a restarted panel.
    """

    def __init__(self, *snapshots: dict, fail: int = 0) -> None:
        self.pending = list(snapshots) or [_snapshot(WORKING)]
        self.fail = fail
        self.syncs = 0

    def create(self, agent_id, text=None, title=None, attachments=None):
        self.sent = getattr(self, "sent", []) + [attachments]
        return self.pending[0]

    def send(self, session_id, text, attachments=None):
        self.sent = getattr(self, "sent", []) + [attachments]
        return self.pending[0]

    def attachment(self, attachment_id):
        return None

    def sync(self, session_id):
        self.syncs += 1
        if self.fail:
            self.fail -= 1
            raise PanelError("panel_offline")
        if len(self.pending) > 1:
            return self.pending.pop(0)
        return self.pending[0]


def _sent(stub) -> list[str]:
    """The words that reached the chat, in order."""
    return [
        call[2]["text"]["content"]
        for call in stub.calls
        if call[1] == "https://hook.example/reply"
    ]


def test_a_long_turn_gets_its_answer_into_the_chat(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    _fake_time(monkeypatch, module)
    channel, gen = _channel_with_cards(tmp_path, mode=False)
    # 300 polls of 2s = 600s, twice the five-minute courtesy timeout that used to
    # hand this person directions instead of the answer they were waiting for.
    channel.sessions = _Turns(
        *([_snapshot(WORKING)] * 300 + [_snapshot(DONE, "迟到的答案")])
    )

    channel._answer(_room_message(), gen)

    assert _sent(stub) == ["迟到的答案"]


def test_a_turn_still_running_past_the_valve_says_so_once(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    monkeypatch.setattr(module, "FOLLOW_SECONDS", 600.0)  # ten minutes
    _fake_time(monkeypatch, module)
    channel, gen = _channel_with_cards(tmp_path, mode=False)
    channel.sessions = _Turns(_snapshot(WORKING))

    channel._answer(_room_message(), gen)

    sent = _sent(stub)
    # One sentence, and it is only sent when the valve opens — not every five
    # minutes, and not the sentence that sent somebody off to the panel.
    assert len(sent) == 1
    assert "10 分钟" in sent[0] and "还没结束" in sent[0]
    assert "到面板里能看到进度和结果" not in sent[0]


def test_the_valve_is_a_day() -> None:
    from oacp.channels import dingtalk as module

    # A person who says "I can wait" is not waiting two hours: the answer is what
    # they asked for, and a turn of a day is still their turn.
    assert module.FOLLOW_SECONDS == 86400.0


def test_a_still_running_turn_is_described_in_hours_not_minutes() -> None:
    from oacp.channels import dingtalk as module

    text = module.long_text()

    # The number in the sentence is read from the valve: "1440 分钟" would be true
    # and unreadable, and a baked-in string would drift from the constant.
    assert "24 小时" in text and "还没结束" in text
    # And it still does not send anybody off to the panel: that sentence is the
    # brush-off this whole path exists to replace.
    assert "到面板" not in text


def test_a_span_uses_the_unit_a_person_would() -> None:
    from oacp.channels import dingtalk as module

    assert module._span(0) == "0 分钟"
    assert module._span(600) == "10 分钟"
    assert module._span(3600) == "1 小时"
    assert module._span(5400) == "1 小时 30 分钟"
    assert module._span(86400) == "24 小时"
    # Two days and up is counted in days: nobody reads that as "48 小时".
    assert module._span(3 * 86400) == "3 天"


def test_polling_slows_down_while_a_turn_runs() -> None:
    from oacp.channels import dingtalk as module

    # A day at two seconds would be 43 200 `GetTask` calls for one answer. The
    # first two minutes stay eager — that is where nearly every turn ends.
    assert module._poll_delay(0) == 2.0
    assert module._poll_delay(119) == 2.0
    assert module._poll_delay(300) == 5.0
    assert module._poll_delay(3600) == 30.0
    assert module._poll_delay(86399) == 30.0


def test_a_later_message_brings_a_live_reply_address(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    _fake_time(monkeypatch, module)
    channel, gen = _channel_with_cards(tmp_path, mode=False)
    channel.sessions = _Turns(_snapshot(DONE, "答案"))
    # Somebody asked again while the turn ran. The address the question arrived on
    # is long expired; the one the newer message carried is alive, and it reaches
    # the same chat.
    gen.fresher["cid-1"] = ("m-2", "https://hook.example/fresh")

    channel._answer(_room_message(), gen)

    urls = [call[1] for call in stub.calls]
    assert "https://hook.example/fresh" in urls
    assert "https://hook.example/reply" not in urls


def test_the_messages_own_address_wins_when_it_is_the_freshest(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    _fake_time(monkeypatch, module)
    channel, gen = _channel_with_cards(tmp_path, mode=False)
    channel.sessions = _Turns(_snapshot(DONE, "答案"))
    # No later message: the record is this very message, so nothing is swapped.
    gen.fresher["cid-1"] = ("m-1", "https://hook.example/reply")

    channel._answer(_room_message(), gen)

    urls = [call[1] for call in stub.calls]
    assert "https://hook.example/reply" in urls


def test_every_inbound_message_records_its_reply_address(tmp_path) -> None:
    from oacp.channels import dingtalk as module

    channel, gen = _channel_with_cards(tmp_path, mode=False)
    older = {**_room_message(), "msg_id": "m-1", "reply_token": "https://hook.example/one"}
    newer = {**_room_message(), "msg_id": "m-2", "reply_token": "https://hook.example/two"}

    channel._remember_address(older, gen)
    channel._remember_address(newer, gen)

    # One address per conversation, and it is the newest one: this is what makes a
    # long wait able to deliver at all.
    assert gen.fresher["cid-1"] == ("m-2", "https://hook.example/two")

def test_a_refreshed_conversation_is_not_the_first_evicted(tmp_path) -> None:
    from oacp.channels import dingtalk as module

    channel, gen = _channel_with_cards(tmp_path, mode=False)

    def note(peer: str, msg: str) -> None:
        channel._remember_address(
            {**_room_message(), "peer_id": peer, "msg_id": msg, "reply_token": f"https://hook.example/{msg}"},
            gen,
        )

    for index in range(module.FRESH_PEERS):
        note(f"p-{index}", f"m-{index}")
    # The oldest peer is the long, active chat: its address keeps being refreshed.
    note("p-0", "m-fresh")
    note("p-new", "m-new")

    # Eviction must take the least recently *used* one, not the first one ever seen —
    # losing p-0 is losing the live address of the conversation being answered.
    assert "p-0" in gen.fresher
    assert "p-1" not in gen.fresher
    assert gen.fresher["p-0"] == ("m-fresh", "https://hook.example/m-fresh")


def test_a_message_without_an_address_records_nothing(tmp_path) -> None:
    from oacp.channels import dingtalk as module

    channel, gen = _channel_with_cards(tmp_path, mode=False)

    channel._remember_address({**_room_message(), "reply_token": ""}, gen)

    # Remembering an empty address would look like "the freshest is nothing" and
    # swap away a working one.
    assert gen.fresher == {}

def test_one_unreachable_sync_does_not_end_a_running_turn(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    _fake_time(monkeypatch, module)
    channel, gen = _channel_with_cards(tmp_path, mode=False)
    channel.sessions = _Turns(_snapshot(WORKING), _snapshot(DONE, "答案"), fail=3)

    channel._answer(_room_message(), gen)

    # A panel that was restarting for one poll did not lose the turn.
    assert _sent(stub) == ["答案"]


def test_a_panel_that_stops_answering_says_the_answer_is_lost(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    _fake_time(monkeypatch, module)
    channel, gen = _channel_with_cards(tmp_path)
    channel.sessions = _Turns(_snapshot(WORKING), fail=module.SYNC_FAILURES)

    channel._answer(_room_message(), gen)

    # The card was delivered, so it has to end in its error state: the answer is
    # unreachable from here, and "处理中" would be a claim that is not true.
    puts = [call for call in stub.calls if call[0] == "PUT"]
    assert len(puts) == 1 and puts[0][2]["isError"] is True
    assert "失去联系" in puts[0][2]["content"]


def test_a_replaced_generation_says_nothing_and_ends_its_card(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    _fake_time(monkeypatch, module)
    channel, gen = _channel_with_cards(tmp_path)
    message = _room_message()
    channel.sessions = _Turns(_snapshot(WORKING))

    def saved_again(session_id):
        gen.stop.set()  # the settings were saved again under this turn
        return _snapshot(WORKING)

    channel.sessions.sync = saved_again
    channel._answer(message, gen)

    # Those credentials are gone: nothing is said with them, not even "still
    # working". The card already in the chat is ended with them while they last.
    assert _sent(stub) == []
    puts = [call for call in stub.calls if call[0] == "PUT"]
    assert len(puts) == 1 and puts[0][2]["isError"] is True


def test_the_still_working_placeholder_is_gone() -> None:
    # The sentence this replaced, guarded at the source: a person told where to
    # look instead of what happened has been brushed off twice over — they still
    # do not have their answer.
    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "oacp"
        / "channels"
        / "dingtalk.py"
    ).read_text(encoding="utf-8")
    assert "到面板里能看到进度和结果" not in source


def test_a_hung_up_socket_is_a_reconnect_not_a_failure(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    channel, gen = _channel_with_cards(tmp_path, mode=False)
    monkeypatch.setattr(
        channel, "_open", lambda config: {"endpoint": "wss://x", "ticket": "t-1"}
    )
    closed = _install_websockets(monkeypatch)

    def hang_up(uri, **kwargs):
        raise closed("no close frame received or sent")

    monkeypatch.setattr(sys.modules["websockets.sync.client"], "connect", hang_up)
    # One failure, then stop: what the status says is the point, not the retries.
    monkeypatch.setattr(gen.stop, "wait", lambda seconds: True)

    channel._run(gen)

    # A rolling deploy closes the socket; that is the channel connecting, not the
    # channel broken. `ConnectionClosed` is not a `ConnectionError`, so a branch
    # that only caught the builtin reported "连不上" for the one case it was for.
    assert channel.status()["state"] == module.CONNECTING


def test_a_dial_that_fails_never_shows_the_ticket(tmp_path, monkeypatch, caplog) -> None:
    from oacp.channels import dingtalk as module

    channel, gen = _channel_with_cards(tmp_path, mode=False)
    monkeypatch.setattr(
        channel, "_open", lambda config: {"endpoint": "wss://x", "ticket": "TICKET+123/="}
    )

    def refuse(uri, **kwargs):
        # What the client actually says: the whole URI, ticket and all.
        raise ValueError(f"{uri} isn't a valid URI")

    _install_websockets(monkeypatch, refuse)
    monkeypatch.setattr(gen.stop, "wait", lambda seconds: True)

    with caplog.at_level("WARNING"):
        channel._run(gen)

    status = channel.status()
    assert status["state"] == module.ERROR
    # The reason survives — it is the actionable half — and the ticket does not:
    # this detail is rendered in the settings page, and the log travels with the
    # database.
    assert "isn't a valid URI" in status["detail"]
    # The dialled URI carries the *percent-encoded* ticket (`quote(ticket, safe="")`),
    # so stripping only the raw one would leave this one in place.
    assert "TICKET%2B123" not in status["detail"] and "TICKET+123" not in status["detail"]
    assert "TICKET%2B123" not in caplog.text and "TICKET+123" not in caplog.text


def test_a_running_turn_has_no_answer_even_with_a_partial_artifact() -> None:
    # `sessions._absorb` folds an interim `artifactText` into the transcript while
    # the turn is still working, so "the last agent line" can be half an answer.
    session = {
        "state": "working",
        "messages": [
            {"role": "user", "text": "q"},
            {"role": "agent", "text": "先给我一分钟……"},
        ],
    }
    assert answer_of(session) == ""


def test_a_half_written_answer_is_not_passed_off_as_the_answer(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    monkeypatch.setattr(module, "FOLLOW_SECONDS", 600.0)
    _fake_time(monkeypatch, module)
    channel, gen = _channel_with_cards(tmp_path, mode=False)
    channel.sessions = _Turns(_snapshot(WORKING, "先给我一分钟……"))

    channel._answer(_room_message(), gen)

    sent = _sent(stub)
    assert len(sent) == 1
    # Not the half-finished artifact: the turn is still running, and saying so is
    # the true thing.
    assert "先给我一分钟" not in sent[0]
    assert "还没结束" in sent[0]


def test_a_ticket_is_redacted_in_the_form_that_travels() -> None:
    ticket = "a+b/c="
    assert redact("wss://x", ticket) == "wss://x"
    # Both spellings: the raw ticket, and the one `quote(ticket, safe="")` makes of
    # it — which is not a substring of the raw one.
    assert redact("wss://x?ticket=a+b/c=", ticket) == "wss://x?ticket=…"
    assert redact("wss://x?ticket=a%2Bb%2Fc%3D", ticket) == "wss://x?ticket=…"
    # Nothing to strip: the text is left exactly as it was.
    assert redact("boom", "") == "boom"


class _Refusing:
    """An HTTP client whose one call the platform refuses."""

    def __init__(self, answer) -> None:
        self.answer = answer

    def post(self, url, json=None, headers=None, timeout=None):  # noqa: A002
        return self.answer


def test_a_refusal_never_echoes_the_credentials(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module
    from oacp.channels.dingtalk import Denied

    # The endpoint this refusal comes from was just sent both credentials, so its
    # body can quote them back — and that body lands in `status.detail`.
    body = '{"code": "invalidClientId", "message": "clientId ding-id / ding-secret"}'
    monkeypatch.setattr(module, "httpx", _Refusing(_Answer(status=401, text=body)))
    channel, gen = _channel_with_cards(tmp_path)

    with pytest.raises(Denied) as refused:
        channel._open(gen.config)

    said = str(refused.value)
    assert "401" in said and "invalidClientId" in said  # the reason survives
    assert "ding-secret" not in said and "ding-id" not in said


def test_a_rich_text_that_is_not_a_list_is_not_a_crash() -> None:
    # `richText` as a number used to raise TypeError inside `extract_text` — after
    # the ack, on the read thread, which costs the message *and* the socket.
    assert extract_text({"msgtype": "richtext", "content": {"richText": 5}}) == ""
    assert extract_text({"msgtype": "richtext", "content": {"richText": True}}) == ""
    assert (
        extract_text({"msgtype": "richtext", "content": {"richText": [{"text": "嗨"}]}})
        == "嗨"
    )


def test_a_200_that_says_errcode_is_a_refused_reply() -> None:
    # The `sessionWebhook` is an OAPI endpoint: it refuses with HTTP 200 and an
    # `errcode`, so a status code alone reports a dropped answer as delivered.
    assert webhook_refused('{"errcode": 0, "errmsg": "ok"}') is False
    assert webhook_refused('{"errcode": 40035, "errmsg": "expired"}') is True
    assert webhook_refused('{"errcode": "40035"}') is True
    # Not JSON, or no `errcode` at all: a success must not be turned into a failure
    # by a shape we merely do not parse.
    assert webhook_refused("ok") is False
    assert webhook_refused('{"msgtype": "text"}') is False


def test_a_refused_webhook_is_not_reported_as_delivered(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    refused = _Answer(text='{"errcode": 40035, "errmsg": "session expired"}')
    stub.post = lambda url, json=None, headers=None, timeout=None: refused
    channel, gen = _channel_with_cards(tmp_path, mode=False)

    # `False` is what the caller acts on. Saying `True` here loses the answer with
    # nothing in the log — and a long wait is exactly when the webhook goes stale.
    assert channel._reply(gen, _room_message(), "答案") is False


def test_a_switch_that_lands_mid_turn_does_not_take_the_message_before_it(tmp_path) -> None:
    channel, gen = _channel_with_cards(tmp_path)  # bound to a_1
    with gen.command_lock:
        gen.dispatched = 1
    channel._applied(gen, 1)  # `/use` #1 landed: the binding is still a_1
    channel.store.update(agent_id="a_2")  # `/use` #2 lands while the turn runs
    channel._applied(gen, 2)

    # The message dispatched with one command before it is answered by the binding
    # as of that command — not by what the store happens to hold by the time the
    # worker gets around to reading it.
    assert channel._binding(gen, 1).agent_id == "a_1"
    assert channel._binding(gen, 2).agent_id == "a_2"
    # No mark to go on at all: fall back to the live binding, which is what the
    # channel used before there were marks.
    assert channel._binding(gen, 99).agent_id == "a_2"


def test_a_peer_is_told_once_that_the_turn_is_busy(tmp_path) -> None:
    channel, gen = _channel_with_cards(tmp_path)
    gen.busy.set()
    first = _room_message()
    second = dict(first, msg_id="m-2")

    channel._dispatch(first, gen)
    channel._dispatch(second, gen)
    # Three identical "上一条还在处理" in a row is noise, and each note costs a
    # webhook call on the one thread `/use` runs on — so one per peer at a time.
    assert gen.commands.qsize() == 1

    other = dict(first, peer_id="cid-2", msg_id="m-3")
    channel._dispatch(other, gen)
    assert gen.commands.qsize() == 2

    # Once that peer's note is out, their next message is told again.
    channel._note_done(gen, first)
    channel._dispatch(second, gen)
    assert gen.commands.qsize() == 3


def test_a_deleted_conversation_is_not_blamed_on_the_network(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    _fake_time(monkeypatch, module)
    channel, gen = _channel_with_cards(tmp_path, mode=False)
    turns = _Turns(_snapshot(WORKING))

    def gone(session_id):
        turns.syncs += 1
        raise PanelError("session_not_found")

    turns.sync = gone
    channel.sessions = turns

    channel._answer(_room_message(), gen)

    sent = _sent(stub)
    assert len(sent) == 1 and "删除" in sent[0]
    # Every later poll would raise the same thing, so this is not retried like a
    # wobble — and it is not called "失去联系", which would blame the network for
    # what somebody did in the panel on purpose.
    assert turns.syncs == 1


def test_a_recorded_conversation_is_continued_rather_than_reopened(tmp_path, monkeypatch) -> None:
    from oacp.channels import dingtalk as module

    stub = _StubHTTP()
    monkeypatch.setattr(module, "httpx", stub)
    _fake_time(monkeypatch, module)
    channel, gen = _channel_with_cards(tmp_path, mode=False)
    # An earlier turn recorded where this person's conversation is. The binding a
    # message is answered with still carries the map from *before* that write.
    channel.store.set_peer(peer_key("cid-1", "a_1"), "s-1")
    turns = _Turns(_snapshot(DONE, "答案"))
    went_to: list[str] = []
    turns.send = lambda session_id, text, attachments=None: went_to.append(session_id) or _snapshot(DONE, "答案")
    channel.sessions = turns

    channel._answer(_room_message(), gen, 0)

    # The agent comes from the binding; the session map is bookkeeping and is read
    # live — a frozen copy would open a brand-new chat for every message.
    assert went_to == ["s-1"]
    assert _sent(stub) == ["答案"]
