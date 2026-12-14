"""DingTalk channel — **Stream mode**: one outbound WebSocket, two fields.

Why an outbound connection is the whole design (and why nothing else is here):

1. ``POST /v1.0/gateway/connections/open`` with ``clientId`` + ``clientSecret``
   answers ``{endpoint, ticket}``;
2. connect ``wss://<endpoint>?ticket=…`` and the platform pushes JSON frames;
3. **ack within 3 seconds** — otherwise DingTalk redelivers the same message —
   and then take your time: the reply goes back through the ``sessionWebhook``
   the message itself carries.

So there is no public URL, no callback token, no AES key and no signature check.
An agent may take minutes, while the 3-second budget belongs to the ack alone;
that is why the read loop only parses, acks and hands the message to a worker.

**Replies come in two shapes** (``card_mode`` decides, text by default). A text
reply is one ``sessionWebhook`` call per 4000 characters. A **card** is the same
answer inside a DingTalk AI card, which renders markdown instead of showing its
source, and which can say "working" while the agent thinks: a card is posted as
soon as a message is taken in, and the *same* card is finished with the answer.

Cards are two calls, not one: ``POST /v1.0/card/instances/createAndDeliver``
puts the card in the chat, and only ``PUT /v1.0/card/streaming`` (``isFull`` +
``isFinalize``) ends it. Without the second call an AI card sits on "处理中"
forever — the answer is written but never shown. Card mode also needs one thing
more than the two credentials: a **template id** from DingTalk's card platform.

The panel's job here is deliberately narrow: hand the text to the bound agent,
wait for its answer, send that answer back. Conversations live in the panel, so
a DingTalk message lands in the session list like anything typed in the browser.

Every decision (which frame, whose words, how a reply is shaped) is a pure
function in this module, so the rules can be pinned down without a socket.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import queue
import re
import secrets
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

from .. import assistant, media
from ..errors import PanelError, text as error_text
from ..sessions import WORKING
from ..util import iso
from . import commands
from .store import DingTalkConfig, DingTalkStore

log = logging.getLogger(__name__)

OPEN_API = "https://api.dingtalk.com"
#: Exchange the two credentials for one Stream endpoint.
OPEN_CONNECTION_API = f"{OPEN_API}/v1.0/gateway/connections/open"
#: The one topic this channel subscribes to: "a robot message arrived".
BOT_TOPIC = "/v1.0/im/bot/messages/get"

#: How the platform delivers the answer. One text message, split to fit.
TEXT_CHUNK = 4000

#: Card replies: the "create + deliver in one call" endpoint (``card_1.0``). Both
#: the shape and the two-step discipline follow the platform's own SDK.
CARD_API = f"{OPEN_API}/v1.0/card/instances/createAndDeliver"
#: The **second** step: the streaming frame that ends the card (verb is PUT).
CARD_STREAM_API = f"{OPEN_API}/v1.0/card/streaming"
#: The same two credentials, exchanged for an app-level access token. The Stream
#: ``ticket`` only opens the socket; the card APIs are plain HTTP calls.
OAUTH_TOKEN_API = f"{OPEN_API}/v1.0/oauth2/accessToken"
#: The template variable the answer is bound to.
CARD_KEY = "content"
#: What the card says **before** the answer exists. It is a real card, not a
#: spinner on our side: the answer finishes this very card, so a person watches
#: one card turn from "working" into the reply instead of a card appearing late.
CARD_PENDING = "处理中…"
#: What a card says when the turn ended without words. Paired with ``isError``:
#: "over, and it did not work" is a state the card can carry by itself.
CARD_FAILED = "（这一轮没有回来）"
#: An access token is cached until this long before its stated expiry.
TOKEN_SLACK = 60.0

#: ``recv`` gets a timeout so a stop request is noticed within a second without
#: closing the socket from another thread (the sync client is not thread-safe).
RECV_SECONDS = 1.0
#: How long a worker waits for the next piece of work before it re-checks the
#: stop flag. Queues are drained by threads that must notice a stop even when
#: the queue is empty, so a blocking `get()` would need a sentinel that a full
#: queue may refuse to take.
WORK_POLL = 0.5

#: How long a message waits for the commands that were dispatched *before* it.
#: A `/use` costs one registry listing; anything slower than this is a stuck
#: command, and a message must not disappear because of it.
COMMAND_WAIT = 5.0

#: How long one turn may run before this channel stops waiting for it. **Not** a
#: politeness timeout: up to here the turn is followed to its own verdict, and the
#: answer goes to the chat when it lands — "还在处理，到面板里能看到" is not an
#: answer to the person who asked, however politely it is put. Polling, not
#: blocking, because ``sessions.sync`` is a plain ``GetTask`` and costs nothing
#: when the turn is not open.
#:
#: The number is only a safety valve. This channel answers **one message at a
#: time**, so a turn that never ends would keep every later message unanswered
#: forever; a day is far past any turn worth waiting for, and one honest
#: sentence at the end of it beats a channel that has silently died.
FOLLOW_SECONDS = 86400.0
POLL_SECONDS = 2.0
#: How the poll interval grows while a turn is followed. A day at
#: ``POLL_SECONDS`` would be more than 40 000 ``GetTask`` calls for a fact that
#: changes once, so the interval steps up: eagerly at first (that is where nearly
#: every turn ends), calmly later. The answer still lands as soon as the panel has
#: it — at worst half a step late. ``None`` = "and every step after this".
POLL_STEPS = ((120.0, POLL_SECONDS), (3600.0, 5.0), (None, 30.0))
#: How many "the binding was this, once command N landed" marks are kept. A
#: message only ever asks for one that is at least as new as its own barrier, so
#: a handful is plenty; the cap is there so a long-lived generation cannot grow a
#: list for every command it ever ran.
BINDING_MARKS = 64
#: How many conversations keep a remembered reply address (see ``fresher`` on
#: ``_Generation``). One per chat, and the peer map itself is capped at 500; this
#: stays smaller, so a long-lived generation cannot grow a dict for every group it
#: has ever seen.
FRESH_PEERS = 200
#: How many ``sync`` calls in a row may fail before the answer is called lost.
#: One failure is a wobble; a run of them means the panel cannot tell us what the
#: turn said, and guessing is worse than saying we lost it.
SYNC_FAILURES = 5
#: The registry's page size (its own maximum), and how many pages `/list` will
#: follow. 10 pages = 1000 agents, far past what a chat command should print.
AGENT_PAGE_SIZE = 100
AGENT_PAGES = 10

#: How long one reply call may take. A reply is one call (or one card) per 4000
#: characters, and there is **no** cap on how many: an answer is not trimmed to fit
#: a chat, because a truncated answer is a wrong one. The price is that a very long
#: answer means many calls, all on this channel's single worker thread — which is
#: why the timeout is per call and not per answer.
REPLY_TIMEOUT = 20.0

#: Where one inbound file comes from: a callback carries a ``downloadCode``
#: (never bytes), and this endpoint turns it into a short-lived signed URL. The
#: bytes are then fetched from that URL, not from this one.
MESSAGE_FILES_API = f"{OPEN_API}/v1.0/robot/messageFiles/download"
#: Where outgoing bytes are parked so a message can mention them by ``media_id``.
#: It is the **oapi** domain, but the token bought for the card APIs opens it too
#: (both answer to the same token), so this channel keeps one credential cache.
MEDIA_UPLOAD_API = "https://oapi.dingtalk.com/media/upload"
#: How many files one inbound message may carry into the panel. It matches the
#: panel's own ``max_images_per_message``: a picture the panel would refuse
#: anyway must not be downloaded first, and one number is one promise.
INBOUND_MAX = 4
#: Largest inbound file downloaded. Same reasoning: the panel stores a chip for
#: anything larger, so the bytes would only cost a download nobody can see.
INBOUND_BYTES = 5 * 1024 * 1024
#: How long one media call may take (a download, an upload, one picture reply).
MEDIA_TIMEOUT = 20.0
#: How long *all* the media of one message may take together. Four pictures
#: behind one slow CDN must not hold this channel's single worker for minutes:
#: whatever is not in by then is reported as not fetched, and the words still go.
MEDIA_TOTAL = 60.0
#: Not one of ``media``'s skip reasons — those describe the *file* (too large,
#: unsupported, unreadable), this says the clock ran out. A person waiting for a
#: picture should hear those as different sentences: "send a smaller one" is not
#: "try again in a moment".
_TIME_UP = "time_up"

#: Channel states. The UI turns these into one sentence each; the words here are
#: the contract, so they are constants rather than prose scattered around.
OFF = "off"
INCOMPLETE = "incomplete"
CONNECTING = "connecting"
ONLINE = "online"
ERROR = "error"
DENIED = "denied"
UNSUPPORTED = "unsupported"

#: Said when the bound turn is still running. Not a queue: a person who sends a
#: second message while the first is being worked on gets an answer now, instead
#: of waiting four minutes and assuming the bot is broken.
BUSY_TEXT = "上一条还在处理，稍等一下再发。"
#: Said when nobody is bound yet.
NO_AGENT_TEXT = "还没绑定智能体：在面板的「设置 → 钉钉」里选一个，或发 /list 看看有哪些。"
#: Said when ``sync`` kept failing: the turn may well have answered, and the
#: words are unreachable from here. Naming that is the only true thing left.
LOST_TEXT = "没能拿到这一轮的回答：和面板暂时失去联系了（详情在面板日志里）。"
#: Said when a turn is over and left no words this person can read.
NO_ANSWER_TEXT = "（这一轮没有回答）"
#: The panel's own assistant takes words only: its wire carries text parts, and
#: the drawer's file handling is browser-side. Saying so is the point — a picture
#: that vanishes silently is worse than one refused out loud.
ASSISTANT_MEDIA_TEXT = "（图片和文件发不到面板助手：它只收文字。要发图请到面板里发）"
ASSISTANT_OFF_TEXT = (
    "这台面板没有可用的助手（用 --no-agent 关了，或没装 aaas）。发 /list 换一个智能体。"
)
#: How many chats keep an assistant history in this process. One entry is a
#: handful of messages; the cap exists so a bot in a busy group cannot grow this
#: dict without bound.
ASSISTANT_PEERS = 50
#: Said when the conversation was deleted in the panel while the turn ran. Not
#: "lost contact": the panel is there, the transcript the answer would live in is not.
GONE_TEXT = "这一轮在面板上的会话被删除了，答案已经取不到了。"

#: The panel writes these codes for turns it ended itself; DingTalk never sees
#: the browser, so the few it can meet are spelled out here. Anything else falls
#: back to naming the code, which is at least honest.
_NOTE_TEXT = {
    "msg.cancelled_locally": "这一轮在面板上被停止了。",
    "msg.task_gone": "智能体那边的这条任务已经不在了。",
    # `tasks._missing_code` distinguishes the two, and the browser has words for
    # both: collapsing them here would print a raw `msg.agent_gone` to the person.
    "msg.agent_gone": "这个智能体已经从面板移除了，所以这一轮到此为止。",
    "msg.agent_retired": "这个智能体的地址已经换了主人，所以这一轮到此为止。",
}

#: A leading ``@机器人`` (possibly several) in group text.
_AT_PREFIX = re.compile(r"^\s*@[^\s@]+\s*")

#: Why `_settle` stopped waiting. Private: they never leave this file, and the
#: one reader (`_answer`) treats anything it does not recognise as "the turn is
#: over" — the same thing an older, simpler wait would have meant.
_ENDED = "ended"  # the turn is over: answered, failed, or asking something
_STOPPED = "stop"  # this generation is being replaced; its credentials are gone
_LOST = "lost"  # `sync` failed too many times in a row: the words are unreachable
_LONG = "long"  # `FOLLOW_SECONDS` passed and the turn is *still* running
_GONE = "gone"  # the conversation was deleted in the panel: no snapshot will come


# --------------------------------------------------------------------- helpers


def _span(seconds: float) -> str:
    """A duration in the units a person would use: ``10 分钟``, ``24 小时``, ``3 天``.

    ``FOLLOW_SECONDS`` is a number somebody can move, and a sentence that says
    "1440 分钟" is true and unreadable. Two days and up is counted in days, because
    nobody reads a two-day wait as "48 小时".
    """
    minutes = max(0, int(seconds // 60))
    if minutes >= 2880:
        return f"{minutes // 1440} 天"
    if minutes >= 60:
        hours, rest = divmod(minutes, 60)
        return f"{hours} 小时" if not rest else f"{hours} 小时 {rest} 分钟"
    return f"{minutes} 分钟"


def _poll_delay(elapsed: float) -> float:
    """Seconds to wait before the next poll, given how long this turn has run."""
    for until, delay in POLL_STEPS:
        if until is None or elapsed < until:
            return delay
    # Unreachable while the table ends with `None`; stated anyway so an edited table
    # cannot make a `-> float` function return `None`.
    return POLL_STEPS[-1][1]


def long_text() -> str:
    """What to say when a turn outlived ``FOLLOW_SECONDS`` and is *still* running.

    It says what is true — it is running, this channel stopped watching — and
    promises nothing further: a second "处理中" would be the same brush-off this
    replaced, and pointing at the panel is no truer after a day than after five
    minutes. A function rather than a constant because the number in the sentence
    is read from the valve itself; a pre-baked string would keep saying "a day"
    after somebody moved the number.
    """
    return (
        f"这一轮已经跑了 {_span(FOLLOW_SECONDS)}还没结束，我先不等了 —— "
        "它还在跑，只是这一条我不再盯着了。"
    )


def available() -> bool:
    """Whether the WebSocket client this channel runs on is installed.

    Checked instead of assumed: ``websockets`` is an optional extra, and a panel
    that says "install this" is more useful than one that fails at connect time
    with an ImportError nobody can see.
    """
    # Name the *sync* client, not the package: it only exists from 11.0, and an
    # older install would pass a shallow check, start the thread and die on the
    # import — leaving the status stuck on "connecting" with nothing to explain it.
    try:
        return importlib.util.find_spec("websockets.sync.client") is not None
    except ImportError:
        # `find_spec` imports the parent package, so a box without `websockets`
        # at all raises here instead of answering `None`. This helper exists to
        # say "not installed" — it must not turn an optional extra into a 500 on
        # the settings page (or a failed boot when a saved config is enabled).
        return False


def local_ip() -> str:
    """The machine's outbound address (DingTalk only records it; never required)."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
        finally:
            sock.close()
    except OSError:
        return ""


