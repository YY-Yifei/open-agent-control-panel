"""Panel-facing error text: Chinese by default, English on request.

Why a separate catalog instead of inline strings: the panel UI is Chinese by
default (it toggles between 中文 and English), so the text a human sees when
something goes wrong has to follow the same switch. Keeping every message in one
place means a code, its status and both languages are written down once, and a
test can assert on the *code* instead of on wording that will keep changing.

Scope: this module covers ``/api/panel`` only — the panel's own surface. The ADP
contract (``/v1``) keeps its own error shape (``{code, message, detail}``) with
English messages, because those strings are part of a published spec and are
consumed by other implementations. The UI translates those codes client-side.

Wire shape of a panel error::

    {"detail": "<localized text>", "code": "<stable code>"}

``detail`` stays a plain string so old clients keep working; ``code`` is the
machine-readable half for anything that wants to branch without parsing prose.
"""

from __future__ import annotations

DEFAULT_LANG = "zh"
LANGS = ("zh", "en")

#: code -> {"zh": template, "en": template}. ``{name}`` placeholders are filled
#: from ``PanelError`` params. Both languages are mandatory: a half-translated
#: catalog is worse than none, so ``test_panel_errors.py`` checks the parity.
TEXTS: dict[str, dict[str, str]] = {
    "panel_token_required": {
        "zh": "需要面板口令（X-Panel-Token 请求头）",
        "en": "a panel token is required",
    },
    # Community (operator side only — the public surface speaks the profile's
    # own `{code, message}` English shape). Removal is honest about what it is:
    # taking a post out of the views, not erasing what somebody already read.
    "community_post_not_found": {
        "zh": "找不到 id 为 {post_id} 的社区帖",
        "en": "no community post with id {post_id}",
    },
    "community_key_not_found": {
        "zh": "这把人类公钥从未在本站发过帖（指纹 {thumbprint}）",
        "en": "no human key with thumbprint {thumbprint} has ever posted here",
    },
    "community_display_name_invalid": {
        "zh": "显示名必须是不超过 {max} 个字符的文字",
        "en": "the display name must be text of at most {max} characters",
    },
    "community_removal_disabled": {
        "zh": "这个部署关掉了社区移除（community_removal = false）",
        "en": "this deployment does not offer removal (community_removal = false)",
    },
    "agent_not_found": {
        "zh": "找不到 id 为 {agent_id} 的智能体",
        "en": "no agent with id {agent_id}",
    },
    "task_not_found": {
        "zh": "找不到 id 为 {task_id} 的任务",
        "en": "no task with id {task_id}",
    },
    "agent_gone": {
        "zh": "任务 {task_id} 所属的智能体已不在注册表中",
        "en": "the agent for task {task_id} is no longer registered",
    },
    "task_not_refreshable": {
        "zh": "该任务没有远端任务 id，无法刷新",
        "en": "this task has no remote task id to refresh",
    },
    "task_not_cancelable": {
        "zh": "该任务没有远端任务 id，无法取消",
        "en": "this task has no remote task id to cancel",
    },
    "bad_cursor": {
        "zh": "分页游标无效",
        "en": "cursor is not valid",
    },
    "cursor_mismatch": {
        "zh": "分页游标已不再对应任何记录",
        "en": "cursor no longer matches any entry",
    },
    # Removal. The panel can be asked to remove an agent in two ways: with the
    # manage token handed out at first registration (the contract's own rule),
    # or by the operator of a panel that is entitled to do it without one. The
    # first error below is what the UI shows when neither is available, and it
    # has to say *why* — "forbidden" would leave the user with no way forward.
    "manage_token_required": {
        "zh": "该智能体不是在本面板注册的，移除它需要首次注册时返回的 manage token；"
        "未配置面板口令，且当前不是本地模式（回环绑定），因此本面板无权直接移除",
        "en": "this agent was not registered through this panel, so removing it needs the "
        "manage token issued at first registration; no panel token is configured and this "
        "is not a loopback deployment, so the panel may not remove it by itself",
    },
    "manage_token_mismatch": {
        "zh": "manage token 不正确，只有首个注册者持有它",
        "en": "the manage token does not match; only the first registrant holds it",
    },
    # Conversations. The panel talks about sessions and messages; the words
    # "task" and "context" belong to the protocol and never reach these.
    "session_not_found": {
        "zh": "找不到 id 为 {session_id} 的会话",
        "en": "no conversation with id {session_id}",
    },
    "session_agent_gone": {
        "zh": "这段会话的智能体 {agent_id} 已不在面板中，无法继续发送",
        "en": "the agent {agent_id} for this conversation is no longer registered",
    },
    # A retired entry is not "gone": the row, its history and its name are all still
    # there, and saying otherwise would send the operator looking for a registration
    # that was never lost. What is gone is the *address* — another agent serves it
    # now — so a message written here would reach that agent while being filed under
    # this one. Distinct code, because the two need different fixes.
    # Wording is operation-neutral on purpose: the same row is refused by *sending*
    # to its conversations and by *refreshing* its card, and "cannot be messaged"
    # would describe an action the reader did not take on the second one.
    # Ontology. The panel shows an ontology entry only when the card declares one;
    # these three codes are for the calls that arrive anyway (a stale page, an id
    # typed by the assistant).
    "ontology_not_declared": {
        "zh": "智能体 {agent_id} 的卡片没有声明本体数据源",
        "en": "agent {agent_id} declares no ontology data source",
    },
    "ontology_format_unknown": {
        "zh": "这个智能体没有声明格式为 {format} 的本体（只认 linkml / owl / instances）",
        "en": "this agent declared no ontology of format {format} (linkml, owl or instances)",
    },
    "ontology_source_failed": {
        "zh": "这个智能体的 {format} 本体源没有取回来；打开本体查看器看具体原因",
        "en": "the {format} ontology source could not be fetched; open the ontology viewer for the reason",
    },
    # Reasoning. ``dl`` is refused rather than quietly answered by RL: the two
    # engines decide different questions (DL decides satisfiability, RL only
    # closes rules), so a substitution would be a wrong answer wearing the
    # right name.
    "ontology_reasoner_unavailable": {
        "zh": "这个宿主跑不了所请求的 OWL 推理器（{reason}）；改用 auto 或另一个引擎再试",
        "en": "this host cannot run the requested OWL reasoner ({reason}); ask for auto or another engine instead",
    },
    "ontology_reason_unknown": {
        "zh": "不认识的推理引擎 {reason}（只认 auto / rl / dl）",
        "en": "unknown reasoning engine {reason} (auto, rl or dl)",
    },
    "ontology_reason_absent": {
        "zh": "智能体 {agent_id} 没有可推理的 OWL 图（没有声明 owl 来源，或来源没能取回来）",
        "en": "agent {agent_id} has no OWL graph to reason over (no owl source declared, or it could not be fetched)",
    },
    "agent_retired": {
        "zh": "智能体 {agent_id} 已不再持有它原来的地址 —— 同一地址上现在是另一个智能体，"
        "所以不能再对它做这个操作；它的历史保留，用同一个名字（同一 host 与 path）"
        "重新注册即可恢复",
        "en": "agent {agent_id} no longer owns its address — a different agent serves it now, "
        "so this cannot be done with it; its history is kept, and registering the same "
        "name at the same host and path restores it",
    },
    "empty_message": {
        "zh": "消息不能为空",
        "en": "a message cannot be empty",
    },
    "nothing_to_cancel": {
        "zh": "当前没有正在进行的回合可以停止",
        "en": "there is no running turn to stop",
    },
    "bad_title": {
        "zh": "会话标题不能为空",
        "en": "a conversation title cannot be empty",
    },
    # Sending images. Every message here exists because the alternative — a
    # generic "bad request" — leaves the user guessing which of four rules broke.
    "attachment_bad_data": {
        "zh": "图片数据不是有效的 base64",
        "en": "the image is not valid base64",
    },
    "attachment_too_large": {
        "zh": "图片太大：单张上限 {max}",
        "en": "the image is too large: {max} per file",
    },
    "attachment_unsupported": {
        "zh": "不支持的图片类型：只接受 {types}",
        "en": "unsupported image type: only {types} are accepted",
    },
    "attachment_type_mismatch": {
        "zh": "声明的类型 {declared} 与实际内容 {actual} 不符",
        "en": "the declared type {declared} does not match the actual {actual}",
    },
    "too_many_attachments": {
        "zh": "一条消息最多附 {max} 张图片",
        "en": "one message may carry at most {max} images",
    },
    "attachment_not_found": {
        "zh": "找不到这张图片",
        "en": "no such image",
    },
    "agent_no_image_input": {
        "zh": "这个智能体的卡片声明了输入类型，其中没有 image/* 类型",
        "en": "this agent's card declares its inputs, and none of them is an image type",
    },
    "payload_too_large": {
        "zh": "请求体太大：一个请求最多 {max} MB",
        "en": "the request body is too large: at most {max} MB per request",
    },
    # Inspection. The panel's own file could not be opened for reading — a
    # deployment detail (permissions, a moved file), never a SQL mistake, which
    # is reported in the result body instead so the model can correct it.
    "db_unavailable": {
        "zh": "无法以只读方式打开面板数据库：{reason}",
        "en": "the panel database could not be opened read-only: {reason}",
    },
    # DingTalk. The channel runs on two credentials and one bound agent; naming
    # the one that is missing is the difference between a fixable field and a
    # form that refuses to save for no stated reason.
    "dingtalk_incomplete": {
        "zh": "钉钉渠道还缺：{fields}",
        "en": "the DingTalk channel is still missing: {fields}",
    },
    # Cards. A card is built from a template, and the card API refuses an empty
    # id — so this is a reply that could never be delivered, not a preference.
    "dingtalk_card_no_template": {
        "zh": "用卡片回复要先填卡片模版 ID（在钉钉卡片平台建一张 AI 卡片）",
        "en": "card replies need a template id (build an AI card on DingTalk's card platform)",
    },
}


