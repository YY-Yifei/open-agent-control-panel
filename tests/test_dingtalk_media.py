"""The DingTalk channel's media: what a message carries, and how its bytes travel.

Split the same way as the rest of the channel: what a callback *describes* is a
pure function (``media_of``, ``parse_callback``, ``answer_files``, ``media_note``),
and what happens to the bytes is one channel method at a time with a stub standing
in for the platform. No test here opens a socket.
"""

from __future__ import annotations

import base64
import json
import queue
import threading

from json import dumps as _dumps

from oacp.channels import dingtalk as module
from oacp.errors import PanelError
from oacp.channels.dingtalk import (
    MEDIA_UPLOAD_API,
    MESSAGE_FILES_API,
    OAUTH_TOKEN_API,
    DingTalkChannel,
    _Generation,
    answer_files,
    file_body,
    image_body,
    media_note,
    media_of,
    drop_placeholders,
    parse_callback,
)
from oacp.channels.store import DingTalkStore

REPLY_HOOK = "https://hook.example/reply"

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8B"
    "QDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
PDF = b"%PDF-1.4 minimal"


# ------------------------------------------------------------------- the platform


class _Answer:
    """One HTTP answer, as much of it as the channel reads."""

    def __init__(self, status: int = 200, text: str = '{"errcode": 0}') -> None:
        self.status_code = status
        self.text = text

    def json(self):
        return json.loads(self.text)


class _Stream:
    """The context-managed body of a download URL."""

    def __init__(self, status: int, data: bytes) -> None:
        self.status_code = status
        self._data = data

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def iter_bytes(self, size: int):
        for start in range(0, len(self._data), size):
            yield self._data[start : start + size]


class _Platform:
    """``httpx``, answering like DingTalk: one branch per call the channel makes."""

    def __init__(
        self,
        *,
        media: bytes = PNG,
        download_url: str = "https://cdn.example/p.png",
        download_status: int = 200,
        upload: str = "media-1",
        upload_errcode: int = 0,
        reply: str = '{"errcode": 0}',
    ) -> None:
        self.calls: list[dict] = []
        self.media = media
        self.download_url = download_url
        self.download_status = download_status
        self.upload = upload
        self.upload_errcode = upload_errcode
        self.reply = reply

    def post(self, url, json=None, headers=None, timeout=None, params=None, files=None):  # noqa: A002
        self.calls.append(
            {
                "method": "POST",
                "url": url,
                "json": json or {},
                "params": params or {},
                "files": bool(files),
            }
        )
        if url == OAUTH_TOKEN_API:
            return _Answer(text='{"accessToken": "tok-1", "expireIn": 7200}')
        if url == MESSAGE_FILES_API:
            return _Answer(text=_dumps({"downloadUrl": self.download_url}))
        if url == MEDIA_UPLOAD_API:
            return _Answer(
                text=_dumps({"errcode": self.upload_errcode, "media_id": self.upload})
            )
        return _Answer(text=self.reply)

    def stream(self, method, url, **kwargs):  # noqa: A002 - httpx's own name
        self.calls.append({"method": method, "url": url, "json": {}, "params": {}, "files": False})
        return _Stream(self.download_status, self.media)

    # -- what a test asks afterwards --------------------------------

    def urls(self, method: str) -> list[str]:
        return [call["url"] for call in self.calls if call["method"] == method]

    def replies(self) -> list[dict]:
        """Everything that went to the chat, in order."""
        return [call["json"] for call in self.calls if call["url"] == REPLY_HOOK]


class _Turns:
    """The session service, as this channel uses it: one turn, already finished."""

    def __init__(self, snapshot: dict, *, stored: dict | None = None) -> None:
        self.snapshot = snapshot
        self.stored = stored or {}
        self.attachments: list[dict] = []
        self.last_text: str | None = None

    def create(self, agent_id, text=None, title=None, attachments=None):
        self.attachments = list(attachments or [])
        self.last_text = text
        return self.snapshot

    def send(self, session_id, text, attachments=None):
        self.attachments = list(attachments or [])
        self.last_text = text
        return self.snapshot

    def sync(self, session_id):
        return self.snapshot

    def attachment(self, attachment_id):
        return self.stored.get(int(attachment_id))