def redact(text_: str, secret: str) -> str:
    """The same text with one credential taken out of it.

    The WebSocket client puts the whole URI into its own error messages (an
    ``InvalidURI`` reads ``"wss://…?ticket=… isn't a valid URI"``), and that URI
    carries the Stream ticket. ``status.detail`` is rendered in the settings page
    and the log is a file that travels with the database, so neither may receive
    it. Everything else is left alone: the rest of the message is the reason.
    """
    body = str(text_ or "")
    raw = str(secret or "")
    if not raw:
        return body
    body = body.replace(raw, "…")
    # `_run` dials `quote(ticket, safe="")`, and the client's message carries the
    # URI it was given — so for any ticket that `quote` changes, the raw string
    # never appears and this would be a no-op. Both forms are stripped; the
    # encoded one is skipped when it is the same string (nothing to add).
    encoded = quote(raw, safe="")
    if encoded and encoded != raw:
        body = body.replace(encoded, "…")
    return body


def open_payload(client_id: str, client_secret: str, *, ua: str = "", with_ip: bool = True) -> dict:
    """The body that buys one endpoint. **These two fields are the whole secret.**"""
    payload: dict[str, Any] = {
        "clientId": str(client_id or ""),
        "clientSecret": str(client_secret or ""),
        "subscriptions": [{"type": "CALLBACK", "topic": BOT_TOPIC}],
    }
    if ua:
        payload["ua"] = ua
    ip = local_ip() if with_ip else ""
    if ip:
        payload["localIp"] = ip
    return payload


def ack_payload(message_id: str, topic: str, *, code: int = 200, data: str = "{}") -> dict:
    """The Stream ack: **3 seconds or the platform sends the message again.**"""
    headers = {"contentType": "application/json"}
    if message_id:
        headers["messageId"] = message_id
    if topic:
        headers["topic"] = topic
    return {"code": code, "headers": headers, "message": "OK", "data": data}


def _frame_headers(frame: dict[str, Any]) -> dict[str, Any]:
    """A frame's headers as a dict — every other payload read here is guarded too.

    An ``AttributeError`` on the read thread costs the frame we just acked *and* a
    reconnect (see ``extract_text``), so an unexpected shape is an empty dict.
    """
    headers = frame.get("headers")
    return headers if isinstance(headers, dict) else {}


def parse_frame(frame: dict[str, Any]) -> str:
    """One frame → ``"ack"`` (and it is a message), ``"disconnect"``, or ``"ignore"``.

    Pure on purpose: the read loop does exactly what this says, so "ack first,
    work later" is a rule with one home instead of a habit spread over a loop.
    """
    headers = _frame_headers(frame)
    topic = str(headers.get("topic") or "")
    kind = str(frame.get("type") or "")
    if kind == "SYSTEM":
        return "disconnect" if topic == "disconnect" else "ack"
    if kind != "CALLBACK":
        return "ignore"
    return "ack" if topic == BOT_TOPIC else "ignore"


def strip_at(text: str) -> str:
    """Drop the ``@机器人`` prefix a group message carries (possibly repeated)."""
    previous = None
    while previous != text:
        previous = text
        text = _AT_PREFIX.sub("", text)
    return text.strip()


#: The brackets `extract_text` writes when a file arrived with no words, plus
#: the ``[文件] name`` line it writes for an unnamed one: both are a stand-in for
#: the file, never a description of it.
_PLACEHOLDERS = re.compile(r"\[(?:图片|附件|视频|语音)\]|\[文件\][^\n]*")


def drop_placeholders(text: str, drop: int | list[bool] | None = None) -> str:
    """The words left once the fetched files stand for themselves.

    A picture with no words reaches the agent as an image part *and* the text
    "[图片]" — the same message twice, the second time worse. Dropping the
    bracket only when the bytes actually came along is what makes it a stand-in
    rather than a lie: a download that failed keeps its bracket, and its note.

    ``drop`` is what is spoken for, one flag per bracket in order: the files that
    did arrive. A bracket with no bytes behind it stays exactly where it was —
    the file is not in the message, and a note about a missing file with nothing
    in the text to point at is a sentence about nothing. An ``int`` is shorthand
    for "the first N"; ``None`` drops every bracket.
    """
    plan: list[bool] | None = (
        None
        if drop is None
        else ([True] * max(0, int(drop)) if isinstance(drop, int) else [bool(item) for item in drop])
    )
    seen = 0
    lines: list[str] = []

    def take(match: re.Match[str]) -> str:
        nonlocal seen
        index = seen
        seen += 1
        # Past the plan, a bracket is nobody's: keep it rather than guess.
        return "" if plan is None or (index < len(plan) and plan[index]) else match.group(0)

    for line in str(text or "").splitlines():
        if not _PLACEHOLDERS.search(line) or (plan is not None and not any(plan[seen:])):
            # Lines with no placeholder stay exactly as typed: a pasted log or an
            # indented block sent together with a picture must not be re-wrapped.
            lines.append(line)
            continue
        cleaned = " ".join(_PLACEHOLDERS.sub(take, line).split())
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines).strip()


def extract_text(data: dict[str, Any]) -> str:
    """Fold one callback payload onto the text a person meant to send.

    A picture or a file arrives with no words at all. Saying so in brackets beats
    an empty message: the panel would otherwise receive a turn with nothing in it,
    and the person would have no idea whether their photo made it.
    """
    msgtype = str(data.get("msgtype") or "").lower()
    content = data.get("content") if isinstance(data.get("content"), dict) else {}
    if msgtype == "text":
        body = data.get("text")
        # Guarded like `content` below: a payload that sends `text` as a string
        # would raise AttributeError here — after the ack, on the read thread,
        # which costs the message *and* a reconnect.
        return str(body.get("content") or "").strip() if isinstance(body, dict) else ""
    if msgtype == "richtext":
        parts: list[str] = []
        # The container is guarded too: a payload that sends `richText` as a number
        # or a bool would raise TypeError right here — after the ack, on the read
        # thread, which costs the message *and* the socket.
        rich = content.get("richText")
        for item in rich if isinstance(rich, list) else []:
            if not isinstance(item, dict):
                continue
            if item.get("text"):
                parts.append(str(item["text"]))
            elif _download_code(item):
                parts.append("[图片]" if _looks_like_image(item) else "[附件]")
        return "".join(parts).strip()
    if msgtype in ("audio", "voice"):
        # Voice messages carry their own transcript; prefer it to "[语音]".
        return str(content.get("recognition") or "").strip() or "[语音]"
    if msgtype == "picture":
        return "[图片]"
    if msgtype == "video":
        return "[视频]"
    if msgtype == "file":
        name = str(content.get("fileName") or "").strip()
        return f"[文件] {name}".strip()
    return ""


def _download_code(item: dict[str, Any]) -> str:
    """The download credential one rich-text item carries, under any of its names."""
    for key in ("downloadCode", "download_code", "pictureDownloadCode", "picture_download_code"):
        value = str(item.get(key) or "").strip()
        if value:
            return value
    return ""


def _looks_like_image(item: dict[str, Any]) -> bool:
    declared = str(item.get("type") or "").lower()
    return not declared or "pic" in declared or "img" in declared


def _robot_code(data: dict[str, Any]) -> str:
    """The robot a download code belongs to, when the callback names it.

    Falls back to the configured client id at the point of use: this file's
    settings already say who the robot is, and a payload that omits the field
    must not turn every picture into "download refused".
    """
    contents = data.get("content") if isinstance(data.get("content"), dict) else {}
    for source in (data, contents):
        for key in ("robotCode", "robot_code"):
            value = str(source.get(key) or "").strip()
            if value:
                return value
    return ""


def media_of(data: dict[str, Any]) -> list[dict[str, Any]]:
    """The pictures and files one callback carries — descriptors, not bytes.

    ``downloadCode`` is a credential, not content: the bytes sit behind two HTTP
    calls (code → signed URL → bytes). So the read thread only *names* the files
    here and the worker fetches them after the ack, which is what keeps the
    three-second budget of the ack intact.
    """
    msgtype = str(data.get("msgtype") or "").lower()
    content = data.get("content") if isinstance(data.get("content"), dict) else {}
    items: list[dict[str, Any]] = []
    if msgtype == "picture":
        code = _download_code(content)
        if code:
            items.append(
                {"download_code": code, "kind": "image", "name": "", "placeholder": True}
            )
        return items
    if msgtype == "file":
        code = _download_code(content)
        if code:
            items.append(
                {
                    "download_code": code,
                    "kind": "file",
                    "name": str(content.get("fileName") or "").strip(),
                    "placeholder": True,
                }
            )
        return items
    if msgtype == "richtext":
        rich = content.get("richText")
        for item in rich if isinstance(rich, list) else []:
            if not isinstance(item, dict):
                continue
            code = _download_code(item)
            if not code:
                continue
            items.append(
                {
                    "download_code": code,
                    "kind": "image" if _looks_like_image(item) else "file",
                    "name": str(item.get("fileName") or "").strip(),
                    # `extract_text` writes a bracket only for an item with no
                    # words of its own, so only those descriptors own one.
                    "placeholder": not item.get("text"),
                }
            )
    return items


def parse_callback(data: dict[str, Any], *, require_mention: bool = True) -> dict[str, Any] | None:
    """One robot callback → the message this channel acts on, or ``None``.

    ``None`` covers everything that must not be answered: a group message that
    does not mention the bot (``isInAtList`` is the only reliable signal — no
    field means no mention, and one fewer reply is better than a bot that talks
    over the room), and anything that carries no text at all.
    """
    if not isinstance(data, dict):
        return None
    kind = "room" if str(data.get("conversationType") or "") == "2" else "user"
    if kind == "room" and require_mention and not data.get("isInAtList"):
        return None
    text = extract_text(data)
    # A picture or a file can arrive with no words at all, and that is still a
    # message: the panel can show it, so dropping it here would be this channel
    # deciding a person said nothing.
    media_items = media_of(data)
    if not text and not media_items:
        return None
    if kind == "room":
        text = strip_at(text)
        if not text and not media_items:
            return None
    sender = str(data.get("senderStaffId") or data.get("senderId") or "")
    return {
        "text": text,
        "kind": kind,
        # Who the conversation belongs to: the room, or the person.
        "peer_id": str(data.get("conversationId") or sender),
        "display": str(data.get("conversationTitle") or data.get("senderNick") or sender),
        "user_id": sender,
        "msg_id": str(data.get("msgId") or ""),
        # The reply address for *this* message. DingTalk hands out a new one each
        # time, so it is stored with the message and never reused later.
        "reply_token": str(data.get("sessionWebhook") or ""),
        # What came with the words: descriptors only (see `media_of`).
        "media": media_items,
        "robot_code": _robot_code(data),
    }


def webhook_body(text: str) -> dict[str, Any]:
    """The reply body DingTalk accepts (``msgtype: text``)."""
    return {"msgtype": "text", "text": {"content": str(text or "")}}


def image_body(media_id: str) -> dict[str, Any]:
    """The reply body that shows a picture already parked at DingTalk.

    ``media_id`` rather than a URL: this panel listens on loopback, so a link it
    hands out is a link the platform cannot fetch. The bytes travel through
    DingTalk's own media store instead.
    """
    return {"msgtype": "image", "image": {"media_id": str(media_id or "")}}


def file_body(media_id: str, name: str) -> dict[str, Any]:
    """The reply body that hands a file over, under the name it was stored as."""
    return {
        "msgtype": "file",
        "file": {"media_id": str(media_id or ""), "file_name": str(name or "文件")},
    }


def refusal_reason(raw: str) -> str:
    """The platform's own words for a refused reply, short enough for a chat."""
    try:
        thing = json.loads(str(raw or "") or "{}")
    except ValueError:
        return ""
    if not isinstance(thing, dict):
        return ""
    return str(thing.get("errmsg") or thing.get("message") or "").strip()[:60]