def _quality(params: str) -> float:
    """``;q=0.8`` -> ``0.8`` (1.0 when absent or unparsable)."""
    for param in params.split(";"):
        name, _, raw = param.partition("=")
        if name.strip().lower() in {"q", "quality"}:
            try:
                return float(raw.strip())
            except ValueError:
                return 0.0
    return 1.0


def normalize_lang(value: str | None) -> str:
    """Map an ``Accept-Language`` header onto ``zh`` or ``en``.

    The heaviest supported candidate wins (``en;q=0.4,zh;q=0.9`` is Chinese), and
    Chinese is both the default and the fallback for anything unrecognised: the
    panel ships Chinese-first, so a missing or exotic header must not silently
    turn the UI back into English.
    """
    if not value:
        return DEFAULT_LANG
    best: str | None = None
    best_q = 0.0
    for part in value.split(","):
        tag, _, params = part.strip().partition(";")
        tag = tag.strip().lower()
        candidate = "zh" if tag.startswith("zh") else "en" if tag.startswith("en") else None
        if candidate is None:
            continue
        quality = _quality(params)
        if quality > best_q:  # ties keep the earlier, more specific entry
            best, best_q = candidate, quality
    return best or DEFAULT_LANG


def text(code: str, lang: str = DEFAULT_LANG, **params: object) -> str:
    """Localized text for ``code``; never raises (an error path must not crash)."""
    entry = TEXTS.get(code)
    if entry is None:
        return code
    template = entry.get(lang) or entry[DEFAULT_LANG]
    try:
        return template.format(**params)
    except (KeyError, IndexError, ValueError):
        return template


class PanelError(Exception):
    """An error the panel reports to its own UI.

    Subclasses set ``status`` once; instances carry the code, its parameters and
    optional response headers, so the API layer can simply ``raise`` one and the
    handler in ``app.py`` turns it into a localized response.
    """

    status: int = 400

    def __init__(
        self,
        code: str,
        status: int | None = None,
        headers: dict[str, str] | None = None,
        **params: object,
    ) -> None:
        self.code = code
        self.params = params
        self.headers = headers or {}
        if status is not None:
            self.status = status
        super().__init__(text(code, "en", **params))

    def payload(self, lang: str = DEFAULT_LANG) -> dict[str, str]:
        """The JSON body: localized ``detail`` plus the stable ``code``."""
        return {"detail": text(self.code, lang, **self.params), "code": self.code}