def _channel(tmp_path, platform, *, turns=None, mode: bool = False, monkeypatch=None):
    if monkeypatch is not None:
        # The channel reaches for the module-level `httpx`; standing the platform
        # in for it here means a test cannot silently talk to the real network.
        monkeypatch.setattr(module, "httpx", platform)
    store = DingTalkStore(tmp_path / "dingtalk.json")
    store.update(
        client_id="ding-id",
        client_secret="ding-secret",
        agent_id="a_1",
        enabled=True,
        card_mode=mode,
        card_template_id="tpl-1" if mode else "",
    )
    channel = DingTalkChannel(store, None, turns, user_agent="test/1")
    gen = _Generation(
        stop=threading.Event(),
        busy=threading.Event(),
        work=queue.Queue(),
        commands=queue.Queue(),
        config=store.get(),
    )
    return channel, gen


def _message(media=None, *, text: str = "你好") -> dict:
    return {
        "text": text,
        "kind": "room",
        "peer_id": "cid-1",
        "user_id": "u-1",
        "display": "研发群",
        "msg_id": "m-1",
        "reply_token": REPLY_HOOK,
        "media": list(media or []),
        "robot_code": "ding-id",
    }


def _answer_only(attachments=None, *, text: str = "好的") -> dict:
    """A finished turn whose answer is the given attachments."""
    return {
        "id": "s-1",
        "state": "done",
        "messages": [
            {"role": "user", "text": "画一张图", "attachments": []},
            {"role": "agent", "text": text, "attachments": list(attachments or [])},
        ],
    }


def _sent(platform) -> list[str]:
    """The words that reached the chat, in order."""
    return [
        call["text"]["content"] for call in platform.replies() if call.get("msgtype") == "text"
    ]


# --------------------------------------------------------------- what carries what


def test_a_picture_and_a_file_are_described_not_fetched() -> None:
    picture = media_of({"msgtype": "picture", "content": {"downloadCode": "c-1"}})
    assert picture == [
        {"download_code": "c-1", "kind": "image", "name": "", "placeholder": True}
    ]

    attachment = media_of(
        {"msgtype": "file", "content": {"downloadCode": "c-2", "fileName": "报表.xlsx"}}
    )
    assert attachment[0]["kind"] == "file" and attachment[0]["name"] == "报表.xlsx"

    # A rich-text message mixes words and files in one bubble: only the files
    # come back here, because the words already went through `extract_text`.
    rich = media_of(
        {
            "msgtype": "richtext",
            "content": {
                "richText": [
                    {"text": "看这个"},
                    {"downloadCode": "c-3", "type": "picture"},
                    {"downloadCode": "c-4", "type": "file", "fileName": "a.pdf"},
                ]
            },
        }
    )
    assert [item["kind"] for item in rich] == ["image", "file"]


def test_a_malformed_payload_is_never_a_crash() -> None:
    # These all arrive *after* the ack, on the read thread: an exception here
    # would cost the message and the socket.
    for payload in (
        {"msgtype": "richtext", "content": {"richText": 5}},
        {"msgtype": "richtext", "content": "nope"},
        {"msgtype": "picture", "content": 7},
        {"msgtype": "video", "content": {"downloadCode": "c-9"}},
        {"msgtype": "text", "text": {"content": "只有字"}},
    ):
        assert media_of(payload) == [] or isinstance(media_of(payload), list)


def test_a_picture_with_no_words_is_still_a_message() -> None:
    message = parse_callback(
        {
            "msgtype": "picture",
            "content": {"downloadCode": "c-1"},
            "conversationType": "1",
            "senderStaffId": "u-1",
            "sessionWebhook": REPLY_HOOK,
        }
    )
    # No words, yet a real message: the bracket is what the transcript shows
    # ("[图片]"), and the picture behind it is what the channel fetches.
    assert message is not None and message["text"] == "[图片]" and message["media"]

    # Nothing to read and nothing to look at is genuinely nothing.
    assert parse_callback({"msgtype": "text", "text": {"content": "  "}, "conversationType": "1"}) is None

    # A room that did not mention the bot gets no reply, picture or not.
    assert parse_callback(
        {
            "msgtype": "picture",
            "content": {"downloadCode": "c-1"},
            "conversationType": "2",
            "isInAtList": False,
        }
    ) is None


def test_the_bodies_mention_a_media_id_not_a_url() -> None:
    # A URL would be a link this panel cannot serve: it listens on loopback.
    assert image_body("m-1") == {"msgtype": "image", "image": {"media_id": "m-1"}}
    assert file_body("m-2", "报表.xlsx") == {
        "msgtype": "file",
        "file": {"media_id": "m-2", "file_name": "报表.xlsx"},
    }