def split_chunks(text: str, size: int = TEXT_CHUNK) -> list[str]:
    """Cut a long answer into what one DingTalk message can carry.

    Cut at the last newline inside the window when there is one — a message that
    ends mid-sentence is only acceptable when there is no better place, and a
    paragraph break is where a reader is already paused.
    """
    body = str(text or "").strip()
    chunks: list[str] = []
    while len(body) > size:
        cut = body.rfind("\n", 0, size)
        if cut < size // 2:
            cut = size
        chunks.append(body[:cut].rstrip())
        body = body[cut:].lstrip("\n").strip()
    if body:
        chunks.append(body)
    return [chunk for chunk in chunks if chunk]


def card_space_id(kind: str, conversation_id: str, user_id: str) -> str:
    """Which "open space" a card is delivered to: a room, or one person.

    ``dtv1.card//IM_GROUP.<conversationId>`` for a group,
    ``dtv1.card//IM_ROBOT.<userId>`` for a direct chat. Empty means the message
    did not carry what the space needs — the caller says so instead of posting a
    body the platform can only reject.
    """
    if str(kind or "") == "room":
        conversation = str(conversation_id or "").strip()
        return f"dtv1.card//IM_GROUP.{conversation}" if conversation else ""
    user = str(user_id or "").strip()
    return f"dtv1.card//IM_ROBOT.{user}" if user else ""


def card_target(message: dict[str, Any]) -> tuple[bool, str]:
    """``(is a group, the space id)`` for the message a reply belongs to.

    Pure, because "which prefix, from which field" is the one mapping that has to
    be right for a card to arrive at all — and it is the one thing that cannot be
    tested against a socket.
    """
    kind = str((message or {}).get("kind") or "")
    group = kind == "room"
    space = card_space_id(
        kind,
        str((message or {}).get("peer_id") or "") if group else "",
        str((message or {}).get("user_id") or ""),
    )
    return group, space


def card_track_id(stamp_ms: int, nonce: str) -> str:
    """A card's ``outTrackId``: **our** name for it, and never reused.

    The platform identifies a card by this id, so two replies that picked the same
    name would make the second overwrite the first. It is also the only handle
    that ties the delivered card to the frame that finishes it.
    """
    return f"oacp{int(stamp_ms)}{str(nonce or '')}"


def card_body(
    text: str,
    *,
    template_id: str,
    track_id: str,
    space_id: str,
    robot_code: str,
    group: bool,
    adaptive: bool = True,
    key: str = CARD_KEY,
) -> dict[str, Any]:
    """One ``createAndDeliver`` body.

    Three decisions: the whole answer is bound to the template variable
    ``content``; the card width is **adaptive** (the template's ``config``
    variable), because an answer is prose of unknown length; and both deliver
    models are declared so a card can be forwarded between chats.

    An empty template is not papered over here — the caller refuses first, since
    silently sending text instead would make "卡片回复" a setting nobody can trust.
    """
    params: dict[str, str] = {str(key): str(text or "")}
    if adaptive:
        params["config"] = json.dumps({"autoLayout": True}, separators=(",", ":"))
    body: dict[str, Any] = {
        "cardTemplateId": str(template_id or ""),
        "outTrackId": str(track_id or ""),
        "cardData": {"cardParamMap": params},
        "openSpaceId": str(space_id or ""),
        "imGroupOpenSpaceModel": {"supportForward": True},
        "imRobotOpenSpaceModel": {"supportForward": True},
        "userIdType": 1,
    }
    if group:
        body["imGroupOpenDeliverModel"] = {"robotCode": str(robot_code or "")}
    else:
        body["imRobotOpenDeliverModel"] = {"robotCode": str(robot_code or "")}
    return body


def card_finalize_body(
    text: str,
    *,
    track_id: str,
    guid: str,
    key: str = CARD_KEY,
    final: bool = True,
    error: bool = False,
) -> dict[str, Any]:
    """One streaming frame: the frame that turns a delivered card into an answer.

    ``isFull`` — the whole answer at once, not an increment. We do not stream
    token by token; an increment frame means "append this", which would need a
    cursor we do not keep. ``isFinalize`` is what ends the card: without it an AI
    card stays on "处理中" in the client, so the answer exists but nobody sees it.
    ``guid`` is a fresh id per frame — the platform treats one guid as one
    streaming session, and reusing it merges two frames into one.

    ``isError`` is **not** part of a normal finish — it is the opposite signal,
    and only set when this turn will produce no answer at all.
    """
    body: dict[str, Any] = {
        "outTrackId": str(track_id or ""),
        "guid": str(guid or ""),
        "key": str(key),
        "content": str(text or ""),
        "isFull": True,
        "isFinalize": bool(final),
    }
    if error:
        body["isError"] = True
    return body


def card_refused(raw: str) -> bool:
    """Whether the platform said no *inside* a 200 response.

    The card APIs answer ``{"success": bool, ...}``. A status code only says the
    request arrived; ``200`` with ``success: false`` delivered no pixel. A body
    that is not JSON is taken as fine — a success must not be turned into a
    failure by a shape we merely do not parse.
    """
    try:
        thing = json.loads(str(raw or "") or "{}")
    except ValueError:
        return False
    return isinstance(thing, dict) and thing.get("success") is False


def webhook_refused(raw: str) -> bool:
    """Whether the reply webhook said no *inside* a 200 response.

    The ``sessionWebhook`` is an OAPI endpoint: it answers ``{"errcode": 0}`` when
    the message is in the chat, and a non-zero ``errcode`` with a message when it
    is not (an expired session, a muted robot, a body it will not take). A status
    code alone would report a dropped answer as delivered — and it is this channel
    that now waits a long time for a turn, so a stale webhook is exactly the case
    that must not be missed.

    A body that is not JSON, or carries no ``errcode``, is taken as delivered: a
    success must not be turned into a failure by a shape we merely do not parse.
    """
    try:
        thing = json.loads(str(raw or "") or "{}")
    except ValueError:
        return False
    if not isinstance(thing, dict) or "errcode" not in thing:
        return False
    try:
        return int(thing.get("errcode") or 0) != 0
    except (TypeError, ValueError):
        return True


#: Why a chip is a chip, in words a chat can carry. The panel stores reason
#: *codes* (its bubbles localize them); a DingTalk message cannot ask it to, so
#: the one place that speaks to a person has to say it in words.
_SKIP_TEXT = {
    media.SKIP_TOO_LARGE: "太大",
    media.SKIP_UNSUPPORTED: "类型不支持",
    media.SKIP_BAD_DATA: "文件内容不完整",
    media.SKIP_UNREACHABLE: "没能取到",
    media.SKIP_TOO_MANY: "数量超过上限",
}

#: Why a *fetch* stopped, in words a chat can carry. `_SKIP_TEXT` says what the
#: file is; this says what happened to the attempt, and each case asks for a
#: different reaction from the person reading it.
_SKIP_WHY = {
    media.SKIP_TOO_LARGE: "太大，没有下载",
    media.SKIP_BAD_DATA: "没取到：文件内容是空的",
    _TIME_UP: "没取完：这次取文件的时间到了",
}


def peer_key(peer_id: str, agent_id: str) -> str:
    """Conversation key: **one session per (person, agent)**.

    The agent id is part of the key so ``/use`` needs no invalidation: a session
    belongs to exactly one agent, so switching agents naturally starts the next
    conversation with the new one.
    """
    return f"{agent_id}|{peer_id}"


def answer_of(session: dict[str, Any]) -> str:
    """The agent's last word in a conversation, or a reason there is none.

    A **running** turn has no last word yet, and this returns "" for it. Not only
    because the previous answer would otherwise come back as this one's: a running
    turn can already carry an interim ``artifactText`` (``sessions._absorb`` folds
    it through ``_spoken``, which passes it on while the turn is ``working``), and
    half an answer presented as the whole one is worse than the words a caller has
    for "not yet".
    """
    if session.get("state") == WORKING:
        return ""
    messages = session.get("messages") or []
    # Only this turn's messages: an agent line before the question belongs to the
    # previous turn, and sending it as this answer would be worse than silence.
    start = 0
    for index, message in enumerate(messages):
        if message.get("role") == "user":
            start = index + 1
    for message in reversed(messages[start:]):
        role = message.get("role")
        if role not in ("agent", "error"):
            continue
        text = str(message.get("text") or "").strip()
        if text:
            return text
        if message.get("attachments"):
            # An answer can be pictures or files only (`sessions._absorb`): the
            # transcript carries it in `attachments`, not in `text`. That turn
            # *did* answer, so it must not be reported as a failure — but this
            # returns "" rather than a sentence, because whether those files can
            # reach DingTalk is known only in `_answer`, which asks
            # `answer_files` and then actually sends them.
            return ""
        code = str(message.get("code") or "")
        if code:
            return _NOTE_TEXT.get(code, f"（这一轮没有回答：{code}）")
    return ""


