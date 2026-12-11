"""Control commands a DingTalk message may carry: ``/list``, ``/use``, ``/help``.

Why the channel intercepts them instead of handing them to the agent:

1. ``/use`` has to be **deterministic**. Sent to a model, "switch to the other
   one" becomes a judgement call — the same sentence twice, two different
   bindings, and the person assumes they typed it wrong.
2. ``/list`` asks about *the panel*, and the panel is right here: no round trip,
   no tokens, no chance of a confident wrong answer about which agents exist.
3. ``/use`` decides who answers the **next** message. If it went into the
   conversation, the switch would become part of the history it was meant to
   leave — the new agent would open with a reply to ``/use``.

**Only known commands are intercepted.** ``/usr/local/lib 里那个是什么`` is a
question about a path, and swallowing it would leave the person unable to tell a
typo from a dead bot. Anything unrecognised travels as an ordinary message, and
``/help`` exists to bring them back.

Nothing here touches the network or the filesystem: the words, the order and the
resolution rule are pure, so the rules can be pinned by tests.
"""

from __future__ import annotations

from typing import Any

LIST = "list"
USE = "use"
HELP = "help"

#: The one table. Two copies of "which commands exist" always drift.
KNOWN = (LIST, USE, HELP)

#: A Chinese keyboard's slash. Recognised because it is the *same key*: a person
#: who types it meant a command and should not have to discover IME quirks.
_FULLWIDTH_SLASH = "／"

#: Names are labels, not data. Anything longer is somebody pasting a paragraph.
MAX_NAME = 40


def parse(text: str) -> dict[str, str] | None:
    """One line → a command, or ``None`` when it is an ordinary message.

    Recognised shapes: ``/list``, ``/use 2``, ``/USE 名字``, ``／use 名字`` and
    the group-chat form ``/use@机器人``. The argument is whatever follows the
    command name, not part of the message text.

    Returns:
        ``{"name": "list"|"use"|"help", "arg": str}`` or ``None``.
    """
    raw = str(text or "").strip()
    if raw.startswith(_FULLWIDTH_SLASH):
        raw = "/" + raw[len(_FULLWIDTH_SLASH):]
    if not raw.startswith("/"):
        return None
    # A full-width space is what a Chinese IME produces right after the verb, so
    # it must count as the separator itself — not only as text inside the
    # argument. Normalizing after the split would make `/use　名字` an ordinary
    # message, which is exactly the confusion this branch exists to avoid.
    body = raw[1:].replace("\u3000", " ").strip()
    if not body:
        return None
    head, _, rest = body.partition(" ")
    # Groups may leave the mention attached to the command; a mention is not
    # part of the verb.
    head = head.split("@")[0].strip().lower()
    if head not in KNOWN:
        return None
    return {"name": head, "arg": rest.strip()}


def help_text() -> str:
    """What ``/help`` answers: the two verbs, and permission to just talk."""
    return (
        "这里认三个命令：\n"
        "/list   看当前绑的是哪个智能体，以及面板里都有哪些\n"
        "/use    换一个智能体（/use 2 或 /use 名字）\n"
        "/help   就是这一句\n"
        "别的话直接说就行，会转给绑定的智能体。"
    )


def label(agent: dict[str, Any]) -> str:
    """A one-line name for an agent record (never empty, never a URL dump)."""
    for key in ("name", "agentName"):
        text = str(agent.get(key) or "").strip()
        if text:
            return text if len(text) <= MAX_NAME else text[: MAX_NAME - 1] + "…"
    url = str(agent.get("url") or agent.get("id") or "").strip()
    return url if len(url) <= MAX_NAME else url[: MAX_NAME - 1] + "…"


def list_text(agents: list[dict[str, Any]], current_id: str) -> str:
    """``/list``'s answer: who is bound now, then everyone, then how to switch."""
    if not agents:
        return "面板里还没有智能体。先在面板上添加一个，再回来发 /list。"
    lines = [f"当前：{_current_name(agents, current_id)}", ""]
    for index, agent in enumerate(agents, start=1):
        mark = "（当前）" if str(agent.get("id")) == current_id else ""
        lines.append(f"{index}. {label(agent)}{mark}")
    lines.append("")
    lines.append("发 /use 序号 或 /use 名字 切换。")
    return "\n".join(lines)


def _current_name(agents: list[dict[str, Any]], current_id: str) -> str:
    for agent in agents:
        if str(agent.get("id")) == current_id:
            return label(agent)
    if current_id:
        return "（绑定的智能体已不在面板里，发 /use 换一个）"
    return "（还没绑定，发 /use 选一个）"


def resolve(agents: list[dict[str, Any]], arg: str) -> tuple[str, str]:
    """``/use``'s argument → ``(agent id, problem)``; one of them is empty.

    Resolution order is index, then id, then exact name, then a unique
    substring — most specific first. Ambiguity is **refused with the candidates**
    rather than picking one: silently choosing is how somebody finds out three
    messages later that they have been talking to the wrong agent.
    """
    needle = str(arg or "").strip()
    if not needle:
        return "", "用法：/use 序号 或 /use 名字（先发 /list 看看）"
    # `isdecimal`, not `isdigit`: `"²".isdigit()` is True but `int("²")` raises,
    # and a typo must read as "没找到" rather than "这边出错了：invalid literal".
    # The length bound is the other half: Python refuses to convert absurdly long
    # digit strings (3.11+ caps it around 4300), and `/use <5000 位>` would raise
    # the same way. No panel has a billion agents, so 9 digits is generous.
    if needle.isdecimal() and len(needle) <= 9:
        index = int(needle)
        if 1 <= index <= len(agents):
            return str(agents[index - 1].get("id") or ""), ""
        return "", f"没有第 {index} 个，发 /list 看看现在有几个。"

    folded = needle.casefold()
    for agent in agents:
        if str(agent.get("id") or "").strip() == needle:
            return str(agent["id"]), ""
    exact = [agent for agent in agents if label(agent).casefold() == folded]
    if len(exact) == 1:
        return str(exact[0].get("id") or ""), ""
    if len(exact) > 1:
        return "", _ambiguous(exact)

    partial = [
        agent
        for agent in agents
        if folded in label(agent).casefold() or folded in str(agent.get("id") or "").casefold()
    ]
    if len(partial) == 1:
        return str(partial[0].get("id") or ""), ""
    if len(partial) > 1:
        return "", _ambiguous(partial)
    return "", f"没找到「{needle}」，发 /list 看看有哪些。"


def _ambiguous(matches: list[dict[str, Any]]) -> str:
    names = "、".join(label(agent) for agent in matches[:5])
    more = "" if len(matches) <= 5 else f" 等 {len(matches)} 个"
    return f"有多个匹配：{names}{more}。用 /use 序号 更稳妥。"