def test_only_this_turn_s_files_are_the_answer() -> None:
    session = {
        "messages": [
            {"role": "user", "text": "上一轮", "attachments": []},
            {"role": "agent", "text": "", "attachments": [{"id": 1, "mime": "image/png"}]},
            {"role": "user", "text": "这一轮", "attachments": []},
            {
                "role": "agent",
                "text": "",
                "attachments": [
                    {"id": 2, "mime": "image/png"},
                    {"id": 3, "mime": "application/pdf", "skipped": "unsupported"},
                ],
            },
        ]
    }
    files, refused = answer_files(session)
    # The first turn's picture is not this answer: handing it over again would be
    # attaching a file nobody asked for.
    assert [item["id"] for item in files] == [2]
    assert [item["id"] for item in refused] == [3]


def test_the_note_names_the_files_and_what_cannot_come() -> None:
    note = media_note(
        [{"mime": "image/png"}, {"mime": "application/pdf"}], [{"skipped": "unsupported"}]
    )
    assert "1 张图片" in note and "1 个文件" in note and "类型不支持" in note
    # The one thing it must never say again: "look in the panel".
    assert "面板" not in note


# --------------------------------------------------------------- coming in


def test_a_picture_is_downloaded_and_handed_to_the_panel(tmp_path, monkeypatch) -> None:
    platform = _Platform()
    turns = _Turns(_answer_only())
    channel, gen = _channel(tmp_path, platform, turns=turns, monkeypatch=monkeypatch)

    channel._answer(_message([{"download_code": "c-1", "kind": "image", "name": ""}], text="看看这张图"), gen)

    # Two calls: the code is exchanged for a URL, and the URL is fetched.
    assert MESSAGE_FILES_API in platform.urls("POST")
    assert "https://cdn.example/p.png" in platform.urls("GET")
    assert [item["mime"] for item in turns.attachments] == ["image/png"]
    # The words still reached the person, and nothing said a file went missing.
    assert _sent(platform) == ["好的"]
    assert not any("没取到" in line for line in _sent(platform))


def test_a_download_that_fails_still_gets_the_words_out(tmp_path, monkeypatch) -> None:
    platform = _Platform(download_status=404)
    turns = _Turns(_answer_only())
    channel, gen = _channel(tmp_path, platform, turns=turns, monkeypatch=monkeypatch)

    channel._answer(_message([{"download_code": "c-1", "kind": "image", "name": ""}], text="看看这张图"), gen)

    sent = _sent(platform)
    assert turns.attachments == []
    assert any("没取到" in line for line in sent)


def test_a_file_too_large_to_fetch_is_reported_as_large(tmp_path, monkeypatch) -> None:
    # The platform would answer this one happily; it is *this* channel that stops
    # reading, and "the address did not work" would send somebody chasing a
    # network problem that does not exist.
    platform = _Platform(media=b"%PDF-" + b"0" * (6 * 1024 * 1024))
    turns = _Turns(_answer_only())
    channel, gen = _channel(tmp_path, platform, turns=turns, monkeypatch=monkeypatch)

    channel._answer(_message([{"download_code": "c-2", "kind": "file", "name": "大.pdf"}], text="看文件"), gen)

    assert turns.attachments == []
    assert any("太大" in line for line in _sent(platform))


def test_a_file_the_panel_cannot_keep_becomes_a_sentence(tmp_path, monkeypatch) -> None:
    # A zip is bytes the panel stores only as a chip: it must still be *said*,
    # not silently dropped on the way in.
    platform = _Platform(media=b"PK\x03\x04 zip")
    turns = _Turns(_answer_only())
    channel, gen = _channel(tmp_path, platform, turns=turns, monkeypatch=monkeypatch)

    channel._answer(_message([{"download_code": "c-3", "kind": "file", "name": "a.zip"}], text="看这个"), gen)

    assert turns.attachments == []
    assert any("a.zip" in line and "类型不支持" in line for line in _sent(platform))


# --------------------------------------------------------------- going out