def answer_files(session: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """This turn's attached answer → ``(sendable, refused)``.

    Only the files of the **last** turn: an agent line before the question
    belongs to the previous answer, and handing over a file nobody asked for in
    this turn is worse than one file too few. ``refused`` is kept rather than
    dropped: a file the panel stored a chip for is something the person is owed
    a sentence about, and silence there reads as "it was sent".
    """
    if session.get("state") == WORKING:
        # The same rule `answer_of` follows: a turn that is still running has no
        # answer yet. Sending the files an interim message already carries would
        # report a half-finished turn as finished — and, under `_LONG`, it would
        # suppress the sentence that says the channel stopped watching.
        return [], []
    messages = session.get("messages") or []
    start = 0
    for index, message in enumerate(messages):
        if message.get("role") == "user":
            start = index + 1
    sendable: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    for message in messages[start:]:
        if message.get("role") not in ("agent", "error"):
            continue
        for item in message.get("attachments") or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            (refused if item.get("skipped") else sendable).append(item)
    return sendable, refused


def media_note(files: list[dict[str, Any]], refused: list[dict[str, Any]]) -> str:
    """One sentence about what an answer carries, for a turn without words."""
    images = sum(1 for item in files if str(item.get("mime") or "") in media.IMAGE_TYPES)
    others = len(files) - images
    parts = []
    if images:
        parts.append(f"{images} 张图片")
    if others:
        parts.append(f"{others} 个文件")
    sentence = f"（这一轮的回答是{'、'.join(parts)}）" if parts else ""
    if refused:
        reasons = "、".join(
            sorted({_SKIP_TEXT.get(str(item.get("skipped")), "没能存储") for item in refused})
        )
        if sentence:
            tail = f"（另有 {len(refused)} 个文件没法发到钉钉：{reasons}）"
            sentence = f"{sentence}{tail}"
        else:
            # Nothing precedes it: "另有" would point at a sentence that is not
            # there, so this one stands on its own.
            sentence = f"（{len(refused)} 个文件没法发到钉钉：{reasons}）"
    return sentence


#: The panel's refusals of an *incoming* attachment. Every one of them means
#: "these files cannot be stored" — never "the words cannot be sent" — so the
#: words go on alone and the files are named in one sentence.
_ATTACHMENT_REFUSALS = frozenset(
    {
        "agent_no_image_input",
        "attachment_too_large",
        "attachment_unsupported",
        "attachment_bad_data",
        "attachment_type_mismatch",
        "too_many_attachments",
    }
)


def attachment_refusal(code: str) -> bool:
    """Whether this panel error is about the files rather than the message."""
    return str(code or "") in _ATTACHMENT_REFUSALS


def refused_note(text: str, code: str) -> str:
    """The words, plus one sentence about the files that did not come along."""
    why = "这个智能体不收图片" if code == "agent_no_image_input" else "附件没能发过去"
    return f"{text}\n\n（{why}，文字照常发了）".strip()


def limit_of(service: Any, name: str, fallback: int) -> int:
    """One of the panel's own limits, or this channel's default when it has none.

    Read instead of copied: the panel re-checks every attachment with
    ``media.prepare``, so a channel that downloads to a *different* size would
    spend a download on bytes the panel then refuses — and the refusal would be
    read by the person as "the message failed".
    """
    settings = getattr(service, "settings", None)
    try:
        value = int(getattr(settings, name, fallback) or fallback)
    except (TypeError, ValueError):
        return fallback
    return value if value > 0 else fallback


class Denied(Exception):
    """The platform refused the credentials themselves — retrying cannot help."""


@dataclass(slots=True)
class _Generation:
    """Everything one start owns. Nothing here is looked up through ``self``.

    ``apply()`` builds one of these and the threads it starts capture it. That is
    the whole point: ``stop()`` only waits a few seconds for a thread, and a turn
    can legitimately outlive that. Such a thread must not wake up reading the
    *next* generation's queue, or clearing its ``busy`` flag mid-turn.
    """

    stop: threading.Event
    busy: threading.Event
    work: "queue.Queue[Any]"
    commands: "queue.Queue[Any]"
    #: The settings this generation connected with. A message taken in here is
    #: answered (and its card bought) with *these* credentials, never with a save
    #: that replaced the connection underneath it.
    config: DingTalkConfig
    #: App-level access token and the moment it stops being usable, plus the lock
    #: that keeps two turns from buying two tokens for the same credentials.
    token: str = ""
    token_until: float = 0.0
    token_lock: threading.Lock = field(default_factory=threading.Lock)
    #: Commands and messages run on two threads — a `/use` must never queue behind
    #: a four-minute answer — so "the command that arrived first is in effect
    #: first" needs a counter rather than an assumption. ``dispatched`` moves when
    #: the read thread queues a command, ``applied`` when one has finished, and a
    #: message remembers how many commands preceded it (see `_wait_for_commands`).
    dispatched: int = 0
    applied: int = 0
    command_lock: threading.Lock = field(default_factory=threading.Lock)
    #: What the binding was each time a command finished, newest last, keyed by
    #: ``applied``. See `_binding`: a message has to be answered by the settings
    #: that were in effect once the commands *before* it had landed — not by
    #: whatever the store holds by the time the worker gets around to reading it.
    marks: list[tuple[int, DingTalkConfig]] = field(default_factory=list)
    #: Peers with a "still working" note already queued or on its way. One note per
    #: peer at a time: three questions sent into the same busy turn do not need
    #: three identical replies, and they would queue up in front of `/use`.
    noted: set[str] = field(default_factory=set)
    #: The newest reply address seen for each conversation, keyed by peer:
    #: ``(msg_id, sessionWebhook)``. DingTalk hands out one address per message and
    #: takes it away after a while, while a wait this long (see ``FOLLOW_SECONDS``)
    #: can outlive the address the question arrived on. Any later message from the
    #: same conversation carries a live one, and answering there reaches the same
    #: chat — so the freshest address wins when the answer finally exists.
    fresher: dict[str, tuple[str, str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # ``applied == 0`` means "no command has ever been dispatched here", and the
        # binding at that moment is the one this generation was built with. Seated
        # as a mark so that a message with no command before it can never pick up a
        # `/use` that arrived *after* it (see `_binding`).
        self.marks.append((0, self.config))


class DingTalkChannel:
    """The process-side owner of one Stream connection.

    Two threads, one job each: the read thread acknowledges frames (3-second
    budget) and the worker talks to the agent (minutes). Nothing slow ever runs
    on the read thread, which is the one invariant this protocol actually needs.
    """

    def __init__(
        self,
        store: DingTalkStore,
        registry: Any,
        sessions: Any,
        *,
        user_agent: str = "",
        assistant_link: "assistant.Link | None" = None,
    ) -> None:
        self.store = store
        self.registry = registry
        self.sessions = sessions
        self.user_agent = user_agent or "open-agent-control-panel"
        #: Where the panel's own assistant lives, or ``None`` when this deployment
        #: has none. Held on the channel instead of read per message: the address
        #: is process-level, and a binding that reached somewhere other than the
        #: drawer would be two assistants wearing one name.
        self.assistant_link = assistant_link
        #: Per-chat history for the assistant — **this process's memory only**.
        #: ``dingtalk.json`` is documented as holding no conversation, and growing
        #: it here would make that sentence false.
        self.assistant_history: dict[str, list[tuple[str, str]]] = {}
        self._status_lock = threading.Lock()
        self._status: dict[str, str] = {"state": OFF, "detail": "", "since": iso()}
        # One lock around start/stop. A double-clicked "save" must not leave two
        # generations connected with only the last one reachable from `self`.
        self._lock = threading.RLock()
        self._generation: _Generation | None = None
        self._thread: threading.Thread | None = None
        self._worker: threading.Thread | None = None
        self._commands_thread: threading.Thread | None = None
        #: What each template has proven to the platform, keyed by template id:
        #: ``True`` = an AI card that ends with a streaming frame, ``False`` = an
        #: ordinary card that arrives as its final state. **Unknown is absent**,
        #: and unknown is not "no": see `_streams` and `_progress`. The platform is
        #: the judge — nobody can tell which kind a template is by looking at its
        #: id — and the answer outlives a reconnect, because the template did.
        self._stream_state: dict[str, bool] = {}
        self._stream_lock = threading.Lock()

    # -- lifecycle -----------------------------------------------------

    def status(self) -> dict[str, str]:
        """Where the channel stands, in one word plus an optional reason."""
        with self._status_lock:
            return dict(self._status)

    def apply(self, config: DingTalkConfig | None = None) -> None:
        """(Re)start from the saved settings; safe to call while running.

        Saving is the only way settings change, and every save lands here: a
        channel that kept the old credentials until the next restart would make
        the settings page lie about what is in effect.
        """
        with self._lock:
            self.stop()
            current = config if config is not None else self.store.get()
            if not current.enabled:
                self._set_status(OFF)
                return
            if not current.ready:
                self._set_status(INCOMPLETE, missing_fields(current))
                return
            if not available():
                self._set_status(UNSUPPORTED)
                return
            gen = _Generation(
                stop=threading.Event(),
                busy=threading.Event(),
                work=queue.Queue(maxsize=16),
                # Commands and "still working" notes: cheap, must not wait behind
                # a turn, and must not block the read thread either (it owes an
                # ack in 3s).
                commands=queue.Queue(),
                config=current,
            )
            self._generation = gen
            self._set_status(CONNECTING)
            self._worker = threading.Thread(
                target=self._work, args=(gen,), name="oacp-dingtalk-work", daemon=True
            )
            self._commands_thread = threading.Thread(
                target=self._commands_loop, args=(gen,), name="oacp-dingtalk-cmd", daemon=True
            )
            self._thread = threading.Thread(
                target=self._run, args=(gen,), name="oacp-dingtalk", daemon=True
            )
            self._worker.start()
            self._commands_thread.start()
            self._thread.start()

    def stop(self) -> None:
        """Stop this generation's threads; the socket loop ends on its read timeout."""
        with self._lock:
            gen = self._generation
            self._generation = None
            if gen is not None:
                gen.stop.set()
                for box in (gen.work, gen.commands):
                    try:
                        box.put_nowait(None)
                    except queue.Full:
                        pass
            # The socket is **not** closed from here: the sync client is not
            # thread-safe, and `recv` already wakes every second to look at
            # `stop` — closing it here would race with the read loop's own
            # send/recv, which is exactly what `RECV_SECONDS` exists to avoid.
            for thread in (self._thread, self._worker, self._commands_thread):
                if thread is not None and thread.is_alive():
                    thread.join(timeout=5.0)
            self._thread = None
            self._worker = None
            self._commands_thread = None

    def _set_status(self, state: str, detail: str = "") -> None:
        with self._status_lock:
            if state == self._status.get("state"):
                self._status["detail"] = detail
                return
            self._status = {"state": state, "detail": detail, "since": iso()}

    # -- connection ----------------------------------------------------

    def _run(self, gen: _Generation) -> None:
        try:
            from websockets.exceptions import ConnectionClosed
            from websockets.sync.client import connect  # the optional extra
        except ImportError:
            # `available()` already checked, but an install can be older than the
            # sync client. Report it instead of dying with the status stuck on
            # "connecting" and nothing in the UI to explain it.
            self._set_status(UNSUPPORTED)
            log.warning("websockets.sync is not importable; the DingTalk channel cannot connect")
            # Nothing will run on this generation: end it, or the worker and the
            # command thread it started keep polling empty queues until the next
            # save. They exit on `stop`, and this is a stop.
            gen.stop.set()
            return

        backoff = 5.0
        while not gen.stop.is_set():
            config = self.store.get()
            if not config.ready:
                # Same guard as the ONLINE / DENIED / ERROR writes below: a save
                # that already replaced this generation has said what the channel
                # is doing, and a departing thread must not paint over it.
                if gen.stop.is_set():
                    return
                self._set_status(INCOMPLETE, missing_fields(config))
                gen.stop.set()
                return
            # Kept in a local so a failure can redact it: `connect` builds its own
            # messages out of the URI below, and that URI carries this ticket.
            ticket = ""
            try:
                connection = self._open(config)
                # `_open` blocks for its own timeout, and `stop()` only waits a few
                # seconds. A generation that was stopped (or replaced by the next
                # save) must not report ONLINE for a channel that is not — nothing
                # would correct that status until somebody saves again.
                if gen.stop.is_set():
                    break
                ticket = str(connection["ticket"])
                uri = f"{connection['endpoint']}?ticket={quote(ticket, safe='')}"
                with connect(
                    uri,
                    open_timeout=15,
                    ping_interval=30,
                    ping_timeout=20,
                    close_timeout=3,
                    max_size=None,
                ) as socket_:
                    # `connect` blocks for its own timeout too, so this generation
                    # may have been stopped while it was dialling. Reporting ONLINE
                    # here would also mask a later ERROR/DENIED from the generation
                    # that replaced it. `break` leaves the `with` and closes.
                    if gen.stop.is_set():
                        break
                    backoff = 5.0
                    self._set_status(ONLINE)
                    self._read(socket_, gen)
            except Denied as exc:
                # Wrong credentials: the platform says so, and only a person can
                # fix it. Backing off forever would hide the reason in a log.
                # `_open` blocks for its own timeout, so a generation that a save
                # has already replaced can still be inside it — and its refusal
                # must not be painted over the replacement's status (same reason
                # as the ONLINE guard above).
                if gen.stop.is_set():
                    return
                self._set_status(DENIED, str(exc))
                log.warning("dingtalk refused the credentials: %s", exc)
                # The read thread is the only one that could ever recover here, and
                # it is leaving: wind the worker and command threads down with it.
                gen.stop.set()
                return
            except (ConnectionError, ConnectionClosed) as exc:
                # The platform asking for a reconnect (a rolling deploy, load
                # shedding) is not a failure: the channel is connecting, and it will
                # be connecting again in a moment. Flashing "连不上" for it would
                # report a problem nobody can act on.
                #
                # Two shapes, because the client does not raise the builtin for its
                # own closure: `ConnectionClosed` descends from `WebSocketException`,
                # not from `ConnectionError`, and it is what `recv`/`send` raise when
                # the platform hangs up. Catching only the builtin meant the very
                # case this branch exists for fell through to ERROR below.
                if gen.stop.is_set():
                    break
                self._set_status(CONNECTING)
                log.info("dingtalk asked for a reconnect: %s", redact(str(exc), ticket))
            except Exception as exc:  # noqa: BLE001 - one connection, many failure shapes
                if gen.stop.is_set():
                    break
                reason = redact(str(exc), ticket)
                self._set_status(ERROR, f"{type(exc).__name__}: {reason}")
                log.warning("dingtalk connection failed: %s", reason)
            if gen.stop.wait(backoff):
                break
            backoff = min(backoff * 2, 60.0)

    def _open(self, config: DingTalkConfig) -> dict[str, Any]:
        """Buy one Stream endpoint with the two credentials."""
        headers = {"user-agent": self.user_agent}
        payload = open_payload(config.client_id, config.client_secret, ua=self.user_agent)
        response = httpx.post(OPEN_CONNECTION_API, json=payload, headers=headers, timeout=15.0)
        if response.status_code in (400, 401, 403):
            # This request *is* the two credentials, so its refusal may quote them
            # back (`invalidClientId: <the id you sent>`). The reason is what a
            # person has to act on and stays; neither credential reaches the
            # settings page (`status.detail`) or the log.
            reason = redact(response.text[:200], config.client_secret)
            raise Denied(f"HTTP {response.status_code}: {redact(reason, config.client_id)}")
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or not data.get("endpoint") or not data.get("ticket"):
            # The payload **is** a credential — it carries the Stream ticket — and
            # this message lands in `status.detail`, which the settings page shows.
            # So it says what is wrong, never what came back.
            raise RuntimeError("the connection endpoint answered without an endpoint and a ticket")
        return data

    def _read(self, socket_: Any, gen: _Generation) -> None:
        while not gen.stop.is_set():
            try:
                raw = socket_.recv(timeout=RECV_SECONDS)
            except TimeoutError:
                continue
            try:
                frame = json.loads(raw)
            except (TypeError, ValueError):
                log.warning("dingtalk sent a frame that is not JSON; ignored")
                continue
            if not isinstance(frame, dict):
                continue
            action = parse_frame(frame)
            if action == "disconnect":
                raise ConnectionError("the platform asked for a reconnect")
            if action != "ack":
                continue
            headers = _frame_headers(frame)
            socket_.send(
                json.dumps(
                    ack_payload(str(headers.get("messageId") or ""), str(headers.get("topic") or "")),
                    ensure_ascii=False,
                )
            )
            data = frame.get("data")
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except ValueError:
                    log.warning("dingtalk callback data is not JSON; ignored")
                    continue
            if not isinstance(data, dict):
                continue
            message = parse_callback(data)
            if message is None:
                continue
            self._dispatch(message, gen)

    # -- dispatch ------------------------------------------------------

    def _remember_address(self, message: dict[str, Any], gen: _Generation) -> None:
        """Note the reply address this message came with — the freshest per peer.

        Cheap on purpose (one dict write under a lock this thread already takes):
        it runs for **every** inbound message, including the ones answered with a
        "still working" note, because those are exactly the messages that carry a
        live address while an old turn is still running.
        """
        peer = str(message.get("peer_id") or "")
        webhook = str(message.get("reply_token") or "")
        if not peer or not webhook:
            return
        with gen.command_lock:
            # Pop first, then insert: re-assigning an existing key does not move it to
            # the end of the dict, so eviction below would drop the *oldest first
            # seen* peer — exactly the long, active conversation whose address
            # refresh this map exists to keep. Same dance as `DingTalkStore.set_peer`.
            gen.fresher.pop(peer, None)
            gen.fresher[peer] = (str(message.get("msg_id") or ""), webhook)
            if len(gen.fresher) > FRESH_PEERS:
                gen.fresher.pop(next(iter(gen.fresher)))

    def _with_fresh_webhook(
        self, message: dict[str, Any], gen: _Generation
    ) -> dict[str, Any]:
        """The same message, sent through the newest address known for its chat.

        A ``sessionWebhook`` is a *reply* address, handed out per message and taken
        away after a while. An answer that took hours can be ready after the
        address the question arrived on is gone — and a reply the platform refuses
        is an answer that never reached the person who waited for it. A later
        message from the same conversation (DingTalk sends one when somebody asks
        "还没好?") carries a fresh address for that same chat, so it is used
        instead. The message's own address is kept when it is the freshest, and a
        refusal is still reported rather than swallowed.
        """
        peer = str(message.get("peer_id") or "")
        if not peer:
            return message
        with gen.command_lock:
            known = gen.fresher.get(peer)
        if not known:
            return message
        msg_id, webhook = known
        if not webhook or msg_id == str(message.get("msg_id") or ""):
            return message
        fresh = dict(message)
        fresh["reply_token"] = webhook
        return fresh

    def _dispatch(self, message: dict[str, Any], gen: _Generation) -> None:
        """Decide here, work elsewhere — **nothing on this thread may block**.

        This runs on the read thread, and the platform gives three seconds for the
        ack of the *next* frame. So commands and the "still working" note go to the
        command thread (a `/use` must not wait behind a four-minute answer), and
        agent work goes to the worker. A slow webhook on this thread would make
        DingTalk redeliver everything that arrived meanwhile.
        """
        self._remember_address(message, gen)
        command = commands.parse(message["text"])
        if command is not None:
            with gen.command_lock:
                gen.dispatched += 1
                need = gen.dispatched
            gen.commands.put((message, command, need))
            return
        if gen.busy.is_set():
            # A note, not a turn: nothing to order it against. At most one per peer
            # (see `_note_pending`): the queue is unbounded and every note costs one
            # webhook call on the same single thread `/use` runs on.
            if self._note_pending(gen, message):
                gen.commands.put((message, None, 0))
            return
        gen.busy.set()
        # How many commands arrived before this message: the worker waits for them
        # (bounded) before it answers, so a `/use` sent first is in effect first.
        with gen.command_lock:
            need = gen.dispatched
        # `busy` is the real gate: it is set here and only cleared once the answer
        # is out, and this runs on the single read thread — so at most one message
        # is ever queued and the bound cannot be reached today. The handler stays
        # as insurance, so a second producer added later degrades into the
        # "still busy" note instead of killing the read thread with Full.
        try:
            gen.work.put_nowait((message, need))
        except queue.Full:
            gen.busy.clear()
            gen.commands.put((message, None, 0))

    def _guard(self, gen: _Generation, message: dict[str, Any], action: Any) -> None:
        try:
            action()
        except Exception:  # noqa: BLE001 - an answer must never vanish silently
            log.exception("dingtalk command failed")
            self._reply(gen, message, "这边出错了，详情记在面板日志里。")

    def _commands_loop(self, gen: _Generation) -> None:
        """Run commands — and "still working" notes — off the read thread, in order.

        Each finished item moves ``gen.applied`` forward. That is what lets a
        message that was dispatched later know the commands before it have landed.
        """
        while not gen.stop.is_set():
            try:
                item = gen.commands.get(timeout=WORK_POLL)
            except queue.Empty:
                continue
            if item is None:
                return
            # `stop()` puts its sentinel *behind* whatever is already queued, so a
            # real item can still come out after it. This generation's credentials
            # are gone; answering with them would be worse than dropping the note.
            if gen.stop.is_set():
                return
            message, command, need = item
            try:
                if command is None:
                    self._reply(gen, message, BUSY_TEXT)
                else:
                    self._guard(gen, message, lambda: self._command(gen, message, command))
            finally:
                # Only a **note** clears the peer's marker: the marker exists to stop
                # a second note, and a command never set one. Clearing it for every
                # item let a `/use` (or any command) arriving between two messages
                # discard it, so a third message could queue a second identical
                # "still working" note — the duplication `_note_pending` exists to
                # prevent.
                if command is None:
                    self._note_done(gen, message)
                self._applied(gen, need)

    def _work(self, gen: _Generation) -> None:
        # `stop` also ends this loop: whatever is still queued is dropped on
        # purpose — the credentials that would answer it are already gone.
        while not gen.stop.is_set():
            try:
                item = gen.work.get(timeout=WORK_POLL)
            except queue.Empty:
                continue
            if item is None or gen.stop.is_set():
                return
            message, need = item
            try:
                self._wait_for_commands(gen, need)
                self._answer(message, gen, need)
            except Exception:  # noqa: BLE001
                log.exception("dingtalk message failed")
                self._reply(gen, message, "这边出错了，详情记在面板日志里。", error=True)
            finally:
                gen.busy.clear()

    def _note_pending(self, gen: _Generation, message: dict[str, Any]) -> bool:
        """Whether this message gets a busy note → record that its peer has one."""
        peer = str(message.get("peer_id") or "")
        with gen.command_lock:
            if peer in gen.noted:
                return False
            gen.noted.add(peer)
            return True

    def _note_done(self, gen: _Generation, message: dict[str, Any]) -> None:
        """This peer's note is out (or dropped): its next message may be told again."""
        with gen.command_lock:
            gen.noted.discard(str(message.get("peer_id") or ""))

    def _applied(self, gen: _Generation, need: int) -> None:
        """Mark every command up to ``need`` as finished — the barrier messages wait on.

        The binding as of that moment is recorded with it: this is the only place
        that knows both facts at once, and it is what lets a message be answered
        with the settings that preceded it (see `_binding`).
        """
        # Read the binding **before** taking the lock: `store.get()` waits on the
        # store's own lock, and a save holds that across a temp file, an fsync and a
        # rename. `command_lock` is also taken by the read thread, whose one hard
        # requirement is to acknowledge within three seconds — so the read thread
        # must never queue up behind a settings write. Marks are appended by this
        # thread alone, so taking the snapshot a moment early costs nothing.
        config = self.store.get()
        with gen.command_lock:
            gen.applied = max(gen.applied, int(need or 0))
            gen.marks.append((gen.applied, config))
            del gen.marks[:-BINDING_MARKS]

    def _binding(self, gen: _Generation, need: int) -> DingTalkConfig:
        """The settings in effect once the commands before this message landed.

        Reading the live store in `_answer` was a race with the command thread: a
        `/use` dispatched *after* this message can reach `store.update` before that
        read, and then a question the person sent first is answered by the agent
        they switched to afterwards — the very mix-up the barrier exists to stop.
        The marks only ever hold state that came *before* the barrier, so this
        cannot pick up a later command; with no mark to go on it falls back to the
        live binding, which is what the channel did before.
        """
        with gen.command_lock:
            for mark, config in gen.marks:
                if mark >= int(need or 0):
                    return config
        return self.store.get()

    def _wait_for_commands(self, gen: _Generation, need: int) -> None:
        """Wait (bounded) until the commands dispatched before this message landed.

        Commands and messages run on two threads so a ``/use`` never waits behind a
        four-minute answer. The price is that they could otherwise be *applied* out
        of order: a message sent right after ``/use`` could be answered by the agent
        ``/use`` was replacing, even though ``/use`` arrived first. ``need`` is the
        number of commands dispatched before this message; until that many have
        been applied, this turn has not started yet.

        Bounded on purpose: a command that hangs must not swallow the message — the
        person would get silence instead of an answer, which is the worse failure.
        """
        deadline = time.monotonic() + COMMAND_WAIT
        while not gen.stop.is_set() and time.monotonic() < deadline:
            with gen.command_lock:
                if gen.applied >= int(need or 0):
                    return
            time.sleep(0.02)

    # -- commands ------------------------------------------------------

    def _command(self, gen: _Generation, message: dict[str, Any], command: dict[str, str]) -> None:
        if command["name"] == commands.HELP:
            self._reply(gen, message, commands.help_text())
            return
        agents = self._agents()
        if command["name"] == commands.LIST:
            self._reply(gen, message, commands.list_text(agents, self.store.get().agent_id))
            return
        agent_id, problem = commands.resolve(agents, command["arg"])
        if problem:
            self._reply(gen, message, problem)
            return
        # Narrow update: the worker records `peers` at the end of every turn, and
        # a whole-snapshot write here would drop the mapping that landed between.
        self.store.update(agent_id=agent_id)
        name = next((commands.label(agent) for agent in agents if str(agent.get("id")) == agent_id), agent_id)
        self._reply(gen, message, f"已切到「{name}」，下一条消息就归它了。")

    def _agents(self) -> list[dict[str, Any]]:
        """Every agent in the panel, not just the first page.

        The registry pages at 100. A `/list` that stopped there would tell
        somebody "没找到" about an agent they can see in the browser, so the
        cursor is followed to the end (with a cap, so a broken cursor cannot spin
        forever).
        """
        items: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(AGENT_PAGES):
            try:
                page = self.registry.list_agents(limit=AGENT_PAGE_SIZE, cursor=cursor, full=False)
            except Exception as exc:  # noqa: BLE001 - an empty list is a truthful answer
                log.warning("dingtalk could not list agents: %s", exc)
                # `break`, not `return`: the panel's own assistant needs no registry
                # access at all, so a registry hiccup must not make it disappear from
                # /list — where the person bound to it would read "已不在面板里".
                break
            items.extend(page.get("items") or [])
            cursor = page.get("nextCursor")
            if not cursor:
                break
        if self.assistant_here():
            # **Last**, not first: `/use 2` must keep meaning the second agent
            # people already see. Inserting at the top would renumber every one of
            # them, and somebody's muscle memory is not worth a nicer ordering.
            items.append(assistant.record())
        return items

    def assistant_here(self) -> bool:
        """Whether the panel's own assistant can answer in this process.

        Three facts, all required: a binding was configured (``--no-agent`` clears
        it), the ``aaas`` caller exists, and an address was given. Anything missing
        and the entry is **absent** rather than present-and-dead — an honest
        absence beats a button that cannot work.

        Public because the settings API asks the same question: a form that offered
        a target the channel never lists would be two answers to one question.
        """
        return (
            self.assistant_link is not None
            and assistant.available()
            and assistant.is_url(self.assistant_link.url)
        )

    def _assistant_tools(self) -> list[Any]:
        """The read-only windows declared to the model for this turn.

        Built per call rather than cached: the tools close over live services, and
        a cached copy would hand a model a registry that a panel restart replaced.
        """
        return assistant.tools(self.registry, self.sessions)

    # -- one message ---------------------------------------------------

    def _answer(self, message: dict[str, Any], gen: _Generation, need: int = 0) -> None:
        # The **binding** is the one that was in effect once the commands arriving
        # before this message had landed (`_binding`) — a `/use` sent *afterwards*
        # is for the next message, not this one. The credentials are not read live
        # at all — those belong to the generation that took the message in, so a
        # card is never bought with a token minted from settings that replaced
        # the connection under it (see `_Generation.config`).
        binding = self._binding(gen, need)
        agent_id = binding.agent_id
        if not agent_id:
            self._reply(gen, message, NO_AGENT_TEXT)
            return
        if assistant.is_ours(agent_id):
            # A different kind of turn: no A2A task, no panel session, no files.
            # Handled **before** the progress card — an assistant turn is seconds,
            # and a card opening for every question would be noise that then has
            # to be closed.
            self._ask_assistant(message, gen)
            return
        # "处理中…" goes out **before** the agent starts, not with the answer:
        # the minutes in between are the whole point of it.
        self._progress(gen, message)
        key = peer_key(str(message.get("peer_id") or ""), agent_id)
        try:
            # The **session map** is the opposite of the binding: bookkeeping, read
            # live. A mark's copy is frozen at the moment its command finished, so
            # using it would open a brand-new conversation for every message after
            # the first (`set_peer` writes land in the store, not in an old copy).
            attachments, notes, drop = self._fetch_media(gen, message)
            if notes:
                # The download happens here, before the panel sees the message,
                # because the panel takes one text + one set of files: a note
                # that arrives as a second message would be a second turn.
                message = dict(message)
                words = str(message.get("text") or "")
                all_lines = ([words] if words else []) + list(notes)
                message["text"] = "\n\n".join(all_lines).strip()
                # The person who sent the file is the one who needs to hear that
                # it did not come along. Telling the agent only would leave
                # somebody waiting for an answer about a picture nobody saw.
                # A note is not the answer: it must not consume the "处理中" card
                # the answer will finish. The track rides on `message`, and
                # `_send_card` pops it from whatever dict it is handed — so the
                # note goes out through a copy that does not carry it.
                note_message = dict(message)
                note_message.pop("card_track", None)
                self._reply(gen, self._with_fresh_webhook(note_message, gen), "\n".join(notes))
            session = self._converse(
                agent_id, self.store.get().peers.get(key, ""), message, attachments, drop
            )
            session, why = self._settle(session, gen)
        except PanelError as exc:
            # The words come from the panel's own catalog, so the person reads
            # the same sentence the browser would show — in Chinese.
            self._reply(
                gen,
                message,
                f"没能交给智能体：{error_text(exc.code, 'zh', **exc.params)}",
                # A turn that never reached the agent is a failed turn: the card
                # has to end in its error state, not in the "done" one.
                error=True,
            )
            return
        # `_settle` can take minutes while `stop()` joins for five seconds, so this
        # worker may already have been replaced — and the newer generation may have
        # recorded a fresher session for the same peer. A stale write would send
        # that person's next message back into the old conversation.
        if self._generation is gen and not gen.stop.is_set():
            try:
                self.store.set_peer(key, str(session["id"]))
            except OSError as exc:
                # Bookkeeping: the next message opens a fresh conversation instead
                # of continuing this one. Losing the map costs a round trip; losing
                # the answer would report a turn as failed that actually succeeded.
                log.warning("dingtalk could not record the peer mapping: %s", exc)
        if why == _STOPPED:
            # The credentials that would answer this are gone — the settings were
            # saved again, or the panel is shutting down. Nothing true can be said
            # to this person with them, so the turn is dropped. A card already in
            # the chat is another matter: it keeps turning until somebody ends it,
            # and ending it is still possible with the token in hand.
            self._close_pending(gen, message)
            return
        answer = answer_of(session)
        files, refused = answer_files(session)
        # `failed` = this turn will not produce words. The card has to end in its
        # error state then; leaving it on "处理中" is a claim that is not true.
        failed = False
        if not answer and not files and not refused:
            if why == _LONG:
                # Still running when the valve opened: one true sentence about how
                # long it has run and that this channel stopped watching. It points
                # nowhere — "look in the panel" is the brush-off this path exists
                # to replace, and it is no truer after a day than after five
                # minutes.
                answer = long_text()
            elif why == _LOST:
                failed = True
                answer = LOST_TEXT
            elif why == _GONE:
                failed = True
                answer = GONE_TEXT
            else:
                # The turn is over and left nothing this person can read.
                failed = True
                answer = NO_ANSWER_TEXT
        elif answer:
            # Words, and maybe files after them. The note names only what will
            # *not* arrive: what does arrive needs no announcement.
            note = media_note([], refused) if refused else ""
            answer = f"{answer}\n\n{note}".strip() if note else answer
        else:
            # The files **are** the answer. Saying so beats "（这一轮没有回答）"
            # on a turn that plainly answered, and the sending below is what
            # stops this sentence from being the brush-off it replaces.
            answer = media_note(files, refused)
            failed = not files
        fresh = self._with_fresh_webhook(message, gen)
        self._reply(gen, fresh, answer, error=failed)
        if files:
            _sent, why = self._send_files(gen, fresh, files)
            if why:
                # A file that did not arrive is a fact the person needs: the
                # sentence above promised them, so one line says which fell out.
                self._reply(gen, fresh, f"（{'；'.join(why)}）")

    # -- the panel's own assistant -------------------------------------

    def _ask_assistant(self, message: dict[str, Any], gen: _Generation) -> None:
        """Answer this message with the panel's own assistant: one headless turn.

        Three differences from an A2A turn, each said out loud instead of papered
        over: the assistant has no panel session (its history is this process's
        memory), it takes words only, and it carries two read-only windows into the
        panel rather than the drawer's browser capabilities (``oacp.assistant``).
        """
        link = self.assistant_link
        if link is None or not assistant.available():
            self._reply(gen, message, ASSISTANT_OFF_TEXT)
            return
        # `has_media`, not `media`: the module-level `media` is the attachment
        # policy (`media.IMAGE_TYPES`), and shadowing it here would turn the next
        # use of it into an UnboundLocalError instead of a readable failure.
        #
        # The brackets matter on their own: `extract_text` writes one for message
        # kinds that produce no descriptor at all (`video` → `[视频]`, a voice note
        # with no transcript → `[语音]`, a picture whose payload had no
        # `downloadCode` → `[图片]`). Those stand-ins are about bytes this path
        # never sends either, so a media check that only looked at `media` would
        # send them to the model as the question.
        has_media = bool(message.get("media")) or bool(
            _PLACEHOLDERS.search(str(message.get("text") or ""))
        )
        if has_media:
            # Said **before** the answer, like the A2A path says it: the person who
            # sent the picture is the one who needs to know it did not come along.
            self._reply(gen, message, ASSISTANT_MEDIA_TEXT)
        words = str(message.get("text") or "").strip()
        if has_media:
            # `extract_text` fills a bracket for every file that arrived without
            # words of its own, so a caption-less picture really does carry text.
            # Those bytes are not coming along: letting the bracket become the
            # question would ask a model about something it never received — right
            # after the note said so — and keep the stand-in as this chat's history.
            words = drop_placeholders(words, None).strip()
        if not words:
            # Media-only message: the note above already answered it. A message
            # with neither words nor media never reaches this worker.
            return
        key = peer_key(str(message.get("peer_id") or ""), assistant.ID)
        known = self.store.get().peers.get(key, "")
        result = assistant.answer(
            link,
            words,
            functions=self._assistant_tools(),
            history=self.assistant_history.get(key, []),
            session_id=known,
        )
        if result.session_lost:
            # The one failure worth a second attempt: a session this side remembers
            # and the server has forgotten (it restarted). A refused connection or
            # a timeout is **not** retried — that spends the whole budget twice and
            # holds the channel's single worker away from every other chat.
            log.info("the assistant session %s was not resumed; opening a new one", known)
            result = assistant.answer(
                link,
                words,
                functions=self._assistant_tools(),
                history=self.assistant_history.get(key, []),
            )
        if result.problem:
            # `error=True`: a turn that produced nothing must not end a card in
            # its "done" state, and the sentence names what actually went wrong.
            self._reply(
                gen, self._with_fresh_webhook(message, gen), result.problem, error=True
            )
            return
        # A replaced generation may already hold a fresher history for this chat;
        # a stale write would make the next answer contradict the last one.
        if self._generation is gen and not gen.stop.is_set():
            self._remember_assistant(key, words, result.text, result.session)
        # The address the question arrived on can expire while an assistant turn
        # runs (a timeout is 180 s, and the retry can double it), so the answer goes
        # through the same refresh every other post-turn reply uses.
        self._reply(gen, self._with_fresh_webhook(message, gen), result.text or NO_ANSWER_TEXT)

    def _remember_assistant(self, key: str, asked: str, said: str, session: str) -> None:
        """Keep this chat's side of the conversation for the next turn's history.

        Trimmed through `assistant.trim`, so one enormous message and fifty short
        ones cost the same: what protects the model's context is the character cap.
        """
        # Pop first, then insert: re-assigning an existing key does not move it
        # to the end, so a chat that keeps talking would keep its original slot at
        # the front of the dict — and be the first evicted. Same dance as
        # `_remember_address`. A turn that produced no words keeps no entry either.
        pairs = list(self.assistant_history.pop(key, []))
        if said:
            pairs.extend([("user", asked), ("assistant", said)])
        if pairs:
            self.assistant_history[key] = assistant.trim(pairs)
        if session:
            try:
                self.store.set_peer(key, session)
            except OSError as exc:
                # Bookkeeping only: the next message opens a fresh conversation
                # instead of continuing this one. Losing the map costs nothing the
                # person can see; losing the answer would.
                log.warning("dingtalk could not record the assistant session: %s", exc)
        while len(self.assistant_history) > ASSISTANT_PEERS:
            self.assistant_history.pop(next(iter(self.assistant_history)))

    def _converse(
        self,
        agent_id: str,
        session_id: str,
        message: dict[str, Any],
        attachments: list[dict[str, Any]] | None = None,
        drop: list[bool] | None = None,
    ) -> dict[str, Any]:
        """Send this into the existing conversation, or open a new one.

        ``attachments`` are the files downloaded for this message, in the shape
        the panel's API takes (``{"data": base64, "mime", "name"}``). They are
        handed over as they are: sniffing, storing and the card's
        ``accepts_images`` check all live in ``SessionService`` already, and a
        second opinion here is how the two drift apart.
        """
        text = str(message.get("text") or "")
        sending = list(attachments or [])
        if sending:
            # The files speak for themselves now, so the bracket that stood in
            # for them goes: one message, not the same one twice. `drop` is what
            # `_fetch_media` saw arrive, bracket by bracket.
            text = drop_placeholders(text, drop)
        if session_id:
            try:
                return self.sessions.send(session_id, text, attachments=sending or None)
            except PanelError as exc:
                if sending and attachment_refusal(exc.code):
                    # `agent_no_image_input` refuses *pictures*: a text file in the
                    # same message is still welcome, and dropping it alongside them
                    # made a staged `.txt` unsendable.
                    keep = (
                        [
                            item
                            for item in sending
                            if str(item.get("mime") or "") not in media.IMAGE_TYPES
                        ]
                        if exc.code == "agent_no_image_input"
                        else []
                    )
                    if keep:
                        log.info(
                            "dingtalk agent %s refused the pictures (%s); sending the rest",
                            agent_id,
                            exc.code,
                        )
                        try:
                            return self.sessions.send(
                                session_id,
                                refused_note(text, exc.code) if text.strip() else "",
                                attachments=keep,
                            )
                        except PanelError as again:
                            # A second refusal is about the files that were left,
                            # not the ones already dropped: the words still go.
                            log.info(
                                "dingtalk agent %s refused the rest as well (%s)",
                                agent_id,
                                again.code,
                            )
                            if not text.strip():
                                raise again from exc
                    if text.strip():
                        # Nothing but pictures was refused: the words still reach
                        # the agent, and one sentence says what did not.
                        log.info(
                            "dingtalk agent %s refused the files (%s); sending words only",
                            agent_id,
                            exc.code,
                        )
                        try:
                            return self.sessions.send(
                                session_id, refused_note(text, exc.code), attachments=None
                            )
                        except PanelError as again:
                            if attachment_refusal(again.code):
                                # A refusal is not a dead conversation, and opening a
                                # new one would meet the same refusal: the panel's
                                # own sentence is the whole truth.
                                raise again from exc
                            # The conversation itself is gone (deleted in the panel,
                            # agent removed). Falling through opens a new one,
                            # exactly as an error on the first send does — escaping
                            # here would cost the person their message.
                            log.info(
                                "dingtalk session %s unusable on the retry (%s); opening a new one",
                                session_id,
                                again.code,
                            )
                    else:
                        # No words, and nothing the agent will take: there is no
                        # text-only conversation to open. `_answer` says what the
                        # panel said, which is the whole truth here.
                        raise
                # Deleted in the panel, or the agent behind it was removed. Neither
                # is worth quoting into the chat: the useful outcome is a new
                # conversation, and the old one is already gone where it went.
                log.info("dingtalk session %s unusable (%s); opening a new one", session_id, exc)
        title = f"钉钉 · {str(message.get('display') or '').strip()}".strip()[:80]
        try:
            return self.sessions.create(
                agent_id, text=text, attachments=sending or None, title=title
            )
        except PanelError as exc:
            # A new conversation sends its first message for us, so it meets the
            # same refusal — and the words must still reach an agent that takes
            # no pictures, exactly as they do in a conversation already open.
            # Without words there is nothing to fall back *to*: fabricating a
            # sentence would put words in this person's mouth and spend a turn on
            # them. The refusal then reaches `_answer`, which says it in the
            # panel's own words.
            if not sending or not attachment_refusal(exc.code):
                raise
            keep = (
                [item for item in sending if str(item.get("mime") or "") not in media.IMAGE_TYPES]
                if exc.code == "agent_no_image_input"
                else []
            )
            if keep:
                log.info(
                    "dingtalk agent %s refused the pictures (%s); opening with the rest",
                    agent_id,
                    exc.code,
                )
                try:
                    return self.sessions.create(
                        agent_id,
                        text=refused_note(text, exc.code) if text.strip() else "",
                        attachments=keep,
                        title=title,
                    )
                except PanelError as again:
                    log.info(
                        "dingtalk agent %s refused the rest as well (%s)", agent_id, again.code
                    )
                    if not text.strip():
                        raise again from exc
            if not text.strip():
                raise
            log.info("dingtalk agent %s refused the files (%s); opening text-only", agent_id, exc.code)
            return self.sessions.create(agent_id, text=refused_note(text, exc.code), title=title)

    # -- media ---------------------------------------------------------

    def _fetch_media(
        self, gen: _Generation, message: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], list[str], list[bool]]:
        """Download what this message carries → ``(attachments, notes, drop)``.

        On the worker, never on the read thread: a picture costs two HTTP calls,
        and the platform gives three seconds for the ack of the next frame.
        Every file that cannot come along becomes a sentence in ``notes`` —
        a picture that vanishes quietly leaves a person wondering whether it was
        ever sent.

        ``drop`` is one flag per *bracket* in the text, in the order the brackets
        appear: whether the bytes behind that bracket actually arrived. A failed
        download keeps its bracket, so its note has something to point at.
        """
        descriptors = [item for item in (message.get("media") or []) if isinstance(item, dict)]
        if not descriptors:
            return [], [], []
        notes: list[str] = []
        limit_bytes = limit_of(self.sessions, "max_image_bytes", INBOUND_BYTES)
        limit_count = limit_of(self.sessions, "max_images_per_message", INBOUND_MAX)
        if len(descriptors) > limit_count:
            notes.append(f"（这条消息带了 {len(descriptors)} 个文件，只取了前 {limit_count} 个）")
            descriptors = descriptors[:limit_count]
        robot = str(message.get("robot_code") or "") or gen.config.client_id
        deadline = time.monotonic() + MEDIA_TOTAL
        attachments: list[dict[str, Any]] = []
        drop: list[bool] = []
        for item in descriptors:
            # `finally` is what keeps `drop` aligned with the text: every way out
            # of this body — the successes and the four `continue`s below — records
            # one flag, and only for the descriptors that own a bracket.
            arrived = False
            try:
                name = str(item.get("name") or "").strip()
                label = name or ("图片" if str(item.get("kind") or "") == "image" else "文件")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    notes.append(f"（{label}没取完：这次取文件的时间到了）")
                    continue
                code = str(item.get("download_code") or "")
                data: bytes | None = None
                problem = media.SKIP_UNREACHABLE
                try:
                    url = self._download_url(gen, code, robot, timeout=remaining)
                    left = deadline - time.monotonic()
                    if url and left > 0:
                        data, problem = self._download_bytes(url, limit_bytes, timeout=left)
                    elif url:
                        # The code resolved, the budget did not survive it.
                        problem = _TIME_UP
                except httpx.TimeoutException as exc:
                    # The clock, not a dead address: `left` can be a fraction of a
                    # second once the code call has eaten the budget, and "the link
                    # expired" would send somebody chasing the wrong problem.
                    log.warning("dingtalk media download timed out: %s", exc)
                    problem = _TIME_UP
                except Exception as exc:  # noqa: BLE001 - one file is not worth the turn
                    log.warning("dingtalk media download failed: %s", exc)
                if data is None:
                    # A file that was too large never got downloaded, and one that
                    # ran out of time is not a broken address: "the address did not
                    # work" would send somebody chasing a problem that is not there.
                    why = _SKIP_WHY.get(
                        problem, "没取到：钉钉给的下载地址打不通，或者已经过期"
                    )
                    notes.append(f"（{label}{why}）")
                    continue
                # There is no declared type to go on: a DingTalk callback names a
                # file but never a MIME type, so the bytes decide. `intake` sniffs,
                # and what it found is what sorts image from document below.
                taken = media.intake(data, name=name, max_bytes=limit_bytes)
                prepared = taken.prepared
                if prepared is None:
                    reason = _SKIP_TEXT.get(str(taken.reason), "没法带上")
                    notes.append(f"（{label}{reason}）")
                    continue
                if prepared.mime not in media.IMAGE_TYPES and prepared.mime != media.TEXT_MIME:
                    # `intake` is the agent→panel policy and keeps documents too; a
                    # message from a **person** is held to `media.prepare`, which
                    # takes pictures and text only. Handing a PDF over would turn the
                    # whole message — words included — into a 415, so it is said here.
                    notes.append(f"（{label}发不过去：钉钉这边只收图片和文字文件）")
                    continue
                attachments.append(
                    {"data": prepared.b64, "mime": prepared.mime, "name": prepared.name}
                )
                arrived = True
            finally:
                if item.get("placeholder", True):
                    drop.append(arrived)
        return attachments, notes, drop

    def _download_url(
        self, gen: _Generation, code: str, robot: str, *, timeout: float = MEDIA_TIMEOUT
    ) -> str:
        """One ``downloadCode`` → the signed URL its bytes live behind."""
        if not code:
            return ""
        response = httpx.post(
            MESSAGE_FILES_API,
            json={"downloadCode": code, "robotCode": robot},
            headers=self._card_headers(self.access_token(gen)),
            timeout=timeout,
        )
        if response.status_code >= 400:
            log.warning(
                "dingtalk download code refused: HTTP %s %s",
                response.status_code,
                response.text[:200],
            )
            return ""
        try:
            payload = response.json()
        except ValueError:
            return ""
        if not isinstance(payload, dict):
            return ""
        for key in ("downloadUrl", "downLoadUrl", "download_url"):
            url = str(payload.get(key) or "").strip()
            if url:
                return url
        # A 200 with no address is the platform saying no in the body (an expired
        # code, the wrong robot): the panel log is the only place that reason can
        # survive, because the chat only gets "the address did not work".
        log.warning("dingtalk download code returned no URL: %s", str(response.text)[:200])
        return ""

    def _download_bytes(
        self, url: str, limit: int, *, timeout: float = MEDIA_TIMEOUT
    ) -> tuple[bytes | None, str]:
        """Fetch these bytes → ``(bytes, "")``, or ``(None, why)``.

        Streaming, because the download URL belongs to somebody else's CDN: read
        a 500 MB body into memory only to refuse it afterwards, and the size limit
        has bought nothing. Redirects are not followed — the URL is signed for one
        object, and chasing one would hand the request, and its signature,
        somewhere this channel never chose.
        """
        if not url:
            return None, media.SKIP_UNREACHABLE
        with httpx.stream("GET", url, timeout=timeout, follow_redirects=False) as response:
            # 3xx included: a redirect is not followed (see above), so its body
            # would be read as the file — and an HTML error page sniffs as text,
            # which `intake` would then keep as the attachment.
            if response.status_code >= 300:
                log.warning("dingtalk media URL answered HTTP %s", response.status_code)
                return None, media.SKIP_UNREACHABLE
            buffer = bytearray()
            # `timeout` reaches httpx as a per-chunk deadline, so a CDN that
            # trickles bytes just inside it would hold this channel's single
            # worker — and `gen.busy` — for as long as it likes. The budget is
            # for the whole body, so it is checked here, not handed over.
            deadline = time.monotonic() + timeout
            for chunk in response.iter_bytes(65536):
                buffer.extend(chunk)
                if len(buffer) > limit:
                    log.warning("dingtalk media exceeded %d bytes; not fetched", limit)
                    return None, media.SKIP_TOO_LARGE
                if time.monotonic() > deadline:
                    log.warning("dingtalk media read past its deadline; not fetched")
                    return None, _TIME_UP
            return (bytes(buffer), "") if buffer else (None, media.SKIP_BAD_DATA)

    def _upload(
        self, gen: _Generation, data: bytes, mime: str, name: str, *, timeout: float = MEDIA_TIMEOUT
    ) -> str:
        """Park these bytes at DingTalk → ``media_id`` ("" when refused).

        Only the panel's own copy goes out: this never fetches a URL an agent
        named, so a reply cannot turn this channel into a proxy for something
        nobody chose to store. ``type`` is the platform's two-bucket split, taken
        from the type sniffed when the bytes were accepted — never from a name.
        """
        kind = "image" if str(mime or "") in media.IMAGE_TYPES else "file"
        response = httpx.post(
            MEDIA_UPLOAD_API,
            params={"access_token": self.access_token(gen), "type": kind},
            files={"media": (str(name or "file"), data, str(mime or "application/octet-stream"))},
            headers={"user-agent": self.user_agent},
            timeout=timeout,
        )
        if response.status_code >= 400:
            log.warning(
                "dingtalk media upload refused: HTTP %s %s",
                response.status_code,
                response.text[:200],
            )
            return ""
        try:
            payload = response.json()
        except ValueError:
            return ""
        if not isinstance(payload, dict):
            return ""
        try:
            errcode = int(payload.get("errcode") or 0)
        except (TypeError, ValueError):
            errcode = 1
        if errcode != 0:
            log.warning("dingtalk media upload refused: %s", str(response.text)[:200])
            return ""
        return str(payload.get("media_id") or "").strip()

    def _send_files(
        self, gen: _Generation, message: dict[str, Any], files: list[dict[str, Any]]
    ) -> tuple[int, list[str]]:
        """Send this answer's files → ``(sent, failures)``; one failing costs one.

        Each file is read, parked and sent on its own: a picture that uploads
        fine must not be dropped because the next one is a type the platform will
        not take. ``failures`` is prose for the chat, because a missing file with
        no explanation reads as "sent".
        """
        webhook = str(message.get("reply_token") or "")
        if not webhook:
            return 0, ["没有回话地址，文件发不出去"]
        sent = 0
        failures: list[str] = []
        # The same budget as the inbound side, for the same reason: `gen.busy` is
        # held for all of `_answer`, so four files at two calls each could keep
        # this channel's single worker for minutes and answer everybody else with
        # the busy note. Whatever is left over is said in one sentence, not lost.
        deadline = time.monotonic() + MEDIA_TOTAL
        for index, item in enumerate(files):
            left = deadline - time.monotonic()
            if left <= 0:
                failures.append(f"还有 {len(files) - index} 个文件没时间发了")
                break
            name = str(item.get("name") or "").strip() or "文件"
            # The read belongs inside the same promise as the sending: this worker
            # shares the database with the one that answered, so a locked table, a
            # row without bytes or an id that is not a number are all real shapes
            # here — and any of them must cost one file, not the rest of the list.
            try:
                stored = self.sessions.attachment(int(item.get("id") or 0))
                payload = bytes(stored["data"]) if stored else b""
            except Exception as exc:  # noqa: BLE001 - one file must not sink the rest
                log.warning("dingtalk attachment %r could not be read: %s", item.get("id"), exc)
                failures.append(f"{name} 在面板里读不出来")
                continue
            if not stored or not payload:
                failures.append(f"{name} 在面板里已经没有了")
                continue
            mime = str(stored.get("mime") or "")
            picture = mime in media.IMAGE_TYPES
            try:
                media_id = self._upload(
                    gen, payload, mime, name, timeout=max(1.0, min(MEDIA_TIMEOUT, left))
                )
            except Exception as exc:  # noqa: BLE001 - one file must not sink the rest
                log.warning("dingtalk media upload failed: %s", exc)
                media_id = ""
            if not media_id:
                failures.append(f"{name} 没能上传到钉钉")
                continue
            body = image_body(media_id) if picture else file_body(media_id, name)
            left = deadline - time.monotonic()
            if left <= 0:
                failures.append(f"{name} 传上去了，但没时间发了")
                continue
            try:
                response = httpx.post(
                    webhook,
                    json=body,
                    headers={"user-agent": self.user_agent},
                    timeout=max(1.0, min(MEDIA_TIMEOUT, left)),
                )
            except Exception as exc:  # noqa: BLE001 - same rule as text replies
                log.warning("dingtalk media reply failed: %s", exc)
                failures.append(f"{name} 没能发出来")
                continue
            if response.status_code >= 400 or webhook_refused(response.text):
                log.warning(
                    "dingtalk media reply refused: HTTP %s %s",
                    response.status_code,
                    response.text[:200],
                )
                reason = refusal_reason(response.text)
                failures.append(f"{name} 钉钉没收" + (f"（{reason}）" if reason else ""))
                continue
            sent += 1
        return sent, failures

    def _settle(
        self, session: dict[str, Any], gen: _Generation
    ) -> tuple[dict[str, Any], str]:
        """Follow a running turn until the panel says it is over → ``(snapshot, why)``.

        Polling rather than waiting, because ``sessions.sync`` is a plain
        ``GetTask``: a turn that answers immediately costs zero extra calls, and
        a push callback from the agent lands in the same place.

        **No courtesy timeout.** The answer is what the person asked for, so the
        wait follows the turn's own verdict — ``sync`` no longer saying ``working``
        — however long that takes. Every way out is something other than "we got
        bored" (see the ``_ENDED`` / ``_STOPPED`` / ``_LOST`` / ``_LONG`` constants).

        A failed ``sync`` is **not** one of them: one unreachable call is a wobble
        (a restarted panel, a dropped connection), and treating it as the end used
        to turn a running turn into a placeholder. Only ``SYNC_FAILURES`` in a row
        is a verdict — the words are unreachable, which is a lost answer.
        """
        started = time.monotonic()
        deadline = started + FOLLOW_SECONDS
        failures = 0
        while session.get("state") == WORKING:
            if gen.stop.is_set():
                return session, _STOPPED
            if time.monotonic() >= deadline:
                return session, _LONG
            time.sleep(_poll_delay(time.monotonic() - started))
            try:
                session = self.sessions.sync(str(session["id"]))
            except PanelError as exc:
                if exc.code == "session_not_found":
                    # The conversation was deleted in the panel while the turn ran.
                    # Every later poll raises the same thing, so waiting cannot bring
                    # it back — and calling that "失去联系" would blame the network
                    # for what somebody did on purpose.
                    log.info("dingtalk session %s is gone; this turn is over", session.get("id"))
                    return session, _GONE
                failures += 1
                log.info(
                    "dingtalk could not sync this turn (%d/%d): %s",
                    failures,
                    SYNC_FAILURES,
                    exc,
                )
                if failures >= SYNC_FAILURES:
                    return session, _LOST
                continue
            failures = 0
        return session, _ENDED

    # -- reply ---------------------------------------------------------

    def _card_ready(self, config: DingTalkConfig) -> bool:
        """Whether a reply may go out as a card: the switch **and** a template."""
        return bool(config.card_mode and config.card_template_id)

    def _streams(self, template: str) -> bool:
        """Whether a delivered card still needs a streaming frame to show its text.

        Unknown counts as yes: an AI card shows nothing but "处理中" until that
        frame arrives, so *not* trying would hide the answer. The platform
        corrects us the first time a card turns out to be an ordinary one.
        """
        with self._stream_lock:
            return self._stream_state.get(template) is not False

    def _confirmed(self, template: str) -> bool:
        """Whether this template has already finished a card with a streaming frame."""
        with self._stream_lock:
            return self._stream_state.get(template) is True

    def _confirm_streaming(self, template: str) -> None:
        """Record a template that answered a finishing frame (it is an AI card)."""
        with self._stream_lock:
            self._stream_state[template] = True

    def _forget_streaming(self, template: str, status: Any) -> bool:
        """Record a template the platform refused to finish; True if that is why.

        Only 400 / 403 / 404: a wrong id, a template that is not an AI card, or a
        card ability that is not enabled. 401 is an expired token and 5xx is a
        wobble — filing either as "this template does not stream" would make a
        perfectly good AI card permanently one-shot, i.e. always spinning.
        """
        try:
            code = int(status or 0)
        except (TypeError, ValueError):
            code = 0
        if code not in (400, 403, 404):
            return False
        with self._stream_lock:
            self._stream_state[template] = False
        log.warning(
            "dingtalk card finish refused (HTTP %s): template %s is treated as "
            "not streamable from now on",
            code,
            template,
        )
        return True

    def access_token(self, gen: _Generation) -> str:
        """An app-level access token, cached until just before it expires.

        Not the Stream ``ticket`` — that one only opens the WebSocket. The card
        APIs are ordinary HTTP calls and want ``x-acs-dingtalk-access-token``.
        Bought with **this generation's** credentials: a save that already
        replaced them must not mint a token for a message that predates it.
        """
        with gen.token_lock:
            now = time.time()
            if gen.token and now < gen.token_until:
                return gen.token
            response = httpx.post(
                OAUTH_TOKEN_API,
                json={
                    "appKey": gen.config.client_id,
                    "appSecret": gen.config.client_secret,
                },
                timeout=REPLY_TIMEOUT,
            )
            if response.status_code >= 400:
                raise RuntimeError(f"accessToken HTTP {response.status_code}")
            data = response.json()
            token = str((data or {}).get("accessToken") or "")
            if not token:
                raise RuntimeError("accessToken 换不到")
            try:
                ttl = float((data or {}).get("expireIn") or 7200)
            except (TypeError, ValueError):
                ttl = 7200.0
            gen.token = token
            # A minute of slack, and never less than a minute of use: a token that
            # expires while the request is in flight is a card that fails once.
            gen.token_until = now + max(ttl - TOKEN_SLACK, 60.0)
            return token

    def _card_headers(self, token: str) -> dict[str, str]:
        return {
            "x-acs-dingtalk-access-token": token,
            "user-agent": self.user_agent,
        }

    def _deliver_card(
        self, gen: _Generation, message: dict[str, Any], text: str, token: str
    ) -> tuple[bool, dict[str, Any]]:
        """Put a card in the chat (**without** finishing it) → ``(ok, detail)``.

        The detail carries ``track`` — the ``outTrackId`` the finishing frame has
        to name. A missing template or conversation id is reported here rather
        than posted as a body the platform can only reject.
        """
        template = gen.config.card_template_id
        if not template:
            return False, {"error": "卡片模式要先填模版 ID"}
        group, space = card_target(message)
        if not space:
            return False, {"error": "卡片模式缺会话 id，报文里没有会话或发送者 id"}
        track = card_track_id(int(time.time() * 1000), secrets.token_hex(4))
        payload = card_body(
            text,
            template_id=template,
            track_id=track,
            space_id=space,
            robot_code=gen.config.client_id,
            group=group,
        )
        try:
            response = httpx.post(
                CARD_API, json=payload, headers=self._card_headers(token), timeout=REPLY_TIMEOUT
            )
        except Exception as exc:  # noqa: BLE001 - a failed reply is not fatal
            log.warning("dingtalk card delivery failed: %s", exc)
            return False, {"track": track, "error": f"卡片投放失败：{type(exc).__name__}"}
        info: dict[str, Any] = {
            "http": response.status_code,
            "body": response.text[:300],
            "track": track,
        }
        if response.status_code not in (200, 201, 204) or card_refused(response.text):
            return False, {**info, "error": f"卡片投放失败 HTTP {response.status_code}"}
        return True, info

    def _finalize_card(
        self,
        track: str,
        text: str,
        token: str,
        *,
        error: bool = False,
    ) -> tuple[bool, dict[str, Any]]:
        """Finish a delivered card with these words → ``(ok, detail)``.

        Success needs both: a 2xx **and** a body that does not say ``success:
        false``. A fresh ``guid`` per frame, for the reason ``card_finalize_body``
        gives.
        """
        payload = card_finalize_body(
            text, track_id=track, guid=secrets.token_hex(8), error=error
        )
        try:
            response = httpx.put(
                CARD_STREAM_API,
                json=payload,
                headers=self._card_headers(token),
                timeout=REPLY_TIMEOUT,
            )
        except Exception as exc:  # noqa: BLE001 - same rule: never raise at the caller
            log.warning("dingtalk card finish failed: %s", exc)
            return False, {"error": f"卡片收尾失败：{type(exc).__name__}"}
        info: dict[str, Any] = {"http": response.status_code, "body": response.text[:300]}
        ok = response.status_code in (200, 201, 204) and not card_refused(response.text)
        return ok, info

    def _progress(self, gen: _Generation, message: dict[str, Any]) -> None:
        """Say "working" with a card before the agent starts — nothing else.

        Only for a template that has **already** finished a card with a streaming
        frame. That is narrower than "not known to be ordinary" on purpose: an
        ordinary card is delivered as its final state, so a speculative
        "处理中…" in it would stay there forever with nothing left to overwrite it
        — and the only way to find out which kind a template is, is to send one
        card. So the first reply arrives as a card that already carries the
        answer; from the second on, the person gets the working state too.

        A card that cannot be delivered is not worth an error message in the
        chat: the answer still goes out (as a card of its own, or as text), and
        the reason is in the panel log.
        """
        if not self._card_ready(gen.config) or not self._confirmed(gen.config.card_template_id):
            return
        if not isinstance(message, dict):
            return
        try:
            token = self.access_token(gen)
        except Exception as exc:  # noqa: BLE001 - no token, no card; text still works
            log.warning("dingtalk could not buy an access token: %s", exc)
            return
        ok, info = self._deliver_card(gen, message, CARD_PENDING, token)
        if not ok:
            log.warning("dingtalk could not post the working card: %s", info.get("error"))
            return
        message["card_track"] = str(info.get("track") or "")

    def _close_pending(self, gen: _Generation, message: dict[str, Any]) -> None:
        """End a delivered "处理中…" card this turn will never get to finish.

        Only needed on the paths that send **no** words (a stopped generation):
        `_reply` finishes the card itself whenever there is an answer. Best effort
        — a card is a nicety, and nothing here may raise into the worker.
        """
        track = str(message.pop("card_track", "") or "")
        if not track:
            return
        token = gen.token
        if not token:
            log.info("dingtalk card %s is left as it was: no token to close it", track)
            return
        self._close_card(track, token)

    def _close_card(self, track: str, token: str) -> None:
        """Best effort: end a card that is still turning, so it does not spin forever.

        A failure here is logged, never raised: the words are about to go out as
        text, and that matters more than the state of a card nobody can close.
        """
        closed, detail = self._finalize_card(track, CARD_FAILED, token, error=True)
        if not closed:
            log.warning(
                "dingtalk card %s is still showing the working state (%s)",
                track,
                detail.get("error") or detail.get("http"),
            )

    def _send_card(
        self,
        gen: _Generation,
        message: dict[str, Any],
        chunks: list[str],
        *,
        error: bool = False,
    ) -> tuple[bool, dict[str, Any]]:
        """Send this answer as cards → ``(ok, detail)``; ``detail["sent"]`` counts.

        If ``_progress`` already opened a card for this message, the first chunk
        **finishes that card** instead of posting a second one: a person sees one
        card that stopped saying "working" and started saying the answer. Long
        answers arrive as ``chunks`` (the caller cut them, exactly like text
        replies are cut); only the first has a card to finish, so the rest are
        delivered and finished one by one.

        ``sent`` counts **chunks**, not characters: ``split_chunks`` trims the
        whitespace between chunks, so a character count is not an offset back into
        the answer — the caller reassembles the rest from the chunk list, and
        nobody reads a word twice. A chunk whose card never got finished does not
        count: it is still spinning, so its words are not visible.
        """
        template = gen.config.card_template_id
        pending = str(message.pop("card_track", "") or "")
        try:
            token = self.access_token(gen)
        except Exception as exc:  # noqa: BLE001 - fall back to text, that still works
            log.warning("dingtalk could not buy an access token: %s", exc)
            if pending and gen.token:
                # A "处理中…" card is already in the chat, and the token that posted
                # it is still in hand: end that card with it instead of leaving it
                # turning while the answer arrives as text.
                self._close_card(pending, gen.token)
            return False, {"sent": 0, "error": "卡片换不到 accessToken"}
        sent = 0
        for chunk in chunks:
            if pending:
                track, pending = pending, ""
                ok, info = self._finalize_card(track, chunk, token, error=error)
                if not ok:
                    log.warning(
                        "dingtalk could not finish the working card: HTTP %s %s",
                        info.get("http"),
                        str(info.get("body") or "")[:200],
                    )
                    self._forget_streaming(template, info.get("http"))
                    # This card went out carrying "处理中…", so it has to be closed
                    # whatever the template turns out to be: an ordinary template
                    # shows that text as its final state.
                    self._close_card(track, token)
                    return False, {"sent": sent, **info}
                self._confirm_streaming(template)
                sent += 1
                continue
            ok, info = self._deliver_card(gen, message, chunk, token)
            if not ok:
                return False, {"sent": sent, **info}
            track = str(info.get("track") or "")
            if self._streams(template):
                ok, fin = self._finalize_card(track, chunk, token, error=error)
                if not ok:
                    if not self._forget_streaming(template, fin.get("http")):
                        log.warning(
                            "dingtalk could not finish a card: HTTP %s %s",
                            fin.get("http"),
                            str(fin.get("body") or "")[:200],
                        )
                        # 5xx / 401 / `success: false`: the card may still be
                        # turning, so close it before the words go out as text.
                        self._close_card(track, token)
                        return False, {"sent": sent, **fin}
                    # An ordinary template: this chunk went in with the delivery
                    # and is already final, so it counts as visible.
                else:
                    self._confirm_streaming(template)
            sent += 1
        return True, {"sent": sent}

    def _reply(
        self, gen: _Generation, message: dict[str, Any], text: str, *, error: bool = False
    ) -> bool:
        """Send one reply back: as a card when the channel is set up for cards.

        Card mode is an **addition**, not a replacement. When the card cannot be
        delivered or finished, the same words leave as plain text, prefixed with
        the reason: losing a whole answer to "卡片没发出去" is much worse than a
        plain bubble. Words a card did show are not repeated — ``sent`` says how
        many they were.

        ``error=True`` is for a turn that will produce no answer: the card ends in
        its error state instead of pretending to still be working.
        """
        body = str(text or "").strip()
        if not body:
            # Nothing to say. A "处理中…" card cannot be left behind here: every
            # caller in this channel substitutes words for an empty answer (see
            # `_answer`), so the card is always finished by the code below.
            return True
        if self._card_ready(gen.config):
            chunks = split_chunks(body)
            ok, info = self._send_card(gen, message, chunks, error=error)
            if ok:
                return True
            done = int(info.get("sent") or 0)
            rest = chunks[done:]
            why = str(info.get("error") or "卡片没发出去")
            log.warning(
                "dingtalk card reply failed (%s); %d of %d chunk(s) visible",
                why,
                done,
                len(chunks),
            )
            if not rest:
                return False
            # Rebuilt from the chunks nobody saw: their own text, in order, with
            # the newline that used to separate them. Slicing the answer by a
            # character count would re-emit whatever `split_chunks` trimmed away.
            return self._send_text(message, "（卡片没发出去，这条改用了文字）\n\n" + "\n".join(rest))
        return self._send_text(message, body)

    def _send_text(self, message: dict[str, Any], text: str) -> bool:
        """The plain path: the webhook that message carried, one chunk at a time."""
        webhook = str(message.get("reply_token") or "")
        body = str(text or "").strip()
        if not body:
            return True
        if not webhook:
            log.warning("dingtalk message %s has no sessionWebhook", message.get("msg_id"))
            return False
        headers = {"user-agent": self.user_agent}
        for chunk in split_chunks(body):
            try:
                response = httpx.post(
                    webhook, json=webhook_body(chunk), headers=headers, timeout=REPLY_TIMEOUT
                )
            # Not just `httpx.HTTPError`: `httpx.post` raises other shapes too (a
            # malformed sessionWebhook gives `InvalidURL`). A failed reply must
            # never kill the loop that owns this generation — `_work` would stop
            # answering and `gen.busy` would stay set, so every later message gets
            # the busy note until somebody saves again.
            except Exception as exc:  # noqa: BLE001 - a reply failure is not fatal
                log.warning("dingtalk reply failed: %s", exc)
                return False
            if response.status_code >= 400 or webhook_refused(response.text):
                log.warning(
                    "dingtalk reply refused: HTTP %s %s",
                    response.status_code,
                    response.text[:200],
                )
                return False
        return True


def missing_fields(config: DingTalkConfig) -> str:
    """Which fields are still empty — a name list, not a sentence."""
    names = []
    if not config.client_id:
        names.append("clientId")
    if not config.client_secret:
        names.append("clientSecret")
    if not config.agent_id:
        names.append("agentId")
    return ", ".join(names)