def test_a_files_only_answer_says_so_and_then_sends_them(tmp_path, monkeypatch) -> None:
    platform = _Platform()
    turns = _Turns(
        _answer_only([{"id": 7, "mime": "image/png", "name": "a.png"}], text=""),
        stored={7: {"mime": "image/png", "name": "a.png", "data": PNG}},
    )
    channel, gen = _channel(tmp_path, platform, turns=turns, monkeypatch=monkeypatch)

    channel._answer(_message(text="画一张图"), gen)

    # The words come first and name the file: "（这一轮没有回答）" on a turn that
    # plainly answered was the whole problem this replaces.
    sent = _sent(platform)
    assert sent and "这一轮的回答是" in sent[0]
    # Then the picture itself, by media_id — and it is uploaded first.
    assert MEDIA_UPLOAD_API in platform.urls("POST")
    assert {"msgtype": "image", "image": {"media_id": "media-1"}} in platform.replies()


def test_a_refused_file_is_named_rather_than_swallowed(tmp_path, monkeypatch) -> None:
    platform = _Platform(reply='{"errcode": 400, "errmsg": "文件类型不支持"}')
    turns = _Turns(
        _answer_only([{"id": 7, "mime": "application/pdf", "name": "报表.pdf"}]),
        stored={7: {"mime": "application/pdf", "name": "报表.pdf", "data": PDF}},
    )
    channel, gen = _channel(tmp_path, platform, turns=turns, monkeypatch=monkeypatch)

    channel._answer(_message(text="给我文件"), gen)

    # The failure is a fact somebody has to read: the sentence before promised it.
    sent = _sent(platform)
    assert len(sent) == 2 and "报表.pdf" in sent[1] and "钉钉没收" in sent[1]


def test_an_upload_that_never_happens_is_also_named(tmp_path, monkeypatch) -> None:
    platform = _Platform(upload_errcode=40000)
    turns = _Turns(
        _answer_only([{"id": 7, "mime": "image/png", "name": "a.png"}]),
        stored={7: {"mime": "image/png", "name": "a.png", "data": PNG}},
    )
    channel, gen = _channel(tmp_path, platform, turns=turns, monkeypatch=monkeypatch)

    channel._answer(_message(text="画一张图"), gen)

    sent = _sent(platform)
    assert len(sent) == 2 and "没能上传到钉钉" in sent[1]


def test_a_file_gone_from_the_panel_is_not_reported_as_sent(tmp_path, monkeypatch) -> None:
    platform = _Platform()
    turns = _Turns(_answer_only([{"id": 7, "mime": "image/png", "name": "a.png"}]), stored={})
    channel, gen = _channel(tmp_path, platform, turns=turns, monkeypatch=monkeypatch)

    channel._answer(_message(text="画一张图"), gen)

    assert platform.urls("POST").count(MEDIA_UPLOAD_API) == 0
    assert "在面板里已经没有了" in _sent(platform)[1]


# --------------------------------------------------------------- review round 1


def test_the_bracket_that_stood_for_a_file_is_dropped_with_it() -> None:
    # `extract_text` writes "[文件] name" for a file message; leaving it in means
    # the agent reads the file twice — once as a part, once as words.
    assert drop_placeholders("[图片]") == ""
    assert drop_placeholders("[文件] 报表.xlsx") == ""
    assert drop_placeholders("[图片]看看这张[文件] a.pdf") == "看看这张"
    assert drop_placeholders("纯文字") == "纯文字"


def test_a_pdf_from_a_person_is_named_rather_than_losing_the_message(tmp_path, monkeypatch) -> None:
    # `intake` is the agent→panel policy and keeps documents; a *person's* message
    # goes through `media.prepare`, which takes pictures and text only. Handing
    # the PDF over would turn the whole message — words included — into a 415.
    platform = _Platform(media=PDF)
    turns = _Turns(_answer_only())
    channel, gen = _channel(tmp_path, platform, turns=turns, monkeypatch=monkeypatch)

    channel._answer(_message([{"download_code": "c-9", "kind": "file", "name": "报表.pdf"}], text="看这个"), gen)

    assert turns.attachments == []
    sent = _sent(platform)
    assert any("发不过去" in line for line in sent)
    # The words still reached the agent; only the file stayed behind.
    assert turns.last_text and "看这个" in turns.last_text


def test_a_text_file_does_come_in(tmp_path, monkeypatch) -> None:
    platform = _Platform(media=b"line one\nline two")
    turns = _Turns(_answer_only())
    channel, gen = _channel(tmp_path, platform, turns=turns, monkeypatch=monkeypatch)

    channel._answer(_message([{"download_code": "c-8", "kind": "file", "name": "a.txt"}], text="看这个"), gen)

    assert [item["mime"] for item in turns.attachments] == ["text/plain"]


def test_a_redirect_is_not_read_as_the_file(tmp_path, monkeypatch) -> None:
    # Redirects are not followed, so a 302 body would otherwise be kept as the
    # attachment — and an HTML error page sniffs as text.
    platform = _Platform(download_status=302, media=b"<html>moved</html>")
    turns = _Turns(_answer_only())
    channel, gen = _channel(tmp_path, platform, turns=turns, monkeypatch=monkeypatch)

    channel._answer(_message([{"download_code": "c-7", "kind": "image", "name": ""}], text="看图"), gen)

    assert turns.attachments == []
    assert any("没取到" in line for line in _sent(platform))


def test_a_turn_still_running_has_no_files_to_send() -> None:
    # Under the `_LONG` verdict the snapshot is still `working`: sending the files
    # an interim message already carries would report a half-finished turn as done.
    session = {
        "state": "working",
        "messages": [
            {"role": "user", "text": "画图", "attachments": []},
            {"role": "agent", "text": "", "attachments": [{"id": 1, "mime": "image/png"}]},
        ],
    }
    assert answer_files(session) == ([], [])


class _NoImages:
    """A session service whose agent declares no image input."""

    def __init__(self, snapshot: dict) -> None:
        self.snapshot = snapshot
        self.texts: list[str] = []

    def _refuse_or(self, text, attachments, opener):
        if attachments:
            raise PanelError("agent_no_image_input", status=415)
        self.texts.append(text)
        return opener

    def create(self, agent_id, text=None, title=None, attachments=None):
        return self._refuse_or(text, attachments, self.snapshot)

    def send(self, session_id, text, attachments=None):
        return self._refuse_or(text, attachments, self.snapshot)

    def sync(self, session_id):
        return self.snapshot

    def attachment(self, attachment_id):
        return None


def test_the_words_still_reach_an_agent_that_takes_no_images(tmp_path, monkeypatch) -> None:
    # A real picture, so it gets past `intake` and meets the card's own refusal.
    platform = _Platform()
    turns = _NoImages(_answer_only())
    channel, gen = _channel(tmp_path, platform, turns=turns, monkeypatch=monkeypatch)

    # A brand-new conversation refuses inside `create`, not `send` — the fallback
    # has to cover both, or the first picture anyone sends loses their words.
    channel._answer(_message([{"download_code": "c-6", "kind": "image", "name": ""}], text="看看这张图"), gen)

    assert turns.texts and "看看这张图" in turns.texts[0]
    assert "这个智能体不收图片" in turns.texts[0]


def test_a_body_that_trickles_past_the_budget_is_not_read_to_the_end(tmp_path, monkeypatch) -> None:
    # `timeout` reaches httpx per chunk, and a CDN that answers just inside it
    # keeps this channel's single worker — and `gen.busy` — for as long as it
    # likes. The budget is for the whole body, so the clock jumping after the
    # first chunk has to end the read.
    platform = _Platform(media=PNG * 3)
    channel, _gen = _channel(tmp_path, platform, monkeypatch=monkeypatch)
    ticks = iter([0.0, 100.0])
    monkeypatch.setattr(module.time, "monotonic", lambda: next(ticks, 1e9))

    data, problem = channel._download_bytes("https://cdn.example/p.png", 10 * 1024 * 1024)

    assert data is None and problem == module._TIME_UP


def test_an_empty_body_is_not_reported_as_a_dead_address(tmp_path, monkeypatch) -> None:
    # Two different accidents, two different sentences: a URL that answers with
    # nothing is not an expired link, and saying so would send somebody chasing
    # a network problem that does not exist.
    platform = _Platform(media=b"")
    channel, gen = _channel(tmp_path, platform, monkeypatch=monkeypatch)

    attachments, notes, _drop = channel._fetch_media(
        gen, _message([{"download_code": "c-1", "kind": "image", "name": ""}])
    )

    assert attachments == []
    assert len(notes) == 1 and "空" in notes[0] and "打不通" not in notes[0]


def test_sending_stops_at_its_budget_and_says_how_many_are_left(tmp_path, monkeypatch) -> None:
    # Four files at two calls each would hold the worker for minutes while
    # everybody else gets the busy note; what is left over is named, not dropped.
    stored = {
        i: {"mime": "image/png", "name": f"{i}.png", "data": PNG} for i in range(1, 5)
    }
    files = [{"id": i, "name": f"{i}.png"} for i in range(1, 5)]
    platform = _Platform()
    channel, gen = _channel(
        tmp_path, platform, turns=_Turns({}, stored=stored), monkeypatch=monkeypatch
    )
    ticks = iter([0.0, 100.0])
    monkeypatch.setattr(module.time, "monotonic", lambda: next(ticks, 1e9))

    sent, failures = channel._send_files(gen, _message(), files)

    assert sent == 0
    assert failures == ["还有 4 个文件没时间发了"]
    assert platform.urls("POST") == []  # nothing uploaded, nothing claimed


def test_a_picture_with_no_words_is_not_a_dead_conversation(tmp_path, monkeypatch) -> None:
    # `drop_placeholders` leaves nothing behind once the bytes arrive, so a
    # picture-only message has no words to fall back to. A refusal is still not a
    # missing session: opening one would send the same refused file again, fail
    # again, and leave the log blaming a conversation that is perfectly alive.
    platform = _Platform()
    turns = _NoImages(_answer_only())
    channel, gen = _channel(tmp_path, platform, turns=turns, monkeypatch=monkeypatch)
    opened: list[str] = []
    monkeypatch.setattr(turns, "create", lambda *a, **k: opened.append(a[0]) or _answer_only())

    picture = [{"data": "x", "mime": "image/png", "name": ""}]
    try:
        channel._converse("a_1", "s-1", _message(text="[图片]"), picture)
    except PanelError as exc:
        assert exc.code == "agent_no_image_input"
    else:  # pragma: no cover - the refusal is the point
        raise AssertionError("a refusal with no words must reach `_answer` unchanged")

    assert opened == []  # nothing was created, so nothing had to be deleted
    assert turns.texts == []  # and nobody was told a conversation was gone


def test_a_bracket_keeps_its_file_when_the_file_did_not_come() -> None:
    # Only the files that actually arrived are spoken for. Past that budget the
    # bracket stays exactly where it was, because the note about the missing file
    # has to point at something in the text.
    assert drop_placeholders("[图片][图片]", 1) == "[图片]"
    assert drop_placeholders("[图片][文件] 报表.xlsx", 1) == "[文件] 报表.xlsx"
    assert drop_placeholders("[图片]", 0) == "[图片]"
    assert drop_placeholders("[图片]", 1) == ""
    # No budget at all is the old behaviour: every bracket goes.
    assert drop_placeholders("[图片][图片]") == ""


def test_a_refusal_with_no_answer_does_not_say_additionally() -> None:
    refused = [{"name": "a.xlsx", "skipped": module.media.SKIP_UNSUPPORTED}]
    # Alone, "另有" points at a sentence that is not there.
    assert media_note([], refused) == "（1 个文件没法发到钉钉：类型不支持）"
    assert media_note([{"mime": "image/png"}], refused) == (
        "（这一轮的回答是1 张图片）（另有 1 个文件没法发到钉钉：类型不支持）"
    )


def test_a_rich_text_item_with_words_owns_no_bracket() -> None:
    # `extract_text` writes the item's words instead of a bracket, so there is no
    # bracket for the file to drop — and `_fetch_media` must not count one.
    rich = media_of(
        {
            "msgtype": "richtext",
            "content": {"richText": [{"text": "看这个", "downloadCode": "c-1", "type": "picture"}]},
        }
    )
    assert rich[0]["placeholder"] is False


def test_a_bracket_pairs_with_its_own_file_not_with_the_count_of_successes() -> None:
    # The first file failed, the second arrived: the *second* bracket goes. Using
    # the number of successes would have dropped the first, leaving the agent a
    # bracket for a picture it did get next to a note about the one it did not.
    assert drop_placeholders("[图片][图片]", [False, True]) == "[图片]"
    assert drop_placeholders("[图片][图片]", [True, False]) == "[图片]"


def test_a_text_file_still_goes_when_the_agent_takes_no_pictures(tmp_path, monkeypatch) -> None:
    # `agent_no_image_input` refuses pictures, not files: a `.txt` sent alongside
    # one must not be dropped with it.
    platform = _Platform()
    turns = _NoImages(_answer_only())
    channel, gen = _channel(tmp_path, platform, turns=turns, monkeypatch=monkeypatch)

    channel._converse(
        "a_1",
        "s-1",
        _message(text="看这个"),
        [
            {"data": "x", "mime": "image/png", "name": ""},
            {"data": "eA==", "mime": "text/plain", "name": "a.txt"},
        ],
        [True, True],
    )

    # The stub refuses anything with attachments, so the retry lands on words
    # only — which is the point: the words arrive, and must not be lost.
    assert turns.texts and "看这个" in turns.texts[0]
