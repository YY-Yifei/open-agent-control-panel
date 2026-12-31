/* 智能体面板 —— 会话为中心的前端。
 *
 * 界面上只有三样东西：智能体、会话、消息。A2A 的 task / contextId / JSON-RPC
 * 都留在服务端，前端一次也不需要知道。四个静态文件，没有构建步骤。
 */

import { renderMarkdown } from "./md.js";
import {
  IMAGE_TYPES,
  fitPlan,
  isAnimatedImage,
  pasteFiles,
  pastedFiles,
  sniffImageType,
} from "./paste.js";
// 附件预览的判据（类型、文本解码、截断、体积文案）都在 preview.js：灯箱与
// 选文件必须用同一套，两份判据迟早分叉出「选得进来、显示不出来」。
import {
  bytesToBase64,
  classify,
  decodeText,
  fileLabel,
  fileMeta,
  formatBytes,
  previewView,
  truncateText,
} from "./preview.js";
// 布局的旋钮、持久化与拖拽全在 layout.js：页面与内置助手共用同一条写入口，
// 于是「模型说改了」与「人看见的」不会分成两套。
import { READING_DEFAULT, READING_NAMES, createLayout } from "./layout.js";
// 转义只有一份：页面与测试都从这里取，抄一份就等于没测。
import { esc } from "./html.js";
// 本体模型的过滤判据只有一份（ontology.js）：查看器的搜索框与助手的
// `panel_get_agent_ontology` 对同一个 q 必须给出同一个答案。
import { axiomGroups, describeAxiomEntry, ontologyFilter, ontologyGraphUrl } from "./ontology.js";
// 待定气泡：进度（A2A 的 status.message）只替换那一行，不进对话流。
import { fillPending, pendingNode, progressKey } from "./progress.js";
// 一条回答的用时怎么念：会话与助手抽屉共用这一份（单位词仍在 DICT 里）。
import { formatDuration } from "./duration.js";
// 「这一下点在外面了吗」只有一份判据（modal.js）：对话框是遮罩的子节点，
// 用 closest("[data-close]") 找关闭处，会把面板里的每一次点击都算成点在外面。
import {
  BACKDROP_SELECTOR,
  LIGHTBOX_BACKDROP_SELECTOR,
  isOutsideClick,
  pressedTarget,
} from "./modal.js";
// 「任务完成提醒」的偏好、判据与音效只在 notify.js 里定义一份：设置面板、轮询
// 与助手抽屉共用它，于是「模型说关了、页面还在响」没有第二条路。
import {
  SOUND_NAMES,
  VOLUME,
  completionPlan,
  createNotifyStore,
  finishedTurn,
  playSound,
  primeSound,
} from "./notify.js";
import { DOOR_TRACE, communityDoorOpens, revealDoor } from "./communitydoor.js";
// 主题的 key 与规则只有一份：社区页（community.js）也读它，于是「面板里选了
// 浅色、点进社区还是深色」没有第二条路。
import { applyStoredTheme, applyThemeValue, safeStorage, storeTheme } from "./theme.js";

const API = "/api/panel";
const TOKEN_KEY = "oacp.token";
const LANG_KEY = "oacp.lang";
const MANAGE_KEY = "oacp.manageTokens";

// 图片：真正的上限由 /summary 给出（服务端是唯一真源），这里的值是「还没拿到
// summary 之前」的兜底，好让选图这一刻就能拦住明显太大的文件。
// 可选类型只有一份，在 paste.js —— 粘贴也要用同一张表判「这是不是图」。
const IMAGE_LIMITS = { maxBytes: 5 * 1024 * 1024, maxPerMessage: 4 };

/* ------------------------------------------------------------------ 文案 */

const DICT = {
  zh: {
    brand: "智能体面板",
    search: "搜索智能体",
    agents: "智能体",
    sessions: "会话",
    "session.new": "新建",
    "session.untitled": "新会话",
    add: "添加智能体",
    send: "发送",
    stop: "停止",
    rename: "重命名",
    delete: "删除",
    info: "信息",
    remove: "移除",
    cancel: "取消",
    save: "保存",
    loading: "加载中…",

    "composer.placeholder": "输入消息，Enter 发送，Shift+Enter 换行",
    "composer.busy": "对方正在处理，请稍候…",

    "attach.add": "添加图片或文本",
    "attach.addText": "添加文本文件（此智能体不接受图片）",
    "attach.remove": "移除这个附件",
    "attach.unsupported": "这个智能体的卡片声明只接受文本输入",
    "attach.tooBig": "{name} 超过 {max}",
    "attach.tooMany": "一条消息最多 {n} 个附件",
    "attach.type": "只支持 PNG、JPEG、WebP、GIF，以及 UTF-8 文本",
    "attach.typeImages": "粘贴只收图片；文本文件请用回形针添加",
    "attach.failed": "这个文件读不出来：{name}",
    "attach.shrunk": "{name} 超过 {max}，已压缩到 {size} 后附加",
    "attach.shrunkSize": "{width}×{height}，{size}",
    "attach.gifTooBig": "动图不压缩：{name} 超过 {max}，请截取区域或先压缩",
    "attach.drawerNoImages": "助手不收图片，请到主对话里粘贴",

    // 附件到了但没显示。存进库里的是原因码，文案在这一层选 —— 同一段会话
    // 换个语言再读，也仍然是它对的那一种语言。
    "attach.skip.too_large": "{name} 太大，没有显示",
    "attach.skip.unsupported": "{name} 不是能显示的图片",
    "attach.skip.bad_data": "{name} 的数据读不出来",
    "attach.skip.unreachable": "{name} 取不回来",
    "attach.skip.too_many": "{name} 超出一条消息的张数上限",

    // 附件预览（灯箱）。文案在这一层选：服务端只存原因码与 mime。
    "preview.title": "附件预览",
    "preview.open": "查看 {name}",
    "preview.close": "关闭",
    "preview.download": "下载",
    "preview.openTab": "新标签打开",
    "preview.loading": "正在读取…",
    "preview.missing": "这个附件没有可显示的字节，可能已被清理。",
    "preview.broken": "这个附件打不开，可能已损坏。",
    "preview.unauthorized": "需要面板口令才能查看这个附件。",
    "preview.textTruncated": "仅显示前 {shown} 行（共 {lines} 行 / {total} 字符），下载可看全文。",
    "preview.source": "源码",
    "preview.rendered": "渲染",
    "preview.imageMeta": "{width}×{height}，{size}",
    "preview.pdfHint": "PDF 交给浏览器自己的阅读器打开，面板不在这里渲染它。",
    "preview.otherHint": "这类文件面板不渲染内容，可以下载或在新标签打开。",
    "preview.failed": "打不开这个附件：{name}",
    "preview.popupBlocked": "浏览器拦下了这个新标签页，请允许弹出窗口后重试。",

    "state.idle": "空闲",
    "state.working": "正在处理",
    "state.waiting": "等待回复",
    "state.done": "已完成",
    "state.failed": "出错",
    "state.canceled": "已停止",
    "state.ok": "在线",
    "state.down": "离线",
    // 不是「离线」：离线的意思是连不上、还在重试。retired 是「这个地址上已经
    // 换成别的智能体了」—— 不会自己回来，得靠重新注册。两者混用会让操作员
    // 一直等一个永远不会恢复的条目。
    "state.retired": "已被接替",

    "agents.empty": "没有匹配的智能体",
    "agents.none": "面板里还没有智能体",
    "agents.count": "{n} 个会话",
    "sessions.empty": "还没有会话",
    "sessions.none": "点「新建」开始一段对话",

    "empty.noAgent": "选择一个智能体开始对话",
    "empty.noAgent.hint": "左侧列出了面板里所有的智能体。",
    "empty.noAgents": "面板里还没有智能体",
    "empty.noAgents.hint": "智能体自己会来注册，也可以手动添加它的 agent card 地址。",
    "empty.chat": "还没有消息",
    "empty.chat.hint": "在下面说第一句话，这段会话就开始了。",
    pending: "正在处理…",

    "add.title": "添加智能体",
    "add.sub": "填入 agent card 的地址，面板会去取这张卡片并登记。",
    "add.label": "Agent card 地址",
    "add.placeholder": "https://agent.example.com/.well-known/agent-card.json",
    "add.hint": "地址以 /.well-known/agent-card.json 结尾，是 A2A 约定的卡片位置。",
    "add.submit": "添加",
    "add.fetching": "正在获取…",
    "add.ok": "已添加",
    "add.exists": "这个智能体已经在面板里了",

    "token.title": "需要面板口令",
    "token.sub": "这个面板要求 X-Panel-Token 才能访问。口令只存在这台浏览器里。",
    "token.label": "口令",
    "token.submit": "确定",
    "token.required": "需要面板口令",

    "rename.title": "重命名会话",
    "rename.label": "标题",
    "rename.ok": "已重命名",

    "delete.title": "删除这段会话？",
    "delete.sub": "只删除面板里的这段对话；智能体那边的内容不会被改动。",
    "delete.ok": "已删除",

    "remove.title": "移除这个智能体？",
    "remove.sub": "它会从面板的注册表里消失；已有的会话仍然可以查看。",
    "remove.ok": "已移除",

    "info.title": "智能体信息",
    "info.description": "简介",
    "info.skills": "技能",
    "info.status": "状态",
    "info.seen": "最近一次成功获取",
    "info.sessions": "会话",

    // 本体（ontology）：卡片声明了才有入口，没声明就一点痕迹都没有。
    "ontology": "本体",
    "ontology.title": "智能体本体",
    "ontology.loading": "正在读取本体…",
    "ontology.noMatch": "没有匹配的条目",
    "ontology.classes": "类",
    "ontology.slots": "槽位",
    "ontology.enums": "枚举",
    "ontology.individuals": "实例",
    "ontology.fields": "字段",
    "ontology.value": "值",
    "ontology.description": "描述",
    "ontology.range": "范围",
    "ontology.parents": "父类",
    "ontology.required": "必填",
    "ontology.multivalued": "多值",
    "ontology.counts": "{classes} 个类 · {slots} 个槽位 · {enums} 个枚举 · {individuals} 个实例",
    "ontology.raw": "查看原文",
    "ontology.rawLoading": "正在读取原文…",
    "ontology.refresh": "刷新",
    "ontology.refreshing": "正在刷新…",
    "ontology.graph": "图表视图",
    "ontology.graphHint": "在新标签页里打开本体图",
    "ontology.refreshFailed": "刷新失败：{detail}（下面仍是上一次读到的内容）",
    "ontology.close": "关闭",
    "ontology.empty": "这个智能体没有声明本体数据源",
    "ontology.noModel": "没有可展示的模型：声明的源都没取回来，或者解析失败（原因见上方）",
    "ontology.retired": "这个智能体已被接替：它的地址属于另一个智能体，不再读它的本体",
    "ontology.failed": "读不出本体：{detail}",
    "ontology.source.linkml": "LinkML",
    "ontology.source.owl": "OWL",
    "ontology.source.instances": "JSON-LD",
    "ontology.source.ok": "已取回",
    "ontology.source.error": "取不到",
    "ontology.source.bad_url": "地址不是 http(s) URL",
    "ontology.source.unreachable": "取不回来：{detail}",
    "ontology.source.timeout": "请求超时",
    "ontology.source.tls_invalid": "TLS 证书无效",
    "ontology.source.parse_error": "解析失败：{detail}",
    "ontology.source.empty": "文件是空的",
    "ontology.moreIndividuals": "只列出前 {shown} 条，还有 {more} 条未列出 —— 用上面的搜索缩小范围",
    "ontology.moreFields": "还有 {more} 个字段未列出（完整内容见「查看原文」）",
    "ontology.moreValues": "（还有 {more} 个值未列出）",
    "ontology.valueTruncated": "（共 {n} 字符，完整内容见「查看原文」）",
    "ontology.search": "搜索类、槽位、枚举、实例、公理",
    "ontology.axioms": "公理",
    "ontology.axioms.none": "这个本体没有公理层内容（非 OWL 来源，或源里没有 restriction / 等价 / 不相交等）",
    "ontology.reasoning": "推理",
    "ontology.reasoning.engine": "引擎 {engine}（{source}）",
    "ontology.reasoning.source.default": "默认",
    "ontology.reasoning.source.request": "按请求",
    "ontology.reasoning.source.fallback": "降级",
    "ontology.reasoning.consistent": "一致",
    "ontology.reasoning.inconsistent": "不一致",
    "ontology.reasoning.ok": "可用",
    "ontology.reasoning.unavailable": "不可用",
    "ontology.reasoning.fallback": "DL 不可用：{reason}",
    "ontology.reasoning.pending": "尚未计算：{engines} —— 点上面的「运行推理」",
    "ontology.reasoning.unsat": "不可满足类：{list}",
    "ontology.reasoning.conflicts": "冲突 {n} 条：{list}",
    "ontology.reasoning.skipped": "未运行：{reason}",
    "ontology.reasoning.inferred": "推断：类型 {types} · 层次 {hierarchy} · sameAs {sameAs}（推断不是声明）",
    "ontology.reasoning.disagreement": "两引擎结论不一致：{field}（RL={rl} / DL={dl}，以 {preferred} 为准）",

    // 公理区的人读骨架：每行一句人话，括号里留 OWL 原词。词只活在这里（ontology.js 不抄第二份）。
    "ontology.axiom.legend": "怎么读这些行",
    "ontology.axiom.legendText":
      "每行先是一句人话，括号里留 OWL 原词。cardinality n = 恰好 n 个（不是至少）；someValuesFrom = 至少一个；equivalence 是等价定义，不是断言相等；推断不是声明。互不相交的两两都成立时合成一条。",
    "ontology.axiom.category.restriction": "约束",
    "ontology.axiom.category.equivalence": "等价定义",
    "ontology.axiom.category.disjoint": "互不相交",
    "ontology.axiom.category.classExpression": "类表达式",
    "ontology.axiom.category.property": "属性公理",
    "ontology.axiom.category.individual": "个体公理",
    "ontology.axiom.category.import": "导入",
    "ontology.axiom.category.other": "其它",
    "ontology.axiom.raw": "（{raw}）",
    "ontology.axiom.owner": "{owner} 的 {clause}",
    "ontology.axiom.listSep": "、",
    "ontology.axiom.and": "{a} 且 {b}",
    "ontology.axiom.or": "{a} 或 {b}",
    "ontology.axiom.not": "非 {a}",
    "ontology.axiom.oneOf": "只能取以下个体之一：{list}",
    "ontology.axiom.minCardinality": "至少有 {n} 个{filler}",
    "ontology.axiom.maxCardinality": "至多有 {n} 个{filler}",
    "ontology.axiom.cardinality": "恰好有 {n} 个{filler}",
    "ontology.axiom.someValuesFrom": "至少要指向一个 {filler}",
    "ontology.axiom.allValuesFrom": "只能取 {filler}",
    "ontology.axiom.hasValue": "取值为 {value}",
    "ontology.axiom.equivalent": "{left} 等价于 {right}",
    "ontology.axiom.disjointPair": "{a} 与 {b} 互不相交",
    "ontology.axiom.disjointGroup": "互不相交：{list}（两两之间）",
    "ontology.axiom.subPropertyOf": "{sub} 是 {sup} 的子属性",
    "ontology.axiom.inverseOf": "{a} 与 {b} 互为逆属性",
    "ontology.axiom.chains": "{property} 由属性链推出：{chain}",
    "ontology.axiom.characteristic": "{property} 是{kind}",
    "ontology.axiom.char.functional": "函数属性（每个主体至多一个值）",
    "ontology.axiom.char.inverseFunctional": "反函数属性（每个值至多一个主体）",
    "ontology.axiom.char.transitive": "传递属性",
    "ontology.axiom.char.symmetric": "对称属性",
    "ontology.axiom.char.asymmetric": "非对称属性",
    "ontology.axiom.char.reflexive": "自反属性",
    "ontology.axiom.char.irreflexive": "非自反属性",
    "ontology.axiom.sameAs": "{a} 与 {b} 是同一个个体",
    "ontology.axiom.differentFrom": "{a} 与 {b} 是不同个体",
    "ontology.axiom.import": "导入 {iri}：{status}",
    "ontology.axiom.import.ok": "已跟随",
    "ontology.axiom.import.error": "取不到",
    "ontology.axiom.import.unfollowed": "未跟随",
    "ontology.axiom.expr.unionOf": "{owner} 是以下各项的并集：{list}",
    "ontology.axiom.expr.intersectionOf": "{owner} 是以下各项的交集：{list}",
    "ontology.axiom.expr.complementOf": "{owner} 是 {list} 的补集",
    "ontology.axiom.expr.oneOf": "{owner} 只能取以下个体之一：{list}",
    "ontology.axiom.expr.disjointUnionOf": "{owner} 是以下各项的互斥并集：{list}",
    "ontology.reasoning.run": "运行推理",
    "ontology.reasoning.running": "推理中…",
    "ontology.reasoning.engineLabel": "推理引擎",
    "ontology.reasoning.engine.auto": "自动",
    "ontology.reasoning.failed": "推理失败：{detail}",
    "ontology.reasoning.dlUnavailable": "DL 跑不了：{detail} —— 换 RL 再试",
    "ontology.reasoning.inferredDetail": "推断明细",
    "ontology.inferred.parents": "推断父类",
    "ontology.inferred.types": "推断类型",

    "time.just": "刚刚",
    "time.minutes": "{n} 分钟前",
    "time.hours": "{n} 小时前",

    // 一条回答的用时：从自己发出到这条回答到达。秒数来自服务端的秒级时钟，
    // 所以永远整秒 —— 「不到 1 秒」说的是同一秒内到了，不是瞬间。
    "dur.under": "不到 1 秒",
    "dur.s": "{n} 秒",
    "dur.ms": "{m} 分 {s} 秒",
    "dur.hm": "{h} 小时 {m} 分",
    "took.hint": "从发出到这条回答到达面板的用时",
    "agent.title": "助手",
    "agent.drawer": "内置助手",
    "splitter.side": "调整侧栏宽度",
    "splitter.drawer": "调整助手栏宽度",
    "reading.group": "对话栏宽度",
    "reading.comfortable": "舒适",
    "reading.wide": "宽",
    "reading.full": "满",
    "dock.toggle": "停靠",
    "dock.hint": "停靠时对话让位；浮层时盖在对话上",
    "dock.toolnarrow": "窗口太窄，停靠不下 —— 先把窗口放宽，或把左栏调窄",
    "agent.close": "关闭",
    "agent.input": "内置助手输入框",
    "agent.online": "在线",
    "agent.offline": "未连接",
    "agent.elsewhere": "助手在另一个标签页运行",
    "agent.ready": "已连接，{n} 个能力可用",
    "agent.thinking": "正在回答…",
    "agent.placeholder": "问我面板里的事，或让我操作界面",
    "agent.clear": "清空",
    "agent.stop": "停止",
    "agent.cleared": "对话已清空",
    "agent.cancelled": "这一轮被取消了",
    "agent.failed": "这一轮失败了",
    "agent.empty": "这一轮没有文字输出",
    "agent.confirm.ok": "确认",
    // 面板**自己**写的两句话：远端把任务弄丢了、本地替它收尾。库里存的是码，
    // 这里按当前语言读出来 —— 与附件的 skip 原因同一套做法（写入是码，读出是字）。
    "msg.task_gone": "远端已经查不到这个任务了（对方服务可能重启过，或清理了任务表），本地这一轮到此为止",
    "msg.cancelled_locally": "远端已无此任务，已本地终止",
    "msg.agent_retired":
      "这个地址上已经换成别的智能体了，所以这一轮到此为止；这段历史还留着，但不能再往下发",
    "msg.agent_gone": "这个智能体已经从面板移除了，所以这一轮到此为止；这段历史还留着",
    // 动作放在最前：待定气泡是一行 nowrap + 省略号，窄窗口吃掉的是尾巴。
    "sync.stalled": "这一轮取不到进度：点「停止」可立刻收尾，自动重试 {n} 秒一次",
    "sync.auth": "这一轮取不到进度：面板口令不对。点「停止」或刷新页面会重新弹出口令框",
    // 任务完成提醒。文案在页面这一层选：notify.js 只存偏好与判据，不写字。
    "community.open": "社区",
    "settings.open": "设置",
    "settings.title": "设置",
    "settings.sub": "提醒偏好只存在这台浏览器；钉钉渠道存在服务端，换个浏览器也还在。",
    "settings.enabled": "任务完成时提醒我",
    "settings.enabled.hint": "提醒是页面里的一行提示；音效与系统通知在下面单独开关。",
    "settings.sound": "播放提示音",
    "settings.tone": "音色",
    "settings.tone.chime": "叮咚",
    "settings.tone.bell": "铃",
    "settings.tone.blip": "轻提示",
    "settings.preview": "试听",
    "settings.volume": "音量",
    "settings.background": "只在页面在后台时提醒",
    "settings.background.hint": "开着时，你正看着的页面不会被打断；切到别的标签页才会提醒。",
    "settings.desktop": "同时发系统通知",
    "settings.desktop.granted": "浏览器已允许通知。",
    "settings.desktop.default": "打开时会向浏览器请求通知权限。",
    "settings.desktop.denied": "浏览器拒绝了通知权限；请在地址栏的站点设置里允许后再打开。",
    "settings.desktop.unsupported": "这个浏览器没有系统通知（Notification API）。",
    "settings.reset": "恢复默认",
    "settings.close": "关闭",
    "settings.previewFailed": "这个浏览器出不了声（没有可用的 AudioContext）",
    "settings.dingtalk": "钉钉",
    "settings.dingtalk.sub": "面板把钉钉消息转给智能体，再把回答发回去；对话就长在会话列表里。",
    "settings.dingtalk.clientId": "Client ID",
    "settings.dingtalk.clientSecret": "Client Secret",
    "settings.dingtalk.secret.kept": "已保存，留空不改",
    "settings.dingtalk.agent": "转给",
    "settings.dingtalk.agent.none": "（不绑定）",
    "settings.dingtalk.enabled": "启用钉钉渠道",
    "settings.dingtalk.card": "用卡片回复",
    "settings.dingtalk.card.hint": "卡片能显示 Markdown，还能在回答出来之前先说「处理中」。要先在钉钉卡片平台建一张 AI 卡片。",
    "settings.dingtalk.cardTemplate": "卡片模版 ID",
    "settings.dingtalk.save": "保存",
    "settings.dingtalk.saved": "钉钉设置已保存",
    "settings.dingtalk.commands": "在钉钉里发 /list 看智能体，/use 名字 换一个。",
    "settings.dingtalk.install": "这一节要 websockets：pip install \"open-agent-control-panel[dingtalk]\"",
    "settings.dingtalk.unreadable": "没读到服务端的钉钉设置。为了不误清掉已经存好的配置，这一节先不显示表单。",
    "settings.dingtalk.retry": "重试",
    "settings.dingtalk.state.off": "未启用",
    "settings.dingtalk.state.incomplete": "还缺几项",
    "settings.dingtalk.state.connecting": "正在连钉钉…",
    "settings.dingtalk.state.online": "已连上钉钉，消息会转给绑定的智能体",
    "settings.dingtalk.state.error": "连不上，过一会儿自己重试",
    "settings.dingtalk.state.denied": "钉钉拒绝了这组凭据",
    "settings.dingtalk.state.unsupported": "缺少 websockets，连不上",
    "settings.dingtalk.state.unknown": "状态未知：刚没读到面板的状态",
    "settings.dingtalk.loading": "正在读取服务端的设置…",
    "notify.done": "「{title}」已完成",
    "notify.done.title": "任务已完成",
    "notify.agent.done": "助手已回答",
    "notify.agent.title": "助手已回答",

    "error.generic": "出错了",
  },
  en: {
    brand: "Agents",
    search: "Search agents",
    agents: "Agents",
    sessions: "Conversations",
    "session.new": "New",
    "session.untitled": "New conversation",
    add: "Add agent",
    send: "Send",
    stop: "Stop",
    rename: "Rename",
    delete: "Delete",
    info: "Info",
    remove: "Remove",
    cancel: "Cancel",
    save: "Save",
    loading: "Loading…",

    "composer.placeholder": "Type a message — Enter to send, Shift+Enter for a new line",
    "composer.busy": "The agent is working…",

    "attach.add": "Add images or text",
    "attach.addText": "Add a text file (this agent takes no images)",
    "attach.remove": "Remove this attachment",
    "attach.unsupported": "This agent's card declares text input only",
    "attach.tooBig": "{name} is larger than {max}",
    "attach.tooMany": "One message may carry at most {n} attachments",
    "attach.type": "Only PNG, JPEG, WebP, GIF and UTF-8 text are supported",
    "attach.typeImages": "Pasting takes pictures only — add text files with the paperclip",
    "attach.failed": "This file could not be read: {name}",
    "attach.shrunk": "{name} was over {max}; attached at {size}",
    "attach.shrunkSize": "{width}×{height}, {size}",
    "attach.gifTooBig": "Animated images are not re-encoded: {name} is over {max}",
    "attach.drawerNoImages": "The assistant takes no images — paste in the main conversation",

    "attach.skip.too_large": "{name} was too large to show",
    "attach.skip.unsupported": "{name} is not an image this panel can show",
    "attach.skip.bad_data": "{name} could not be read",
    "attach.skip.unreachable": "{name} could not be fetched",
    "attach.skip.too_many": "{name} is over the per-message limit",

    "preview.title": "Attachment preview",
    "preview.open": "Open {name}",
    "preview.close": "Close",
    "preview.download": "Download",
    "preview.openTab": "Open in a new tab",
    "preview.loading": "Loading…",
    "preview.missing": "This attachment has no bytes to show — it may have been removed.",
    "preview.broken": "This attachment could not be opened — it may be damaged.",
    "preview.unauthorized": "This attachment needs the panel token.",
    "preview.textTruncated": "Showing the first {shown} of {lines} lines ({total} characters). Download for the whole file.",
    "preview.source": "Source",
    "preview.rendered": "Rendered",
    "preview.imageMeta": "{width}×{height}, {size}",
    "preview.pdfHint": "A PDF goes to the browser's own reader; the panel does not render it.",
    "preview.otherHint": "The panel does not render this type — download it or open it in a new tab.",
    "preview.failed": "Could not open this attachment: {name}",
    "preview.popupBlocked": "The browser blocked the new tab — allow pop-ups and try again.",

    "state.idle": "Idle",
    "state.working": "Working",
    "state.waiting": "Waiting for you",
    "state.done": "Done",
    "state.failed": "Failed",
    "state.canceled": "Stopped",
    "state.ok": "Online",
    "state.down": "Offline",
    "state.retired": "Replaced",

    "agents.empty": "No matching agents",
    "agents.none": "No agents yet",
    "agents.count": "{n} conversations",
    "sessions.empty": "No conversations yet",
    "sessions.none": "Press New to start one",

    "empty.noAgent": "Pick an agent to start talking",
    "empty.noAgent.hint": "Every agent on this panel is listed on the left.",
    "empty.noAgents": "No agents on this panel yet",
    "empty.noAgents.hint": "Agents register themselves, or you can add one by its agent card URL.",
    "empty.chat": "No messages yet",
    "empty.chat.hint": "Say something below and the conversation begins.",
    pending: "Working…",

    "add.title": "Add an agent",
    "add.sub": "Give the URL of an agent card and the panel will fetch and register it.",
    "add.label": "Agent card URL",
    "add.placeholder": "https://agent.example.com/.well-known/agent-card.json",
    "add.hint": "The card lives at /.well-known/agent-card.json by A2A convention.",
    "add.submit": "Add",
    "add.fetching": "Fetching…",
    "add.ok": "Added",
    "add.exists": "This agent was already on the panel",

    "token.title": "Panel token required",
    "token.sub": "This panel asks for X-Panel-Token. It is kept in this browser only.",
    "token.label": "Token",
    "token.submit": "OK",
    "token.required": "A panel token is required",

    "rename.title": "Rename conversation",
    "rename.label": "Title",
    "rename.ok": "Renamed",

    "delete.title": "Delete this conversation?",
    "delete.sub": "Only the panel's copy is removed; the agent keeps what it has.",
    "delete.ok": "Deleted",

    "remove.title": "Remove this agent?",
    "remove.sub": "It leaves the registry. Its conversations stay readable.",
    "remove.ok": "Removed",

    "info.title": "Agent",
    "info.description": "About",
    "info.skills": "Skills",
    "info.status": "Status",
    "info.seen": "Last fetched",
    "info.sessions": "Conversations",

    "ontology": "Ontology",
    "ontology.title": "Agent ontology",
    "ontology.loading": "Loading the ontology…",
    "ontology.noMatch": "Nothing matches",
    "ontology.classes": "Classes",
    "ontology.slots": "Slots",
    "ontology.enums": "Enums",
    "ontology.individuals": "Individuals",
    "ontology.fields": "Field",
    "ontology.value": "Value",
    "ontology.description": "Description",
    "ontology.range": "Range",
    "ontology.parents": "Parents",
    "ontology.required": "required",
    "ontology.multivalued": "multivalued",
    "ontology.counts": "{classes} classes · {slots} slots · {enums} enums · {individuals} individuals",
    "ontology.raw": "View source",
    "ontology.rawLoading": "Loading the document…",
    "ontology.refresh": "Refresh",
    "ontology.graph": "Graph view",
    "ontology.graphHint": "Open the ontology map in a new tab",
    "ontology.refreshing": "Refreshing…",
    "ontology.refreshFailed": "Refresh failed: {detail} (showing what was loaded before)",
    "ontology.close": "Close",
    "ontology.empty": "This agent declares no ontology data source",
    "ontology.noModel": "No model to show: none of the declared sources could be fetched or parsed (see above)",
    "ontology.retired": "This agent was replaced: its address now belongs to another agent, so its ontology is not read",
    "ontology.failed": "Could not read the ontology: {detail}",
    "ontology.source.linkml": "LinkML",
    "ontology.source.owl": "OWL",
    "ontology.source.instances": "JSON-LD",
    "ontology.source.ok": "fetched",
    "ontology.source.error": "failed",
    "ontology.source.bad_url": "the URL is not http(s)",
    "ontology.source.unreachable": "could not fetch: {detail}",
    "ontology.source.timeout": "the request timed out",
    "ontology.source.tls_invalid": "the TLS certificate is not valid",
    "ontology.source.parse_error": "could not parse: {detail}",
    "ontology.source.empty": "the document is empty",
    "ontology.moreIndividuals": "Showing the first {shown}; {more} more are not listed — narrow it with the search above",
    "ontology.moreFields": "{more} more fields are not listed (the whole document is under \"View source\")",
    "ontology.moreValues": "({more} more values are not listed)",
    "ontology.valueTruncated": "({n} chars — the whole document is under \"View source\")",
    "ontology.search": "Search classes, slots, enums, individuals, axioms",
    "ontology.axioms": "Axioms",
    "ontology.axioms.none": "This ontology carries no axiom layer (not an OWL source, or it states no restriction / equivalence / disjointness)",
    "ontology.reasoning": "Reasoning",
    "ontology.reasoning.engine": "engine {engine} ({source})",
    "ontology.reasoning.source.default": "default",
    "ontology.reasoning.source.request": "on request",
    "ontology.reasoning.source.fallback": "fallback",
    "ontology.reasoning.consistent": "consistent",
    "ontology.reasoning.inconsistent": "inconsistent",
    "ontology.reasoning.ok": "available",
    "ontology.reasoning.unavailable": "unavailable",
    "ontology.reasoning.fallback": "DL unavailable: {reason}",
    "ontology.reasoning.pending": "not computed yet: {engines} — use \"Run reasoning\" above",
    "ontology.reasoning.unsat": "Unsatisfiable: {list}",
    "ontology.reasoning.conflicts": "{n} conflict(s): {list}",
    "ontology.reasoning.skipped": "not run: {reason}",
    "ontology.reasoning.inferred": "inferred: types {types} · hierarchy {hierarchy} · sameAs {sameAs} (inferred is not asserted)",
    "ontology.reasoning.disagreement": "The two engines disagree on {field} (RL={rl} / DL={dl}; {preferred} is shown)",

    "ontology.axiom.legend": "How to read these lines",
    "ontology.axiom.legendText":
      "Each line is a plain sentence with the OWL keyword kept in parentheses. cardinality n = exactly n (not at least); someValuesFrom = at least one; equivalence defines a class, it does not assert equality; inferred is not asserted. Pairwise disjointness is merged into one line.",
    "ontology.axiom.category.restriction": "Restrictions",
    "ontology.axiom.category.equivalence": "Equivalences",
    "ontology.axiom.category.disjoint": "Disjointness",
    "ontology.axiom.category.classExpression": "Class expressions",
    "ontology.axiom.category.property": "Property axioms",
    "ontology.axiom.category.individual": "Individual axioms",
    "ontology.axiom.category.import": "Imports",
    "ontology.axiom.category.other": "Other",
    "ontology.axiom.raw": " ({raw})",
    "ontology.axiom.owner": "{owner}: {clause}",
    "ontology.axiom.listSep": ", ",
    "ontology.axiom.and": "{a} and {b}",
    "ontology.axiom.or": "{a} or {b}",
    "ontology.axiom.not": "not {a}",
    "ontology.axiom.oneOf": "one of {list}",
    "ontology.axiom.minCardinality": "at least {n}{filler}",
    "ontology.axiom.maxCardinality": "at most {n}{filler}",
    "ontology.axiom.cardinality": "exactly {n}{filler}",
    "ontology.axiom.someValuesFrom": "at least one {filler}",
    "ontology.axiom.allValuesFrom": "only {filler}",
    "ontology.axiom.hasValue": "has value {value}",
    "ontology.axiom.equivalent": "{left} is equivalent to {right}",
    "ontology.axiom.disjointPair": "{a} and {b} are disjoint",
    "ontology.axiom.disjointGroup": "mutually disjoint: {list} (pairwise)",
    "ontology.axiom.subPropertyOf": "{sub} is a sub-property of {sup}",
    "ontology.axiom.inverseOf": "{a} and {b} are inverse properties",
    "ontology.axiom.chains": "{property} follows from the chain {chain}",
    "ontology.axiom.characteristic": "{property} is {kind}",
    "ontology.axiom.char.functional": "functional (at most one value per subject)",
    "ontology.axiom.char.inverseFunctional": "inverse functional (at most one subject per value)",
    "ontology.axiom.char.transitive": "transitive",
    "ontology.axiom.char.symmetric": "symmetric",
    "ontology.axiom.char.asymmetric": "asymmetric",
    "ontology.axiom.char.reflexive": "reflexive",
    "ontology.axiom.char.irreflexive": "irreflexive",
    "ontology.axiom.sameAs": "{a} and {b} are the same individual",
    "ontology.axiom.differentFrom": "{a} and {b} are different individuals",
    "ontology.axiom.import": "imports {iri}: {status}",
    "ontology.axiom.import.ok": "followed",
    "ontology.axiom.import.error": "failed",
    "ontology.axiom.import.unfollowed": "not followed",
    "ontology.axiom.expr.unionOf": "{owner} is the union of {list}",
    "ontology.axiom.expr.intersectionOf": "{owner} is the intersection of {list}",
    "ontology.axiom.expr.complementOf": "{owner} is the complement of {list}",
    "ontology.axiom.expr.oneOf": "{owner} is one of {list}",
    "ontology.axiom.expr.disjointUnionOf": "{owner} is the disjoint union of {list}",
    "ontology.reasoning.run": "Run reasoning",
    "ontology.reasoning.running": "Reasoning…",
    "ontology.reasoning.engineLabel": "Reasoning engine",
    "ontology.reasoning.engine.auto": "auto",
    "ontology.reasoning.failed": "Reasoning failed: {detail}",
    "ontology.reasoning.dlUnavailable": "DL cannot run: {detail} — try RL instead",
    "ontology.reasoning.inferredDetail": "Inferred detail",
    "ontology.inferred.parents": "inferred parent",
    "ontology.inferred.types": "inferred type",

    "time.just": "just now",
    "time.minutes": "{n} min ago",
    "time.hours": "{n} h ago",

    "dur.under": "under 1s",
    "dur.s": "{n}s",
    "dur.ms": "{m}m {s}s",
    "dur.hm": "{h}h {m}m",
    "took.hint": "From your message to this answer arriving",
    "agent.title": "Assistant",
    "agent.drawer": "Assistant panel",
    "splitter.side": "Resize the sidebar",
    "splitter.drawer": "Resize the assistant panel",
    "reading.group": "Conversation width",
    "reading.comfortable": "Comfort",
    "reading.wide": "Wide",
    "reading.full": "Full",
    "dock.toggle": "Dock",
    "dock.hint": "Docked: the conversation makes room. Floating: it covers the conversation",
    "dock.toolnarrow": "Too narrow to dock — widen the window, or narrow the sidebar",
    "agent.close": "Close",
    "agent.input": "Message to the assistant",
    "agent.online": "online",
    "agent.offline": "not connected",
    "agent.elsewhere": "The assistant is running in another tab",
    "agent.ready": "connected, {n} capabilities available",
    "agent.thinking": "Answering…",
    "agent.placeholder": "Ask about this panel, or tell me to change it",
    "agent.clear": "Clear",
    "agent.stop": "Stop",
    "agent.cleared": "Conversation cleared",
    "agent.cancelled": "The turn was cancelled",
    "agent.failed": "The turn failed",
    "agent.empty": "The turn produced no text",
    "agent.confirm.ok": "Confirm",
    "msg.task_gone":
      "The agent no longer has this task (its service may have restarted, or its task table was cleared), so this turn ends here",
    "msg.cancelled_locally": "The agent no longer has this task, so it was stopped locally",
    "msg.agent_retired":
      "Another agent serves that address now, so this turn ends here; the history stays, but nothing more can be sent",
    "msg.agent_gone":
      "The agent was removed from the panel, so this turn ends here; the history stays",
    // Action first: the pending line is one nowrap line with an ellipsis, so whatever
    // is at the end is what a narrow window loses.
    "sync.stalled": "No progress from this turn — press Stop to end it; retrying every {n} s",
    "sync.auth":
      "No progress from this turn — the panel token is wrong; press Stop or reload the page to be asked for it",
    "community.open": "Community",
    "settings.open": "Settings",
    "settings.title": "Settings",
    "settings.sub": "Notification preferences live in this browser; the DingTalk channel is stored on the server.",
    "settings.enabled": "Tell me when a task finishes",
    "settings.enabled.hint":
      "The reminder is an in-page toast; sound and system notifications are separate switches below.",
    "settings.sound": "Play a sound",
    "settings.tone": "Tone",
    "settings.tone.chime": "Chime",
    "settings.tone.bell": "Bell",
    "settings.tone.blip": "Blip",
    "settings.preview": "Preview",
    "settings.volume": "Volume",
    "settings.background": "Only while this page is in the background",
    "settings.background.hint":
      "While this is on, a page you are looking at stays quiet; the reminder waits until you switch tabs.",
    "settings.desktop": "Also send a system notification",
    "settings.desktop.granted": "This browser allows notifications.",
    "settings.desktop.default": "Turning this on asks the browser for permission.",
    "settings.desktop.denied":
      "The browser denied notifications — allow them in the site settings, then try again.",
    "settings.desktop.unsupported": "This browser has no system notifications (Notification API).",
    "settings.reset": "Restore defaults",
    "settings.close": "Close",
    "settings.previewFailed": "This browser cannot play a sound (no AudioContext)",
    "settings.dingtalk": "DingTalk",
    "settings.dingtalk.sub": "The panel forwards DingTalk messages to an agent and sends the answer back; the conversation lives in the session list.",
    "settings.dingtalk.clientId": "Client ID",
    "settings.dingtalk.clientSecret": "Client Secret",
    "settings.dingtalk.secret.kept": "saved — leave blank to keep it",
    "settings.dingtalk.agent": "Forward to",
    "settings.dingtalk.agent.none": "(none)",
    "settings.dingtalk.enabled": "Enable the DingTalk channel",
    "settings.dingtalk.card": "Reply with cards",
    "settings.dingtalk.card.hint": "A card renders Markdown and can say \u201cworking\u201d before the answer exists. Build an AI card on DingTalk's card platform first.",
    "settings.dingtalk.cardTemplate": "Card template ID",
    "settings.dingtalk.save": "Save",
    "settings.dingtalk.saved": "DingTalk settings saved",
    "settings.dingtalk.commands": "In DingTalk, send /list to see the agents and /use <name> to switch.",
    "settings.dingtalk.install": "This section needs websockets: pip install \"open-agent-control-panel[dingtalk]\"",
    "settings.dingtalk.unreadable": "Could not read the DingTalk settings from the server. The form stays hidden so a save cannot wipe what is stored.",
    "settings.dingtalk.retry": "Retry",
    "settings.dingtalk.state.off": "Not enabled",
    "settings.dingtalk.state.incomplete": "Missing a field or two",
    "settings.dingtalk.state.connecting": "Connecting to DingTalk…",
    "settings.dingtalk.state.online": "Connected — messages go to the bound agent",
    "settings.dingtalk.state.error": "Not connected; retrying shortly",
    "settings.dingtalk.state.denied": "DingTalk refused these credentials",
    "settings.dingtalk.state.unsupported": "websockets is missing, so it cannot connect",
    "settings.dingtalk.state.unknown": "Unknown: the panel did not answer for the status",
    "settings.dingtalk.loading": "Reading the server settings…",
    "notify.done": "“{title}” is done",
    "notify.done.title": "Task finished",
    "notify.agent.done": "The assistant has answered",
    "notify.agent.title": "Assistant answered",

    "error.generic": "Something went wrong",
  },
};

let lang = detectLang();

function detectLang() {
  const stored = localStorage.getItem(LANG_KEY);
  if (stored === "zh" || stored === "en") return stored;
  return (navigator.language || "").toLowerCase().startsWith("en") ? "en" : "zh";
}

function t(key, vars) {
  const template = (DICT[lang] && DICT[lang][key]) || (DICT.zh && DICT.zh[key]) || key;
  if (!vars) return template;
  return template.replace(/\{(\w+)\}/g, (whole, name) =>
    Object.prototype.hasOwnProperty.call(vars, name) ? String(vars[name]) : whole,
  );
}

function stateLabel(code) {
  const value = (DICT[lang] || {})[`state.${code}`] || (DICT.zh || {})[`state.${code}`];
  return value || code || "";
}

/* ------------------------------------------------------------------ 工具 */

const $ = (selector) => document.querySelector(selector);

function fmtTime(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString(lang === "zh" ? "zh-CN" : "en-GB", {
    hour: "2-digit",
    minute: "2-digit",
  });
}

function relTime(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const seconds = (Date.now() - date.getTime()) / 1000;
  if (seconds < 60) return t("time.just");
  if (seconds < 3600) return t("time.minutes", { n: Math.floor(seconds / 60) });
  if (seconds < 86400) return t("time.hours", { n: Math.floor(seconds / 3600) });
  return date.toLocaleDateString(lang === "zh" ? "zh-CN" : "en-GB", {
    month: "short",
    day: "numeric",
  });
}

function toast(message, kind = "ok") {
  const root = $("#toast-root");
  const node = document.createElement("div");
  node.className = "toast";
  if (kind === "error" || kind === "warn") node.classList.add(kind);
  node.textContent = message;
  root.appendChild(node);
  // A warning is something to act on ("the assistant is in another tab"), so it
  // lives as long as an error rather than blinking past.
  setTimeout(() => node.remove(), kind === "ok" ? 2400 : 5000);
}

function autosize(textarea) {
  textarea.style.height = "auto";
  textarea.style.height = `${Math.min(textarea.scrollHeight, 180)}px`;
}

/** 隐私模式下读 localStorage 本身就会抛 —— 交给偏好控制器的是「有或没有」。 */
/* -------------------------------------------------------------- API 层 */

/**
 * 发一次面板请求：口令头、accept-language、JSON 体与 401 口令门全在这一处。
 * `api()` 与 `apiText()` 只是它上面的一层「怎么读响应体」——
 * 一份鉴权管道抄两遍，口令流程一变就只会改到其中一份。
 */
async function panelFetch(path, options = {}) {
  const headers = { "accept-language": lang === "zh" ? "zh-CN,zh;q=0.9" : "en" };
  const init = { ...options, headers };
  if (options.body !== undefined && typeof options.body !== "string") {
    headers["content-type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (token) headers["x-panel-token"] = token;

  const response = await fetch(path, init);
  if (response.status === 401 && !options.noAuthPrompt) {
    const payload = await response.json().catch(() => null);
    if (payload && payload.code === "panel_token_required") {
      openTokenDialog();
      const denied = new Error(t("token.required"));
      denied.code = "panel_token_required";
      throw denied;
    }
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const detail = payload && (payload.detail || payload.message);
    const error = new Error(typeof detail === "string" && detail ? detail : t("error.generic"));
    // The card validator answers with a problem list under detail.problems; keep
    // the whole payload so the dialog can show it rather than one flat sentence.
    error.payload = payload;
    // The stable code rides along so a caller can branch on it without matching
    // prose — the poll needs to tell "wrong token" from "panel is down".
    error.code = payload && payload.code;
    throw error;
  }
  return response;
}

async function api(path, options = {}) {
  const response = await panelFetch(path, options);
  if (response.status === 204) return null;
  return response.json();
}

/* ------------------------------------------------------------------ 本体 */

/**
 * 取一段纯文本（本体原文）。与 `api()` 同一条口令与错误形状，只是不解析 JSON：
 * 原文是一份 YAML/TTL 文档，不是 JSON，用 `api()` 会把它当成坏响应。
 */
async function apiText(path) {
  const response = await panelFetch(path);
  return response.text();
}

/* ------------------------------------------------------------------ 状态 */

/**
 * 布局控制器。`wanted`（人要的，落盘）与 `applied`（这个视口下做到的）
 * 是两层 —— 在小窗口里打开一次页面，不该把人选的 480px 永久压成 320px。
 */
let layout = null;

const state = {
  agents: [],
  agentId: null,
  sessions: [],
  session: null,
  draft: false,
  q: "",
  busy: false,
  // 还没发出去的图片：{ name, mime, size, data(base64), preview(data URL) }
  pending: [],
  limits: { ...IMAGE_LIMITS },
  // 「这一拍没拿到进度」——不是这一轮的状态，而是**我们**和面板之间断了。
  // 值就是**原因**（`"stalled"` 会重试，`"auth"` 不会：口令不对重试一万次也一样），
  // 待定气泡按它选句子。它只影响那句提示，不影响 session.state。
  syncStalled: null,
};

/**
 * 任务完成提醒的偏好。`null` 只在 boot 之前成立 —— 设置面板、轮询与助手抽屉
 * 全部经过它，于是「页面里关掉了、某个角落还在响」没有第二条路。
 */
let notifyStore = null;

let pollTimer = null;
/** 轮询节奏。提示语里的秒数由这些常量推出来 —— 改一个数就该改一处。 */
const POLL_FIRST_MS = 1200;
const POLL_MS = 1500;
const POLL_STALLED_MS = 15000;
// 每一次轮询都有一个「代」。只看会话 id 不够：重新打开同一个会话时 id 没变，
// 上一轮那个还在 await 的 tick 会带着同一个 id 回来。
let pollGen = 0;

/* -------------------------------------- 完成提醒（notify.js 是唯一真源） */

/** 系统通知的权限。没有 Notification API 时是 `unsupported`，不是「被拒绝」。 */
function notifyPermission() {
  return typeof Notification === "undefined" ? "unsupported" : Notification.permission;
}

/**
 * 发一条系统通知。权限在这一刻被撤销、或系统关掉了通知时 `new Notification`
 * 会抛：只留一条控制台记录，不让一次没弹出影响任务本身。
 */
function desktopNotification(title, body, onOpen) {
  try {
    const note = new Notification(title, { body });
    note.onclick = () => {
      try {
        window.focus();
      } catch {
        /* 有些环境不允许聚焦，但「跳到那段会话」仍然该发生 */
      }
      try {
        if (typeof onOpen === "function") onOpen();
      } finally {
        note.close();
      }
    };
  } catch (error) {
    // 权限可能刚被撤销、系统也可能关掉了通知。页面里的 toast 已经发生过，
    // 这里只留一条记录：一次弹不出来不该把「任务完成」这件事也弄坏。
    console.warn("system notification failed", error);
  }
}

/** 一行话：系统通知里不该出现几十行 Markdown。 */
function clipLine(text, max = 120) {
  return String(text || "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, max);
}

/**
 * 后台页面上的 toast 会在两秒多后自己消失 —— 人回来时什么也看不到。所以页面
 * 在后台时先挂起这一条，等它重新可见再弹；声音与系统通知仍然当场发生。
 */
const pendingToasts = [];
let toastsBound = false;

function flushPendingToasts() {
  if (document.hidden || !pendingToasts.length) return;
  for (const { message, kind } of pendingToasts.splice(0)) toast(message, kind);
}

// 监听器只挂一次、由模块级队列兜着：每次提醒各挂一个的话，一个整夜没回来
// 的标签页会攒下一串，回来时同时炸出好几条；页面走了还要把它们清掉，别让
// 不属于这个页面的提示活过页面。
function bindToastFlush() {
  if (toastsBound) return;
  toastsBound = true;
  document.addEventListener("visibilitychange", flushPendingToasts);
  window.addEventListener("pagehide", () => {
    pendingToasts.splice(0);
  });
}

function toastWhenVisible(message, kind = "ok") {
  if (!document.hidden) {
    toast(message, kind);
    return;
  }
  // 同一条提示挂两次没有意义（同一个会话重复完成是同一句话）：后一次顶掉
  // 前一次的位置。
  const seen = pendingToasts.findIndex((item) => item.message === message && item.kind === kind);
  if (seen >= 0) pendingToasts.splice(seen, 1);
  pendingToasts.push({ message, kind });
  bindToastFlush();
}

/**
 * 「这一轮做完了」。轮询与助手抽屉都走这里 —— 该不该提醒、怎么提醒只在
 * notify.js 的 completionPlan 里判一次。
 */
function notifyDone({ source = "session", session = null, text = "" } = {}) {
  if (!notifyStore) return;
  // 助手的一轮回答不算「任务完成」那种等待：人正看着抽屉时，回答本身就在屏幕上，
  // 再响一声只是噪音。它只在页面在后台时提醒 —— 那时你才真的需要被叫回来。
  // （A2A 的那一轮不同：它是用户点名要「完成时告诉我」的那件事，按设置提醒。）
  if (source === "agent" && !document.hidden) return;
  const settings = notifyStore.state;
  const plan = completionPlan(settings, {
    hidden: Boolean(document.hidden),
    permission: notifyPermission(),
  });
  if (!plan.notify) return;

  const title = (session && session.title) || t("session.untitled");
  toastWhenVisible(source === "agent" ? t("notify.agent.done") : t("notify.done", { title }));
  if (plan.sound) playSound(settings.tone, settings.volume);
  if (!plan.desktop) return;

  if (source === "agent") {
    desktopNotification(t("notify.agent.title"), clipLine(text) || t("notify.agent.done"));
    return;
  }
  // 系统通知里说清是哪一段：智能体名 + 会话标题。点它跳到那段会话 ——
  // 人已经在里面时不跳，免得把正在读的位置扯走。
  // 用会话自己带的名字，而不是此刻页面上的智能体：这一拍之前 await 过，
  // 期间用户可能已经换了智能体，`currentAgent()` 会把「别人的名字」写到这条
  // 通知上。
  const where = [session && session.agentName, session && session.title].filter(Boolean).join(" · ");
  const target =
    session && session.id && session.agentId
      ? `#/a/${encodeURIComponent(session.agentId)}/${encodeURIComponent(session.id)}`
      : "";
  desktopNotification(t("notify.done.title"), where || title, () => {
    if (target && (!state.session || state.session.id !== session.id)) go(target);
  });
}

/* ------------------------------------------------------------------ 渲染 */

function applyLang() {
  document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
  document.title = t("brand");
  document.querySelectorAll("[data-i18n]").forEach((node) => {
    node.textContent = t(node.dataset.i18n);
  });
  document.querySelectorAll("[data-i18n-ph]").forEach((node) => {
    node.placeholder = t(node.dataset.i18nPh);
  });
  document.querySelectorAll("[data-i18n-title]").forEach((node) => {
    node.title = t(node.dataset.i18nTitle);
  });
  // aria-label 是可访问名，会盖过 title：写在 HTML 里的中文常量必须跟着语言走。
  document.querySelectorAll("[data-i18n-aria]").forEach((node) => {
    node.setAttribute("aria-label", t(node.dataset.i18nAria));
  });
  const toggle = $("#lang");
  if (toggle) toggle.textContent = lang === "zh" ? "English" : "中文";
}

/**
 * Apply a theme. `auto` removes the attribute so the stylesheet's
 * prefers-color-scheme block decides — the same block that already existed.
 *
 * 归一化与 DOM 写入在 `theme.js`：社区页读同一个 key、走同一条规则。
 */
function applyTheme(theme) {
  const value = applyThemeValue(document.documentElement, theme);
  // 写回也走 theme.js：key 与「写不进就静默」的判据只有一份。这里曾经自己
  // `localStorage.setItem(THEME_KEY, …)`，而 key 已经搬走 —— 写回抛
  // ReferenceError、被 catch 吞掉，主题看着生效、刷新就没了。
  storeTheme(value);
  return value;
}

function setLang(next) {
  lang = next === "en" ? "en" : "zh";
  localStorage.setItem(LANG_KEY, lang);
  applyLang();
  renderAll();
  // The drawer's hint and thinking line are written by script, not `data-i18n`;
  // without this they keep the language they were last written in.
  if (window.oacp && window.oacp.agent && window.oacp.agent.relabel) window.oacp.agent.relabel();
  const input = $("#input");
  if (input) autosize(input);
}

function currentAgent() {
  return state.agents.find((agent) => agent.id === state.agentId) || null;
}

function renderAll() {
  renderAgents();
  renderSessions();
  renderTop();
  renderChat();
  renderComposer();
}

function renderAgents() {
  const box = $("#agent-list");
  $("#agent-count").textContent = String(state.agents.length);
  if (!state.agents.length) {
    box.innerHTML = `<div class="pad small muted">${esc(t("agents.none"))}</div>`;
    return;
  }
  const needle = state.q.trim().toLowerCase();
  const items = state.agents.filter((agent) => {
    if (!needle) return true;
    const haystack = `${agent.name || ""} ${agent.description || ""}`.toLowerCase();
    return haystack.includes(needle);
  });
  if (!items.length) {
    box.innerHTML = `<div class="pad small muted">${esc(t("agents.empty"))}</div>`;
    return;
  }
  box.innerHTML = items
    .map((agent) => {
      const sub = t("agents.count", { n: agent.sessionCount || 0 });
      const offline = ["down", "retired"].includes(agent.status)
        ? ` · ${stateLabel(agent.status)}`
        : "";
      return `<button class="item ${agent.id === state.agentId ? "active" : ""}"
                      data-agent="${esc(agent.id)}" type="button">
        <span class="dot ${agent.status === "ok" ? "ok" : agent.status === "retired" ? "retired" : "down"}"></span>
        <span class="item-main">
          <span class="item-title">${esc(agent.name || agent.url)}</span>
          <span class="item-sub">${esc(sub)}${esc(offline)}</span>
        </span>
      </button>`;
    })
    .join("");
}

function renderSessions() {
  const group = $("#session-group");
  group.hidden = !state.agentId;
  const box = $("#session-list");
  if (!state.agentId) {
    box.innerHTML = "";
    return;
  }
  const rows = state.sessions.map((session) => {
    const active = state.session && session.id === state.session.id ? "active" : "";
    const working = session.state === "working" ? '<span class="dot working"></span>' : "";
    return `<button class="item ${active}" data-session="${esc(session.id)}" type="button">
      <span class="item-main">
        <span class="item-title">${esc(session.title || t("session.untitled"))}</span>
        <span class="item-sub">${esc(relTime(session.updatedAt))} · ${esc(stateLabel(session.state))}</span>
      </span>${working}
    </button>`;
  });
  if (state.draft) {
    rows.unshift(`<button class="item active" data-session="" type="button">
      <span class="item-main">
        <span class="item-title">${esc(t("session.untitled"))}</span>
        <span class="item-sub">${esc(t("sessions.none"))}</span>
      </span>
    </button>`);
  }
  box.innerHTML = rows.join("") || `<div class="pad small muted">${esc(t("sessions.empty"))}</div>`;
}

function renderTop() {
  const top = $("#top");
  // 轮询每来一条消息就会重画整块顶栏，而三段控件是里面唯一的可聚焦元素 ——
  // 不还原的话，正在用 Tab/方向键切宽度的人会在下一块流式消息到达时被打断，
  // 焦点掉到 body。
  const focusBefore = document.activeElement;
  const restore =
    focusBefore && focusBefore.dataset && focusBefore.dataset.act === "reading" && top.contains(focusBefore)
      ? focusBefore.dataset.value
      : null;
  const agent = currentAgent();
  if (!agent) {
    top.innerHTML = "";
    return;
  }
  const session = state.session;
  const crumb = session
    ? `<div class="crumb">
         <span>${esc(session.title || t("session.untitled"))}</span>
         <button class="link" data-act="rename" type="button">${esc(t("rename"))}</button>
         <button class="link" data-act="delete-session" type="button">${esc(t("delete"))}</button>
       </div>`
    : "";
  const stop =
    session && session.state === "working"
      ? `<button class="btn sm" data-act="stop" type="button">${esc(t("stop"))}</button>`
      : "";
  // 三档由人自己切。没有这个控件，模型能改而人不能 —— 那正是这个仓库
  // 最不该出现的形状（能力只活在模型那一边）。
  // 回落到 layout.js 的默认值，不写字面量：`READING_NAMES[0]` 恰好是
  // "comfortable" 只是顺序上的巧合，改一次顺序就会静默变成一个都没按下的控件。
  const reading = layout ? layout.state.reading : READING_DEFAULT;
  const preset = (name) =>
    `<button class="seg" data-act="reading" data-value="${name}" type="button"` +
    ` aria-pressed="${reading === name}">${esc(t(`reading.${name}`))}</button>`;
  const readingControl = `<div class="segmented" role="group" aria-label="${esc(t("reading.group"))}">${READING_NAMES.map(preset).join("")}</div>`;
  top.innerHTML = `
    <div class="agent-head">
      <div class="agent-line">
        <span class="dot ${agent.status === "ok" ? "ok" : agent.status === "retired" ? "retired" : "down"}"></span>
        <h1>${esc(agent.name || agent.url)}</h1>
      </div>
      <p class="agent-desc">${esc(agent.description || "")}</p>
      ${crumb}
    </div>
    <div class="top-actions">
      ${readingControl}
      ${stop}
      ${agent.ontology && agent.ontology.state === "declared" && agent.status !== "retired"
        ? `<button class="btn sm ghost" data-act="ontology" type="button">${esc(t("ontology"))}</button>`
        : ""}
      <button class="btn sm ghost" data-act="info" type="button">${esc(t("info"))}</button>
      <button class="btn sm ghost" data-act="remove-agent" type="button">${esc(t("remove"))}</button>
    </div>`;
  if (restore) {
    const again = top.querySelector(`[data-act="reading"][data-value="${restore}"]`);
    if (again) again.focus({ preventScroll: true });
  }
}

/**
 * 把布局的真实状态写回那几个控件。
 *
 * 拖拽时每帧都会触发一次（rAF），所以这里只做两次查询，不重渲染任何东西。
 */
function paintLayoutControls() {
  if (!layout) return;
  // 不叫 `state`：这个文件里 `state` 是整个应用的会话/智能体状态，遮蔽它
  // 之后，任何以后想读 `state.session` 的人都会静默拿到布局快照。
  const now = layout.state;
  document.querySelectorAll('[data-act="reading"]').forEach((node) => {
    node.setAttribute("aria-pressed", String(node.dataset.value === now.reading));
  });
  const dock = $("#agent-dock");
  if (dock) {
    dock.setAttribute("aria-pressed", String(now.docked));
    // 窗口装不下停靠时，让它看起来「能点、点了没反应」比禁用更糟。
    const stuck = !now.dockable;
    dock.setAttribute("aria-disabled", String(stuck));
    const key = stuck ? "dock.toolnarrow" : "dock.hint";
    // 两个都写：`dataset.i18nTitle` 让下一次切语言能跟着翻译，`title` 让现在生效。
    dock.dataset.i18nTitle = key;
    dock.title = t(key);
  }
}

function emptyState(title, hint) {
  return `<div class="empty"><h2>${esc(title)}</h2><p>${esc(hint)}</p></div>`;
}

function renderChat() {
  const chat = $("#chat");
  const agent = currentAgent();
  if (!agent) {
    chat.innerHTML = state.agents.length
      ? emptyState(t("empty.noAgent"), t("empty.noAgent.hint"))
      : `${emptyState(t("empty.noAgents"), t("empty.noAgents.hint"))}
         <div class="empty"><button class="btn primary" data-act="add-agent" type="button">${esc(t("add"))}</button></div>`;
    return;
  }
  const session = state.session;
  const messages = session ? session.messages : [];
  if (!messages.length) {
    chat.innerHTML = emptyState(t("empty.chat"), t("empty.chat.hint"));
    return;
  }
  const rows = messages.map((message) => {
    const role = message.role === "user" ? "user" : message.role === "error" ? "error" : "agent";
    // 只有 agent 的回答走 Markdown。用户自己的输入与错误提示留在纯文本 ——
    // 否则人打一句「# 标题」会莫名其妙变成大标题，而错误文案本来就是服务端
    // 拼好的整句。
    const body = messageText(message);
    const html = role === "agent" ? renderMarkdown(body) : esc(body);
    const cls = role === "agent" ? "bubble md" : "bubble";
    // 图与文分开渲染：文字要保留换行与转义，图要有自己的尺寸规则。src 先留空，
    // 由 hydrateAttachments 用带口令的请求填上 —— <img src> 带不了请求头。
    const files = (message.attachments || []).map(attachmentNode).join("");
    if (!html && !files) return "";
    // 用时只挂在回答上（服务端只为 agent / error 给 tookSec；用户自己的那条是
    // 计时起点，不是回答）。拿不到就什么都不画 —— 不写一个 0 秒。
    const took = formatDuration(message.tookSec, t);
    return `<div class="msg ${role}">
      ${files ? `<div class="files">${files}</div>` : ""}
      ${html ? `<div class="${cls}">${html}</div>` : ""}
      <div class="meta">${esc(fmtTime(message.at))}${
        took ? `<span class="took" title="${esc(t("took.hint"))}"> · ${esc(took)}</span>` : ""
      }</div>
    </div>`;
  });
  if (session && session.state === "working") {
    // `progress.text` 是 agent 这一拍正在做什么；没有就退回「正在处理…」。
    // 它是状态而不是回答 —— 所以留在这一个气泡里替换，绝不进上面的消息列表。
    const line = pendingLine(session);
    rows.push(pendingNode(line.progress, line.fallback));
  }
  const nearBottom = chat.scrollHeight - chat.scrollTop - chat.clientHeight < 120;
  chat.innerHTML = rows.join("");
  if (nearBottom || chat.scrollTop === 0) chat.scrollTop = chat.scrollHeight;
  // 图是异步到的：填完再贴一次底边，否则图一出来就把位置顶走。
  hydrateAttachments(chat, () => {
    if (nearBottom) chat.scrollTop = chat.scrollHeight;
  });
}

/**
 * 只换掉「正在处理…」那一块。
 *
 * 进度可能每 1.5 秒换一句话。为此整段 `renderChat()` 是不行的：它会把整份历史
 * 重新 Markdown 渲染一遍、每张图重新解码一次，而且 `innerHTML` 一换、`scrollTop`
 * 归零，正在往上翻历史的人会被拽回底部。变化的只有一个节点，就只动这一个。
 */
function renderPending() {
  const chat = $("#chat");
  if (!chat || !state.session) return;
  const node = chat.querySelector(".msg.pending > .pending");
  // 没有可更新的气泡：整段重画也建不出它 —— 没有消息时 renderChat 会提前返回
  // 去显示空状态。真正「刚进入 working」的那一拍走的是 advanced 分支，那时已经
  // 整段重画过了，所以这里安静地不动就是对的。
  if (!node) return;
  const line = pendingLine(state.session);
  fillPending(node, line.progress, line.fallback);
}

/**
 * 待定气泡此刻该说哪句话。
 *
 * 三档：一句进度、`正在处理…`、以及**拿不到进度**时的那一句。第三档不是装饰 ——
 * 提示 toast 只活 5 秒，而「对方正在处理」会一直挂在那儿：一条永远不动、又说不出
 * 为什么的进度，正是这个 bug 的样子，只不过这次原因换成了我们自己的网络。
 */
function pendingLine(session) {
  if (state.syncStalled) return { progress: null, fallback: stalledText() };
  return { progress: session.progress, fallback: t("pending") };
}

/** 「取不到进度」那一句：原因选句子，秒数只有一处来源，句子只拼一次。 */
function stalledText() {
  if (state.syncStalled === "auth") return t("sync.auth");
  return t("sync.stalled", { n: POLL_STALLED_MS / 1000 });
}

// 一条附件要么是张图（src 由 hydrateAttachments 后填），要么是一枚说明为什么
// 没有图的 chip。后者也占一行：agent 回了一个 PDF 这件事本身是要让人看见的，
// 静默丢掉才是真的丢信息。
function attachmentNode(file) {
  if (file.skipped) {
    const why = t(`attach.skip.${file.skipped}`, { name: file.name });
    // 原因要看得见，不能只藏在 title 里：触屏没有悬停，键盘也到不了这个 span。
    // 原因文案自带 {name}，所以文件名不会丢。
    // 它不可点：没有字节的附件点开只能看到一个空层。
    return `<span class="attachment-skip" title="${esc(file.name)}">${esc(why)}</span>`;
  }
  const label = t("preview.open", { name: file.name });
  // 唯一的未转义属性插值：id 现在是 int，但不该让 id 的形状决定这里安不安全。
  const id = esc(file.id);
  if (classify(file) === "image") {
    // 图外面包一个真按钮：按钮天然可 Tab、可 Enter / 空格，触屏与鼠标同一个
    // 手势，不需要另写一套键位映射。
    return `<button class="thumb" type="button" data-preview="${id}" aria-label="${esc(label)}">
      <img class="sent" data-attach="${id}" alt="${esc(file.name)}" title="${esc(file.name)}" />
    </button>`;
  }
  // 非图片：一枚文件卡。名字 + 类型 + 体积，足够让人决定要不要点开。
  const meta = fileMeta(file);
  return `<button class="thumb attachment-file" type="button" data-preview="${id}" aria-label="${esc(label)}">
    <span class="attachment-file-name">${esc(file.name)}</span>
    <span class="attachment-file-meta">${esc(meta)}</span>
  </button>`;
}

/**
 * 一条消息的正文。
 *
 * `code` 存在时，这句话是**面板**写的（远端丢了任务、本地终止）——句子在读取时
 * 按当前语言翻出来，`text` 只留 agent 自己的原话。没有 `code` 就是 agent 的话，
 * 一个字都不动。
 */
function messageText(message) {
  if (!message.code) return message.text || "";
  const said = t(message.code);
  const detail = (message.text || "").trim();
  // `t()` 对不认识的键原样返回键名。把 `msg.task_gone` 印进对话等于把人当内部人 ——
  // 认不出这个码就退回技术细节，那至少还是 agent 说的话。
  if (said === message.code) return detail;
  return detail ? `${said}\n\n${detail}` : said;
}

function renderComposer() {
  const form = $("#composer");
  form.hidden = !state.agentId;
  const input = $("#input");
  if (form.hidden) return;
  const working = Boolean(state.session && state.session.state === "working");
  // 闸门只写在 blockedNow / takesImagesNow 里，粘贴走同一对判据 ——
  // 两处各写一遍，就会出现「按钮是灰的、粘贴却进得去」。
  const blocked = blockedNow();
  // 「卡片声明了输入类型，且其中没有 image/*」才关掉入口。卡片没声明（null）
  // 时照常允许 —— 没声明不等于不支持，让 agent 自己去拒绝。
  const takesImages = takesImagesNow();
  input.disabled = blocked;
  input.placeholder = working ? t("composer.busy") : t("composer.placeholder");
  const attach = $("#attach");
  // 入口只由「忙碌 / 没有会话」关掉：卡片只收文本时，附一个 .txt 仍然有意义，
  // 整扇门都关上就把它一起关掉了。图片那一侧由 addFiles 按卡片判。
  attach.disabled = blocked;
  const attachLabel = takesImages ? t("attach.add") : t("attach.addText");
  attach.title = attachLabel;
  // aria-label 是可访问名，会盖过 title：只改 title 的话，卡片只收文本时
  // 屏幕阅读器听到的仍然是「添加图片」。
  attach.setAttribute("aria-label", attachLabel);
  renderAttachments();
  $("#send").disabled = blocked || (!input.value.trim() && !state.pending.length);
}

/* ------------------------------------------------------------------ 图片 */

function renderAttachments() {
  const strip = $("#attach-strip");
  if (!strip) return;
  strip.innerHTML = state.pending
    .map((item, index) => {
      // 文本附件没有缩略图可画：给一枚写着类型的文件卡，而不是一个 src=""
      // 的破图（浏览器会给它画一个带边框的空白方块）。
      const face = item.preview
        ? `<img src="${esc(item.preview)}" alt="${esc(item.name)}" />`
        : `<span class="chip-file">${esc(fileLabel(item))}</span>`;
      return `<figure class="chip" title="${esc(item.name)}">
        ${face}
        <button type="button" data-detach="${index}" aria-label="${esc(t("attach.remove"))}">×</button>
        <figcaption>${esc(shortName(item.name))}</figcaption>
      </figure>`;
    })
    .join("");
  strip.hidden = state.pending.length === 0;
}

/**
 * 让附件条里的名字不重样。
 *
 * `pastedName` 精确到秒、序号只在同一次粘贴内递增，所以同一秒里按两次
 * Ctrl+V 会拿到同一个名字。服务端按内容 hash 落库，两张图都不会丢；
 * 但附件条上并排两个 `screenshot-…`，人分不清哪张是哪张。
 */
function uniqueName(name) {
  const taken = new Set(state.pending.map((item) => item.name));
  if (!taken.has(name)) return name;
  const dot = name.lastIndexOf(".");
  const stem = dot > 0 ? name.slice(0, dot) : name;
  const ext = dot > 0 ? name.slice(dot) : "";
  let index = 2;
  while (taken.has(`${stem}-${index}${ext}`)) index += 1;
  return `${stem}-${index}${ext}`;
}

function shortName(name) {
  const text = String(name || "");
  if (text.length <= 18) return text;
  // 头尾都留。粘贴来的图名字只差时间戳（screenshot-20261112-092940.png），
  // 只留头部会让附件条上四张图长得一模一样 —— 命名本来就是为了分得清，
  // 显示层不能又把它截成同一个样子。尾部通常才是真正区分的那一段。
  // 尾部要留住完整的时间（`HHMMSS` 6 位）加扩展名 —— 取 9 位会砍掉小时的十位，
  // `092940` 与 `192940` 于是渲染成同一个 `screen…92940.png`，正好毁掉命名的目的。
  return `${text.slice(0, 6)}…${text.slice(-10)}`;
}

// 体积文案只有一份，在 preview.js：附件条、灯箱、报错必须说同一个数。
// 两份四舍五入迟早会在某个边界上互相矛盾（500 KB 与 1 MB）。
const sizeLabel = formatBytes;

function readAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error(t("attach.failed", { name: file.name })));
    reader.onload = () => {
      const result = String(reader.result || "");
      const comma = result.indexOf(",");
      if (comma < 0) return reject(new Error(t("attach.failed", { name: file.name })));
      // data URL 前半段是声明，真正要发给服务端的是逗号之后的 base64。
      resolve({ data: result.slice(comma + 1), preview: result });
    };
    reader.readAsDataURL(file);
  });
}

/* ------------------------------------------- 超限适配（只缩，不换内容） */

/**
 * 只在超限时动手：没超的一个字节都不碰。
 *
 * 三条护栏，少一条就成了「花里胡哨且悄悄改内容」：
 *   - 只缩尺寸、只做同格式重编码（PNG→PNG 保住 alpha，JPEG→JPEG 保住底色）；
 *   - GIF 不动：canvas 只出一帧，压缩动图等于把内容换掉；
 *   - 压不下来就把原图交回去，让服务端的 413 说真话，而不是前端假装成功。
 */
async function fitToLimit(file, maxBytes) {
  if (file.size <= maxBytes) return { file, shrunk: null };
  // 超过上限一个数量级的文件不尝试解码：`createImageBitmap` 的像素内存随边长平方
  // 增长，几十 MB 的 PNG（或一张只有 2 MB、却是 20000×20000 的纯色图）足以把标签页
  // 顶死，而它本来也压不回上限里 —— 直接交回原图，让「太大」这句话由 413 说。
  if (file.size > maxBytes * 8) return { file, shrunk: null };
  // 动图一律不压：GIF、APNG、动态 WebP。后两种的 MIME 就是 image/png 与
  // image/webp —— 只按 GIF 判，它们会被压成一张只剩第一帧的静止图，还被
  // 告知「已压缩」。静默换掉内容比拒收更糟，所以按 chunk 判真身。
  if (await isAnimatedImage(file)) {
    throw new Error(t("attach.gifTooBig", { name: file.name, max: sizeLabel(maxBytes) }));
  }
  const bitmap = await loadBitmap(file);
  if (!bitmap) return { file, shrunk: null }; // 解不开：原样交给服务端
  try {
    const plan = fitPlan(bitmap.width, bitmap.height);
    // 尺寸不超、字节超（高噪点的 PNG）：仍按原尺寸重编码一次；变不小就交回原图。
    if (!plan.length) plan.push({ width: bitmap.width, height: bitmap.height });
    for (const step of plan) {
      const blob = await drawToBlob(bitmap, step, file.type);
      if (!blob || blob.size > maxBytes) continue;
      return {
        file: new File([blob], file.name, { type: file.type }),
        shrunk: { width: step.width, height: step.height, to: blob.size },
      };
    }
    return { file, shrunk: null };
  } finally {
    if (bitmap.close) bitmap.close();
    if (bitmap.__revoke) URL.revokeObjectURL(bitmap.__revoke);
  }
}

function loadBitmap(file) {
  // EXIF 方向：手机截图/照片不声明就会转 90°，压出来是一张躺着的图。
  if (typeof createImageBitmap === "function") {
    return createImageBitmap(file, { imageOrientation: "from-image" }).catch(() => loadViaImg(file));
  }
  return Promise.resolve().then(() => loadViaImg(file));
}

function loadViaImg(file) {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      // 把 URL 挂到对象上，由 fitToLimit 的 finally 统一回收。
      img.__revoke = url;
      resolve(img);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      resolve(null);
    };
    img.src = url;
  });
}

function drawToBlob(bitmap, step, mime) {
  return new Promise((resolve) => {
    try {
      const canvas = document.createElement("canvas");
      canvas.width = step.width;
      canvas.height = step.height;
      const context = canvas.getContext("2d");
      if (!context) return resolve(null);
      context.drawImage(bitmap, 0, 0, step.width, step.height);
      // 只做同格式重编码：PNG 无损、不带质量参数，JPEG/WebP 用接近原图的档位。
      const quality = { "image/jpeg": 0.92, "image/webp": 0.9 }[mime];
      // 编码器不支持目标格式时会静默退回 PNG。那种 blob 的字节和 type 对不上，
      // 服务端嗅出来就会 415 —— 所以宁可放弃这一档。
      canvas.toBlob((blob) => resolve(blob && blob.type === mime ? blob : null), mime, quality);
    } catch {
      resolve(null);
    }
  });
}

/* ------------------------------------------------------------- 粘贴入口 */

/**
 * 粘贴只在「没有更该收这件事的地方」接管。
 *
 * 监听挂在 document 上：paste 只派发给焦点元素、再按树冒泡。用户「刚截完图、
 * 手还在键盘上」时焦点是 body，事件根本不经过 #composer —— 挂在 composer 上
 * 会漏掉最自然的那一次粘贴。
 */
function pasteAllowed(target) {
  const node = target && target.nodeType === 1 ? target : null;
  const tag = node ? String(node.tagName || "").toLowerCase() : "";
  const editing = Boolean(node) && (node.isContentEditable || tag === "input" || tag === "textarea");
  // 别的输入框（搜索、添加智能体、改名）优先：不抢它们的粘贴。
  if (editing && node.id !== "input") return false;
  // 弹窗开着时粘贴该落在弹窗自己的字段里；主输入框此刻多半也被盖住了。
  const root = $("#modal-root");
  return !root || !root.querySelector(".modal-backdrop");
}

/** 与 renderComposer 同一判据：卡片只收文本时，粘贴也不该进得去。 */
function takesImagesNow() {
  const agent = currentAgent();
  return !agent || agent.acceptsImages !== false;
}

/** 与 renderComposer 同一判据：忙碌/工作中，粘贴也不该进得去。 */
function blockedNow() {
  return Boolean(state.busy || (state.session && state.session.state === "working"));
}

async function addFiles(fileList) {
  const limits = state.limits;
  // 三扇门共用这一道闸门：选文件、Ctrl+V、ui_attach。判据原本散在调用方，
  // 而 ui_attach 正是绕过它的那一条 —— 在首页（没选智能体）它照样把图塞进
  // state.pending 并回报「已附加」，可附件条根本没渲染，下次 route() 就把
  // 那张图静默丢了。闸门放在这里，三扇门才真的只有一套判据。
  if (!state.agentId) {
    toast(t("empty.noAgent"), "error");
    return 0;
  }
  if (blockedNow()) {
    toast(t("composer.busy"), "error");
    return 0;
  }
  // 比数组身份，而不是 agentId：同一 agent 下换会话时 agentId 不变，
  // 但 route() 会整体替换 state.pending —— 那时读出来的图也不能落进去。
  const scope = state.pending;
  let added = 0;
  for (const original of Array.from(fileList || [])) {
    // 字节说了算 —— 三扇门（选文件 / Ctrl+V / ui_attach）在这里归一成同一条规则。
    // 只听声明会让「没有扩展名的截图」（type 为空或 octet-stream）被当成不支持的
    // 类型拒掉，也会放一个改了扩展名的 PDF 过去、直到服务端重新嗅一遍才 415。
    // 只有「字节读不了」才退回声明 —— 那时除了声明没有别的东西可依据。
    const sniffed = (await sniffImageType(original)) ?? String(original.type || "").toLowerCase();
    // 先分类型：图片往下走自己的名额检查；不是图片的先看体积与名额，再用字节
    // 判它是不是文本 —— 名额已满时先报「太多」，不再为它白读一遍字节。
    if (!IMAGE_TYPES.includes(sniffed)) {
      // 不是图片。文本是唯一另一种允许附上的东西，而且必须由字节证明：
      // 改名叫 notes.txt 的 PNG 进不来，叫 README 的纯文本进得来。
      if (original.size > limits.maxBytes) {
        toast(t("attach.tooBig", { name: original.name, max: sizeLabel(limits.maxBytes) }), "error");
        continue;
      }
      // 名额要在读文件之前查：已经满了还去读 5 MB、再扫一遍文本判据，是纯浪费
      // 的主线程工作（图片那一侧本来就是先查名额）。下面读完之后那次检查仍然
      // 留着 —— 它是「读文件期间名额被别处填满」的竞态守卫。
      if (state.pending.length >= limits.maxPerMessage) {
        toast(t("attach.tooMany", { n: limits.maxPerMessage }), "error");
        break;
      }
      let bytes;
      try {
        bytes = new Uint8Array(await original.arrayBuffer());
      } catch {
        toast(t("attach.failed", { name: original.name }), "error");
        continue;
      }
      // 读文件是异步的：等的这段时间里可能已经切了会话。
      if (state.pending !== scope) return 0;
      if (decodeText(bytes) === null) {
        toast(t("attach.type"), "error");
        continue;
      }
      if (state.pending.length >= limits.maxPerMessage) {
        toast(t("attach.tooMany", { n: limits.maxPerMessage }), "error");
        break;
      }
      // 存原始字节：预览读的是同一份内容，服务端也会再判一次是否真是文本。
      // preview 留空 —— 文本没有缩略图，附件条会画一枚文件卡。
      state.pending.push({
        name: uniqueName(original.name),
        mime: "text/plain",
        size: bytes.length,
        data: bytesToBase64(bytes),
        preview: "",
      });
      added += 1;
      continue;
    }
    // 图片这一侧仍然受卡片声明约束：只收文本的智能体不该收到图。
    if (!takesImagesNow()) {
      toast(t("attach.unsupported"), "error");
      continue;
    }
    if (state.pending.length >= limits.maxPerMessage) {
      toast(t("attach.tooMany", { n: limits.maxPerMessage }), "error");
      break;
    }
    // 超限的图先就地适配，适配不下来才报错。放在名额判断之后：名额已经满了，
    // 就不该白压一张图再把它丢掉。
    // 声明与字节不符时以字节为准：压缩要按真实格式重编码（PNG 免得把 alpha 压成
    // 黑底），base64 也要带上正确的 mime，否则服务端照样 415。
    let file = original.type === sniffed ? original : new File([original], original.name, { type: sniffed });
    try {
      const fitted = await fitToLimit(file, limits.maxBytes);
      // 作用域已经换了：前面攒下的都随旧数组一起丢了，不能再算作「加上了」，
      // 否则 ui_attach 会把一次没落地的附件报成成功。
      if (state.pending !== scope) return 0;
      file = fitted.file;
      if (fitted.shrunk) {
        toast(
          t("attach.shrunk", {
            name: original.name,
            max: sizeLabel(limits.maxBytes),
            size: t("attach.shrunkSize", {
              width: fitted.shrunk.width,
              height: fitted.shrunk.height,
              size: sizeLabel(fitted.shrunk.to),
            }),
          }),
          "warn",
        );
      }
    } catch (error) {
      toast(error.message, "error");
      continue;
    }
    // 适配过仍然超限（或者压不下来交回了原图）：如实拒收。
    if (file.size > limits.maxBytes) {
      toast(t("attach.tooBig", { name: file.name, max: sizeLabel(limits.maxBytes) }), "error");
      continue;
    }
    try {
      const { data, preview } = await readAsBase64(file);
      if (state.pending !== scope) return 0;
      // 读文件是异步的：等的这段时间里另一次 addFiles 可能把名额填满了，
      // 所以名额要在这之后再判一次，否则前端会发出服务端必然拒收的那种消息。
      if (state.pending.length >= limits.maxPerMessage) {
        toast(t("attach.tooMany", { n: limits.maxPerMessage }), "error");
        break;
      }
      const name = uniqueName(file.name);
      state.pending.push({ name, mime: file.type, size: file.size, data, preview });
      added += 1;
    } catch (error) {
      toast(error.message, "error");
    }
  }
  renderComposer();
  // 返回真实加进去的张数：助手层的 ui_attach 靠它区分「加上了」与「被拒了」，
  // 否则会把一次拒收谎报成成功。
  return added;
}

// 已取回的图按附件 id 缓存成 Promise<blob URL>：切会话再切回来不必重新下载，
// renderChat 在轮询期间反复重跑时，重叠的两次也不会对同一张图发两次请求。
// 缓存有上限、并且在换口令时整体作废 —— 长开的页面不该把看过的图全攒着，
// 旧口令取回的 blob 也不该在换了口令之后继续显示。
const ATTACHMENT_URLS = new Map(); // id -> { promise, url }
const ATTACHMENT_CACHE_MAX = 48;

function releaseAttachment(record) {
  // 读 record 上的字段，而不是 promise 的结果：promise 现在 resolve 成整个
  // 记录（灯箱要 blob），拿着它去 revokeObjectURL 只会静默失败，于是每一次
  // 驱逐、每一次换口令都漏掉一个永不回收的 blob URL。
  if (record.url) URL.revokeObjectURL(record.url);
  if (record.textUrl) URL.revokeObjectURL(record.textUrl);
}

function dropAttachmentCache() {
  for (const record of ATTACHMENT_URLS.values()) {
    record.promise.then(() => releaseAttachment(record)).catch(() => {});
  }
  ATTACHMENT_URLS.clear();
}

// 图上还引用着这个 URL 时不能吊销：驱逐是为了省内存，不是为了让正在看的图
// 变成「已消失」。全都在用时这一轮就不驱逐。
function attachmentInUse(url) {
  return Array.from(document.querySelectorAll("img[src]")).some((node) => node.src === url);
}

function evictOldestAttachment(skipId) {
  const skip = String(skipId);
  for (const [id, record] of ATTACHMENT_URLS) {
    if (id === skip) continue;
    // 打开的灯箱也是「正在用」。文本与 PDF 的预览里没有 <img>，`attachmentInUse`
    // 看不见它 —— 于是这条记录会被驱逐、URL 被吊销，「新标签打开」就打开一个
    // 死链接，而层还开在屏幕上。
    if (record === LIGHTBOX.record) continue;
    // 还没取回来：URL 还不存在，等它 resolve 再吊销的话，正 await 的 <img>
    // 刚拿到就被撤掉，图就碎了。在飞的记录一律不动。
    if (!record.url || attachmentInUse(record.url)) continue;
    ATTACHMENT_URLS.delete(id);
    record.promise.then(() => releaseAttachment(record)).catch(() => {});
    return;
  }
}

// 记录里同时留 blob 与 URL：灯箱要把文本读成字符串，而对象 URL 本身不给出
// 字节；两者共用一次请求，也共用同一套 401 与「没有字节」的处理。
function attachmentRecord(id) {
  // key 一律是字符串：`hydrateAttachments` 从 dataset 拿到的是 "5"，而
  // `openPreview` 拿到的是数字 5。Map 把两者当两个键，于是同一张图被下载两次
  // （灯箱一开就重下一份），驱逐时的 id 比对也会失配。
  const key = String(id);
  const cached = ATTACHMENT_URLS.get(key);
  if (cached) return cached.promise;
  const record = { promise: null, url: null, blob: null };
  record.promise = (async () => {
    const token = localStorage.getItem(TOKEN_KEY) || "";
    const headers = token ? { "x-panel-token": token } : {};
    const response = await fetch(`${API}/attachments/${encodeURIComponent(id)}`, { headers });
    if (response.status === 401) {
      // 和 api() 一样：口令缺失/过期要弹出输口令的窗口。否则整屏图会静默
      // 变成「已消失」，而人既看不出是口令问题，也没有入口去修。
      openTokenDialog();
      // 带 code 的错：灯箱要能区分「口令问题」与「这个附件没有字节」。
      // 混成一句就会让人去改口令，去修一个其实是 404 的问题。
      throw Object.assign(new Error(t("preview.unauthorized")), { code: "unauthorized" });
    }
    // 只有 404 才是「这个附件没有字节」。把 5xx / 403 也标成 gone，会让一次
    // 临时故障读作「文件已被删除」，于是没人会去重试。
    if (response.status === 404) throw Object.assign(new Error("gone"), { code: "gone" });
    if (!response.ok) throw new Error(`attachment fetch failed: HTTP ${response.status}`);
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    record.blob = blob;
    record.url = url;
    // 一次只试一个：没有可删的（图都还在屏上）就让缓存暂时超一点上限，
    // 不能在这里 while —— evictOldestAttachment 什么都不删时 size 永远不变。
    if (ATTACHMENT_URLS.size >= ATTACHMENT_CACHE_MAX) evictOldestAttachment(id);
    return record;
  })();
  // 失败不留缓存，下一帧还能重试（比如口令刚填完、网络刚恢复）。
  record.promise.catch(() => {
    // 只删「还是这一条」的记录：同一个 id 可能已经被驱逐、又被重新取过一次，
    // 按 key 直接删会把那条新记录的 blob URL 漏成永久泄漏。
    if (ATTACHMENT_URLS.get(key) === record) ATTACHMENT_URLS.delete(key);
  });
  ATTACHMENT_URLS.set(key, record);
  return record.promise;
}

function attachmentUrl(id) {
  return attachmentRecord(id).then((record) => record.url);
}

async function hydrateAttachments(root, done) {
  const nodes = Array.from(root.querySelectorAll("img[data-attach]"));
  if (!nodes.length) {
    if (done) done();
    return;
  }
  await Promise.all(
    nodes.map(async (node) => {
      try {
        node.src = await attachmentUrl(node.dataset.attach);
        // 等解码完再算「是否贴底」：此刻图才有尺寸，早一步读 scrollHeight
        // 读到的还是零高度，图一显示就把视口顶走了。
        await node.decode?.().catch(() => {});
      } catch {
        node.replaceWith(attachmentPlaceholder(node.alt));
      }
    }),
  );
  if (done) done();
}

function attachmentPlaceholder(name) {
  const node = document.createElement("span");
  node.className = "attachment-gone";
  node.textContent = name || "image";
  return node;
}

/* ------------------------------------------------------------ 附件预览 */

// 灯箱有自己的根节点，刻意不复用 #modal-root：`openModal` 会把挂起的确认
// 当成「已取消」结算，而看一张图不该替用户取消一个待确认的删除。
const LIGHTBOX = {
  items: [],
  opener: null,
  token: 0,
  record: null,
  file: null,
  // 文本附件的两种视图。`part` 是 truncateText() 的结果（原文 + 截断信息），
  // `html` 是渲染结果（非 md 为空串）。存下来是为了切视图时不重解码、不把
  // 20 万字符再过一遍正则。
  part: null,
  html: "",
  view: "source",
  // 加载失败与还在加载是两种状态：都显示「正在读取」会让人一直等一个不会来的图。
  failed: false,
};

function isPreviewOpen() {
  const root = $("#lightbox-root");
  return Boolean(root && root.firstElementChild);
}

/** 当前会话里的全部附件，按出现顺序 —— 灯箱签名的第一半。 */
function previewItems() {
  const session = state.session;
  if (!session || !Array.isArray(session.messages)) return [];
  const out = [];
  for (const message of session.messages) {
    for (const file of message.attachments || []) out.push(file);
  }
  return out;
}

function lightboxShell(file) {
  const meta = fileMeta(file);
  // Markdown 给一个「源码 / 渲染」切换：默认按渲染打开（人要读的是文档，不是
  // 它的标记），但原文必须够得着 —— 预览里最要紧的一条权限是「能核对」。
  // 文案说的是「切过去会看到什么」，由 syncViewButton 维护。
  const toggle =
    previewView(file) === "rendered"
      ? `<button class="btn ghost" type="button" data-lightbox-view="1" disabled>${esc(t("preview.source"))}</button>`
      : "";
  return `<div class="lightbox-backdrop">
    <figure class="lightbox" role="dialog" aria-modal="true" aria-label="${esc(t("preview.title"))}">
      <header class="lightbox-head">
        <span class="lightbox-name" title="${esc(file.name)}">${esc(file.name)}</span>
        <span class="lightbox-meta">${esc(meta)}</span>
        <span class="lightbox-actions">${toggle}
          <button class="btn ghost" type="button" data-lightbox-download="${esc(file.id)}">${esc(t("preview.download"))}</button>
          <button class="btn ghost" type="button" data-lightbox-open="${esc(file.id)}">${esc(t("preview.openTab"))}</button>
          <button class="link lightbox-close" type="button" data-lightbox-close="1" aria-label="${esc(t("preview.close"))}">✕</button>
        </span>
      </header>
      <div class="lightbox-body"><p class="lightbox-note">${esc(t("preview.loading"))}</p></div>
    </figure>
  </div>`;
}

function lightboxNote(body, text) {
  const note = document.createElement("p");
  note.className = "lightbox-note";
  note.textContent = text;
  body.replaceChildren(note);
  // 所有「没有内容」的路径都从这里出去（取字节失败、解码失败、没有字节）。
  // 头部那颗切换按钮是按文件名造的，这时它后面没有任何视图 —— 不摘掉就是一颗
  // 点了没反应的按钮。
  syncViewButton();
}

/**
 * 打开一张附件。
 *
 * `items` 是这个会话里可预览的附件序列，`index` 是起点（翻页的签名先留好，
 * 加的时候是局部改动）。**不是附件 id** —— 传 id 会落到 `previewItems()` 那条
 * 回退上，层里显示的是会话的第一张附件，而不是你要的那一张。把 id 解析成
 * `(items, index)` 是 `panel.js` 的 `preview(attachmentId)` 的责任。
 */
async function openPreview(items, index) {
  const root = $("#lightbox-root");
  if (!root) return;
  // 传错形态时不要静默回退：一句 warn 比「打开了一张毫不相干的图」好查得多。
  if (!Array.isArray(items)) console.warn("openPreview expects (items, index), not an id:", items);
  const list = (Array.isArray(items) && items.length ? items : previewItems()).filter(Boolean);
  if (!list.length) return;
  const at = Math.min(Math.max(Number(index) || 0, 0), list.length - 1);
  const file = list[at];
  // token 让在飞的加载作废：关掉或换了附件之后回来的响应不该往新视图里塞。
  const token = (LIGHTBOX.token += 1);
  LIGHTBOX.items = list;
  LIGHTBOX.record = null;
  LIGHTBOX.file = file;
  LIGHTBOX.failed = false;
  LIGHTBOX.part = null;
  LIGHTBOX.html = "";
  LIGHTBOX.view = "source";
  // 打开前记住焦点，关闭时还回去：键盘用户不该被扔回页面顶部。
  if (!LIGHTBOX.opener) LIGHTBOX.opener = document.activeElement;
  document.body.classList.add("lightbox-open");
  // 灯箱也是弹层：换掉 shell 之前先把按下点收掉，否则它活到下一个弹层里。
  resetPress();
  root.innerHTML = lightboxShell(file);
  const body = root.querySelector(".lightbox-body");
  const close = root.querySelector(".lightbox-close");
  if (close) close.focus();
  if (classify(file) === "missing") {
    // record 永远是 null：不标 failed 的话，「新标签打开」会一直说「正在加载」。
    // 一个已知没有内容的文件不该看起来还在路上。
    LIGHTBOX.failed = true;
    lightboxNote(body, t("preview.missing"));
    return;
  }
  try {
    const record = await attachmentRecord(file.id);
    if (token !== LIGHTBOX.token) return;
    LIGHTBOX.record = record;
    const kind = classify(file);
    if (kind === "text") {
      // 走 `decodeText`，而不是 `blob.text()`：后者对非 UTF-8 字节会塞 U+FFFD，
      // 于是「这份字节其实不是文本」在渲染路径上永远不成立。收侧的判据和渲染
      // 侧的判据必须是同一套 —— 否则一边是标准，一边是感觉。
      const decoded = decodeText(new Uint8Array(await record.blob.arrayBuffer()));
      if (token !== LIGHTBOX.token) return;
      if (decoded === null) {
        LIGHTBOX.failed = true;
        lightboxNote(body, t("preview.broken"));
        return;
      }
      const part = truncateText(decoded);
      // 渲染一次、存起来：切视图不该让同一份文本再过一遍正则。渲染与否是
      // preview.js 的判据（可单测），这里只管画。
      // 判据算一次：`html` 非空与「视图是 rendered」是同一条规则的两种说法，
      // 各自再调用一次 previewView 只会让它们有机会漂开。
      const view = previewView(file);
      LIGHTBOX.part = part;
      LIGHTBOX.html = view === "rendered" ? renderMarkdown(part.text) : "";
      showTextPreview(body, part, view);
      return;
    }
    if (kind === "image") {
      renderImagePreview(body, file, record.url, token);
      return;
    }
    renderFileCard(body, file, kind);
  } catch (error) {
    if (token !== LIGHTBOX.token) return;
    if (error && error.code === "unauthorized") {
      // 口令框挂在 #modal-root（z-index 20），灯箱在 22 之上：不先关灯箱，
      // 用户看到的是「需要口令」加一张盖住输入框的图，还得自己先关掉才能填。
      // `openTokenDialog` 已经在 attachmentRecord 里弹过了。
      closePreview();
      return;
    }
    LIGHTBOX.failed = true;
    // 只有 404 才是「这个附件没有字节」。网络断了、5xx、blob 解不出来都不等于
    // 文件没了 —— 说成「可能已被清理」会让人放弃重试，还藏起真正的原因。
    lightboxNote(
      body,
      error && error.code === "gone" ? t("preview.missing") : t("preview.failed", { name: file.name }),
    );
  }
}

/**
 * 文本附件的两种读法：源码（字节原样）与渲染（Markdown）。
 *
 * 渲染是**视图**，不是转换：`part.text` 一个字都没变，切回去仍然是同一份字节。
 * 两种视图共用同一条截断说明 —— 截断是字节层面的事实，跟怎么读无关。
 */
function showTextPreview(body, part, view) {
  const html = view === "rendered" ? LIGHTBOX.html : "";
  // 空文档（只有空白的 .md）渲染出来是一块空白：与其让人以为加载失败，不如
  // 退回源码 —— 它至少还说明「这个文件里只有空白」。
  LIGHTBOX.view = html ? "rendered" : "source";
  const note = part.truncated ? truncatedNote(part) : null;
  if (html) {
    const doc = document.createElement("div");
    // `.md` 复用气泡那套排版（仓库里唯一的 Markdown 容器类），`.lightbox-md`
    // 只管灯箱自己的留白与行宽。
    doc.className = "lightbox-md md";
    // 全项目只有 md.js 拼 HTML，它先整体转义、再匹配语法、地址走白名单。
    // 附件内容一律按不可信输入处理 —— 这一行与消息气泡那一行是同一个信任级别。
    doc.innerHTML = html;
    // 说明放进**同一个**容器：渲染视图的正文限宽 76ch 居中，说明若留在外面就
    // 会横跨整个灯箱，于是「读之前先看这一行」和它描述的那份文档分处两个栏宽。
    // 用 :has() 也能只对齐这一种情况，但那是较新的选择器，这个包没有转译步骤。
    if (note) doc.prepend(note);
    body.replaceChildren(doc);
  } else {
    const pre = document.createElement("pre");
    pre.className = "lightbox-text";
    // 只经 textContent：附件内容永远不是 HTML。用 innerHTML 就等于让 agent 的
    // 回复在这个 origin 里执行（而且它手里还有面板口令）。
    pre.textContent = part.text;
    body.replaceChildren(...(note ? [note, pre] : [pre]));
  }
  syncViewButton();
}

/**
 * 「已截断」那一行。它永远排在内容**之上**：一份 20 万字符的文档，把说明挂在
 * 末尾等于没有说明 —— 读者从顶上看下去，那份文档「看起来是完整的」，而唯一说
 * 实话的那行字在第 5000 行之后。截断这件事必须在读之前就知道。
 */
function truncatedNote(part) {
  const note = document.createElement("p");
  note.className = "lightbox-note preview-truncated";
  note.textContent = t("preview.textTruncated", {
    shown: part.shownLines,
    lines: part.lines,
    total: part.total,
  });
  return note;
}

/** 切换按钮上的字是「切过去会看到什么」，不是「现在是什么」。 */
function syncViewButton() {
  const button = $("#lightbox-root")?.querySelector("[data-lightbox-view]");
  if (!button) return;
  // 没有第二种视图（纯空白 / 非 Markdown）就把它摘掉：留一颗点了没反应的
  // 按钮，比没有按钮更让人怀疑页面坏了。用 remove 而不是 hidden —— `.btn`
  // 有自己的 display，`[hidden]` 未必压得住。
  if (!LIGHTBOX.html) {
    button.remove();
    return;
  }
  // 内容到位之前它是 disabled 的（`lightboxShell` 里就带着这个属性）：一份大
  // 文本要 fetch + arrayBuffer + 解码，那几秒里点一颗「看起来能用」的按钮、
  // 却什么都不发生，比灰着更让人怀疑页面坏了。
  button.disabled = false;
  button.textContent = t(LIGHTBOX.view === "rendered" ? "preview.source" : "preview.rendered");
}

function togglePreviewView() {
  const body = $("#lightbox-root")?.querySelector(".lightbox-body");
  if (!body || !LIGHTBOX.part || !LIGHTBOX.html) return;
  // `.lightbox-body` 是滚动容器，而 `replaceChildren` 会把 scrollTop 夹回 0。
  // 切视图的用途就是「同一处原文/渲染对照」—— 每次都被扔回顶部，等于每切一次
  // 都要重新滚一遍长文档。两种视图行高不同，位置只是近似，但比回到顶部有用得多。
  const top = body.scrollTop;
  showTextPreview(body, LIGHTBOX.part, LIGHTBOX.view === "rendered" ? "source" : "rendered");
  body.scrollTop = top;
}

function renderImagePreview(body, file, url, token) {
  const img = document.createElement("img");
  img.className = "lightbox-image";
  img.alt = file.name;
  img.onload = () => {
    // 与 openPreview 其余异步续体同一条守卫：助手抽屉可以再调一次 ui_preview，
    // 迟到的 onload 不该往新视图里写旧文件的宽高。
    if (token !== LIGHTBOX.token) return;
    const meta = body.closest(".lightbox")?.querySelector(".lightbox-meta");
    // 尺寸只有解码后才知道：先写类型与体积，拿到宽高再补上。
    if (meta) {
      meta.textContent = t("preview.imageMeta", {
        width: img.naturalWidth,
        height: img.naturalHeight,
        size: formatBytes(file.size),
      });
    }
  };
  // 解码失败与「没有字节」是两件事：前者说明存下来的字节打不开（被截断、
  // 被中间层改过），后者说明这行本来就没有字节。混成一句会让人查错方向。
  img.onerror = () => {
    if (token !== LIGHTBOX.token) return;
    // 层里已经说了「显示不出来」，但「新标签打开」读的是 LIGHTBOX.failed：
    // 不标它，那颗按钮会打开同一个解不出来的 blob，一句提示都没有。
    LIGHTBOX.failed = true;
    lightboxNote(body, t("preview.broken"));
  };
  body.replaceChildren(img);
  img.src = url;
}

function renderFileCard(body, file, kind) {
  const card = document.createElement("div");
  card.className = "lightbox-card";
  const name = document.createElement("strong");
  name.textContent = file.name;
  const meta = document.createElement("span");
  // 与附件条、灯箱头共用同一份格式化：同一个类型/体积对不该在两处用两种
  // 标点（`·` 与「，」）。`·` 是分隔符而不是语法标点，两种语言都成立。
  meta.textContent = fileMeta(file);
  const hint = document.createElement("p");
  hint.className = "lightbox-note";
  hint.textContent = kind === "pdf" ? t("preview.pdfHint") : t("preview.otherHint");
  card.append(name, meta, hint);
  body.replaceChildren(card);
}

function closePreview() {
  const root = $("#lightbox-root");
  if (!root || !root.firstElementChild) return;
  // token 递增让在飞的加载作废：否则关掉后回来的响应会往空节点里塞内容。
  LIGHTBOX.token += 1;
  LIGHTBOX.items = [];
  LIGHTBOX.record = null;
  LIGHTBOX.file = null;
  LIGHTBOX.failed = false;
  LIGHTBOX.part = null;
  LIGHTBOX.html = "";
  LIGHTBOX.view = "source";
  resetPress();
  root.innerHTML = "";
  document.body.classList.remove("lightbox-open");
  const opener = LIGHTBOX.opener;
  LIGHTBOX.opener = null;
  // 触发它的那个按钮可能已经被重渲染换掉了：只在还挂在文档上时还焦点。
  if (opener && document.contains(opener) && typeof opener.focus === "function") opener.focus();
}

async function downloadAttachment(id) {
  const file = LIGHTBOX.items.find((item) => String(item.id) === String(id));
  try {
    const record = await attachmentRecord(id);
    const anchor = document.createElement("a");
    anchor.href = record.url;
    anchor.download = (file && file.name) || "file";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    // URL 由缓存持有，这里不 revoke：缓存逐出时会统一吊销。
  } catch (error) {
    // 404 的 message 是内部字面量 "gone"：把它直接 toast 出来，用户看到的是
    // 一个英文单词，而不是「这个附件没有字节」。
    let why = t("preview.failed", { name: (file && file.name) || id });
    if (error && error.code === "unauthorized") {
      // `openTokenDialog` 已在 attachmentRecord 里弹过，而口令框在 #modal-root
      // （z 20）之下、灯箱（22）之上：不先关灯箱，输入框既看不见也点不到，
      // 焦点还会被 openModal 的 setTimeout 移进那个看不见的 input。
      closePreview();
      why = t("preview.unauthorized");
    } else if (error && error.code === "gone") {
      why = t("preview.missing");
    }
    toast(why, "error");
  }
}

function openAttachmentTab(id) {
  const record = LIGHTBOX.record;
  // 失败与正在加载是两件事，而且 `failed` 必须单独成一条：图片解码失败时
  // record 与 record.url 都在，只有这个标志知道「刚打开的那个 blob 是坏的」。
  // 不查它，就会把同一个坏 blob 再开一次 —— 正是 `img.onerror` 那句注释
  // 承诺要拦住的事。
  if (LIGHTBOX.failed) {
    toast(t("preview.failed", { name: (LIGHTBOX.file && LIGHTBOX.file.name) || id }), "warn");
    return;
  }
  if (!record || !record.url) {
    toast(t("preview.loading"), "warn");
    return;
  }
  const type = String((record.blob && record.blob.type) || "");
  let url = record.url;
  // 与服务端 `api.py` 同一张白名单：`image/` 前缀连 `image/svg+xml` 也放行，
  // 而 SVG 是脚本容器 —— 作为同源 blob 打开就能读到 localStorage 里的口令。
  if (!IMAGE_TYPES.includes(type) && type !== "application/pdf") {
    // 同源 blob URL 会按它自己的类型渲染：一个 type=text/html 的 blob 打开就是
    // 一个能跑脚本、且带着面板口令的同源文档。服务端只发 text/plain，这里再
    // 兜一层：既不是图片也不是 PDF 的，一律以 text/plain 打开。
    //
    // 每个记录只建一次：每次点击都新建一个的话，点几次就漏几个永不回收的
    // blob URL。它随缓存驱逐一起吊销（releaseAttachment）。
    if (type === "text/plain") {
      // 服务端回吐文本附件时给的已经是 text/plain：同一份字节再包一个 Blob、
      // 再建一个 URL，只是多一份永不回收的对象。
      url = record.url;
    } else {
      if (!record.textUrl) {
        record.textUrl = URL.createObjectURL(new Blob([record.blob], { type: "text/plain" }));
      }
      url = record.textUrl;
    }
  }
  // 带 `noopener` 特性时，规范要求 window.open **一律返回 null** —— 那个返回值
  // 就不能用来判断拦截（每次成功都会报一次「被拦」）。先正常打开，再自己切断
  // opener；只有真被拦下时返回值才是 null。
  const win = window.open(url, "_blank");
  if (win) win.opener = null;
  else toast(t("preview.popupBlocked"), "warn");
}

/* ------------------------------------------------------------------ 路由 */

function parseRoute() {
  const raw = location.hash.replace(/^#\/?/, "");
  const parts = raw.split("/").filter(Boolean);
  if (parts[0] === "a" && parts[1]) {
    return {
      agentId: decodeURIComponent(parts[1]),
      sessionId: parts[2] ? decodeURIComponent(parts[2]) : null,
    };
  }
  return { agentId: null, sessionId: null };
}

function go(hash) {
  if (location.hash === hash) route();
  else location.hash = hash;
}

async function route() {
  stopPolling();
  const { agentId, sessionId } = parseRoute();
  // 只有真的换了会话才清空待发图片。go() 对同一段路由也会调用 route()，
  // 点一下「我本来就在的这段会话」不该把选好的图弄丢。
  const target = sessionId && sessionId !== "new" ? sessionId : null;
  const current = state.session ? state.session.id : null;
  if (agentId !== state.agentId || target !== current) state.pending = [];

  if (!agentId) {
    state.agentId = null;
    state.sessions = [];
    state.session = null;
    state.draft = false;
    renderAll();
    return;
  }

  if (agentId !== state.agentId) {
    state.agentId = agentId;
    state.sessions = [];
    state.session = null;
    state.draft = false;
  }
  if (!currentAgent()) await loadAgents().catch(() => {});
  if (!currentAgent()) {
    // The agent left the registry while this URL was in the address bar.
    location.replace("#/");
    return;
  }
  await loadSessions().catch(() => {});

  if (sessionId === "new") {
    state.session = null;
    state.draft = true;
    renderAll();
    return;
  }
  if (!sessionId) {
    const first = state.sessions[0];
    location.replace(`#/a/${encodeURIComponent(agentId)}/${first ? first.id : "new"}`);
    return;
  }
  await openSession(sessionId);
}

/* ------------------------------------------------------------------ 数据 */

async function loadSummary() {
  try {
    const summary = await api(`${API}/summary`);
    $("#version").textContent = summary.version || "";
    if (summary.images) state.limits = { ...IMAGE_LIMITS, ...summary.images };
  } catch (error) {
    if (error.message !== t("token.required")) toast(error.message, "error");
  }
}

async function loadAgents() {
  const data = await api(`${API}/agents?limit=100`);
  state.agents = data.items || [];
  renderAgents();
}

async function loadSessions() {
  if (!state.agentId) {
    state.sessions = [];
    return;
  }
  const data = await api(`${API}/sessions?agentId=${encodeURIComponent(state.agentId)}`);
  state.sessions = data.items || [];
  renderSessions();
}

async function refreshSessions() {
  await loadSessions().catch(() => {});
  renderSessions();
}

async function openSession(id) {
  try {
    const data = await api(`${API}/sessions/${encodeURIComponent(id)}`);
    state.session = data.session;
    state.draft = false;
  } catch (error) {
    state.session = null;
    state.draft = true;
    toast(error.message, "error");
    return renderAll();
  }
  renderAll();
  if (state.session.state === "working") startPolling();
  else stopPolling();
}

/* ------------------------------------------------------------------ 发送 */

async function send() {
  const input = $("#input");
  const text = input.value.trim();
  const files = state.pending.map((item) => ({ mime: item.mime, name: item.name, data: item.data }));
  if ((!text && !files.length) || state.busy || !state.agentId) return;
  if (state.session && state.session.state === "working") return;

  state.busy = true;
  renderComposer();
  try {
    const creating = !state.session || state.draft;
    const body = files.length ? { text, attachments: files } : { text };
    const data = creating
      ? await api(`${API}/agents/${encodeURIComponent(state.agentId)}/sessions`, {
          method: "POST",
          body,
        })
      : await api(`${API}/sessions/${encodeURIComponent(state.session.id)}/messages`, {
          method: "POST",
          body,
        });

    input.value = "";
    autosize(input);
    state.pending = [];
    state.busy = false;

    if (creating) {
      // 交给路由重新打开：会话列表、地址栏、当前会话一次对齐。
      state.session = data.session;
      state.draft = false;
      location.replace(
        `#/a/${encodeURIComponent(state.agentId)}/${encodeURIComponent(data.session.id)}`,
      );
      return;
    }

    state.session = data.session;
    renderAll();
    await refreshSessions();
    renderChat();
    if (state.session.state === "working") startPolling();
  } catch (error) {
    state.busy = false;
    renderComposer();
    toast(error.message, "error");
  }
}

async function stopTurn() {
  if (!state.session) return;
  try {
    const data = await api(`${API}/sessions/${encodeURIComponent(state.session.id)}/cancel`, {
      method: "POST",
    });
    state.session = data.session;
    renderAll();
    await refreshSessions();
    renderChat();
  } catch (error) {
    toast(error.message, "error");
  }
}

/* ------------------------------------------------------------------ 轮询 */

function stopPolling() {
  // 换代：所有还在飞的 tick 下一句就会认出自己已经过期。
  pollGen += 1;
  // 停下来就不再说「拿不到进度」：那是轮询状态，不是会话状态。改了就重画一次 ——
  // 有的调用方（口令失配那一支）停下来之后不会再有别的渲染，气泡里那句
  // 「正在 15 秒重试」就会留在屏幕上，替一件已经不做的事继续撒谎。
  if (state.syncStalled) {
    state.syncStalled = null;
    renderPending();
  }
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
}

function startPolling() {
  stopPolling();
  const id = state.session && state.session.id;
  if (!id) return;
  const gen = pollGen;
  // 「这一拍已经过期」只有一处判据：换代了，或者人已经离开这个会话。
  const stale = () => gen !== pollGen || !state.session || state.session.id !== id;
  let misses = 0;
  let warned = false;

  const tick = async () => {
    pollTimer = null;
    if (stale()) return;
    if (state.session.state !== "working") return;

    try {
      const data = await api(`${API}/sessions/${encodeURIComponent(id)}/sync`, {
        method: "POST",
      });
      // 判据放在改状态**之前**：这一拍可能属于上一代轮询，它没有资格清掉
      // 新那一代的「取不到进度」（新那一代的 warned 已经是 true，不会再播报）。
      if (stale()) return;
      misses = 0;
      if (warned) {
        warned = false;
        state.syncStalled = null;
        // 缓过来了就把气泡换回真正的进度：进度没变时下面的分支不会重画。
        renderPending();
      }
      const previous = state.session;
      // 只在这一拍判一次：`working → done` 的那次跃迁。必须在换掉 state.session
      // 之前算，之后 `previous` 就只剩一个被替换的对象。
      const finished = finishedTurn(previous, data.session);
      const advanced =
        data.session.messages.length !== previous.messages.length ||
        data.session.state !== previous.state;
      // 进度不是消息 —— 它变化的时候消息条数与状态都没动，所以必须单独比一次，
      // 否则气泡会一直停在这一轮的第一句进度上，直到任务结束。
      const moved = progressKey(data.session) !== progressKey(previous);
      state.session = data.session;
      if (advanced) {
        renderTop();
        renderChat();
        renderComposer();
        await refreshSessions();
      } else if (moved) {
        renderPending();
      }
      // 画完再提醒：提示音与通知不该跑在「屏幕上还是旧样子」前面。
      // `refreshSessions()` 用掉了一个 await：这一拍可能已经过期（用户换了会话，
      // 或又发了一条消息）。过期的 tick 没有资格报「完成」。
      if (finished && !stale()) notifyDone({ source: "session", session: data.session });
    } catch (error) {
      // 这一拍可能属于一个**已经离开**（或已经重开）的会话：它的失败不该记到新
      // 一轮头上，更不能用 stopPolling() 清掉新一轮刚排上的定时器 —— 那会静默
      // 掐掉新会话的自动刷新，正是这一处要消灭的那种「悄悄停住」。
      if (stale()) return;
      // 口令不对重试一万次也不会对，而且每次重试都会把「要口令」那个框重新弹一遍
      // （关掉之后 15 秒又弹）。这一代轮询就到这里，改口令是人的事。
      //
      // 不走 stopPolling()：它会把「取不到进度」擦掉，好让人以为这一轮还在被
      // 观察着 —— 而此刻恰恰没有人在观察。换代停住，原因留在气泡上。
      if (error.code === "panel_token_required") {
        // 这一支**不会**重试，所以句子也必须换一句：说「15 秒重试一次」是撒谎。
        pollGen += 1;
        state.syncStalled = "auth";
        renderPending();
        return;
      }
      // 连不上就慢下来，并且**说一声**。静默返回会让输入框永远灰着、提示语一直
      // 是「对方正在处理，请稍候…」，而此刻根本没有人在处理。
      //
      // 但不解锁：这一轮是死是活此刻**不知道**，贸然放开输入框会把新消息打进一个
      // 可能还在跑的回合里（一个问题两个答案）。能做的是不再假装一切正常 ——
      // 退到 15 秒一次的慢速重试，让面板自己缓过来；「停止」也一直可点，而它在
      // 服务端有本地降级（远端不认这个任务时本地也能收尾），所以出路一直在。
      if (++misses >= 3) {
        if (!warned) {
          warned = true;
          // 一次 toast 只是一闪；待定气泡改成这句话才是让人**看得见**的降级。
          state.syncStalled = "stalled";
          toast(stalledText(), "warn");
          renderPending();
        }
        pollTimer = setTimeout(tick, POLL_STALLED_MS);
        return;
      }
    }

    if (stale()) return;
    if (state.session && state.session.state === "working") {
      pollTimer = setTimeout(tick, POLL_MS);
    } else {
      renderAll();
      await refreshSessions();
    }
  };

  pollTimer = setTimeout(tick, POLL_FIRST_MS);
}

/* ------------------------------------------------------------------ 动作 */

async function handleAction(action, element) {
  switch (action) {
    case "reading": {
      // 被人手改过的 DOM 不该把异常抛到控制台：先挡掉明显的非档位值。
      const name = element && element.dataset ? element.dataset.value : "";
      if (!layout || !READING_NAMES.includes(name)) return undefined;
      layout.apply({ reading: name });
      return undefined;
    }
    case "dock": {
      // 按**看得见的**状态翻转，不是按 wanted。窗口太窄时装不下，applied 一直
      // 是「浮层」而 wanted 还是「要停靠」—— 那时按 wanted 翻会干出这种事：
      // 点一下把偏好改成「不要停靠」，屏幕上一点变化都没有，再点一下还是没有。
      // 装不下的情况已经 aria-disabled，这里再挡一次。
      if (!layout) return undefined;
      const now = layout.state;
      if (!now.dockable) return undefined;
      layout.apply({ docked: !now.docked });
      return undefined;
    }
    case "rename":
      return openRenameDialog();
    case "delete-session":
      return openDeleteSessionDialog();
    case "stop":
      return stopTurn();
    case "info":
      return openInfoDialog();
    case "ontology":
      return openOntologyDialog();
    case "ontology-refresh":
      if (!ontologyView) return undefined;
      return loadOntology(ontologyView.id, true);
    case "ontology-reason": {
      // 页面上的推理按钮：与助手的 panel_ontology_reason 打同一个端点、同一份缓存。
      if (!ontologyView || !ontologyView.data || !ontologyView.data.model) return undefined;
      if (ontologyView.reasoning) return undefined;
      const id = ontologyView.id;
      const view = ontologyView;
      const select = $("#ontology-reason-engine");
      const engine = select && select.value ? select.value : ontologyView.reasonEngine || "auto";
      // 记下这次选的引擎：横幅重画之后下拉仍停在它上面（DL 503 后「改用 RL」才点得到 RL）。
      ontologyView.reasonEngine = engine;
      // 新一次运行开始就清掉上一轮的失败：否则「推理中…」旁边还挂着上一次的错误。
      ontologyView.reasonError = "";
      ontologyView.reasoning = true;
      // 重画横幅：清掉上一轮留在 DOM 里的失败行（只改 state 不重画，「推理中…」旁边还挂着
      // 上一次的错误），并让下拉与按钮按 running 状态一起禁用。
      paintOntologyReasoning();
      const seq = ++ontologyReasonSeq;
      // 这一次运行对着的是哪一份数据：刷新（ontology-refresh）会把 data 换掉，
      // 而 view 还是同一个对象、seq 也没变 —— 不认住它，旧图上的推理会被写进新模型。
      const data = ontologyView.data;
      try {
        const block = await api(
          `${API}/agents/${encodeURIComponent(id)}/ontology/reason?engine=${encodeURIComponent(engine)}`,
        );
        // 认的是「这一次弹窗」那一份 view：关掉再开同一个智能体会建新对象，
        // 在途的响应不该写进新弹窗（id 相同、seq 没变，光看 id 挡不住）。
        if (ontologyView !== view || seq !== ontologyReasonSeq) return undefined;
        if (ontologyView.data !== data) {
          // 数据已经刷新成另一份：这份结果是旧图上的，不写进新模型（只把按钮放回可用）。
          ontologyView.reasoning = false;
          paintOntologyReasoning();
          return undefined;
        }
        ontologyView.reasonError = "";
        if (ontologyView.data && ontologyView.data.model) ontologyView.data.model.reasoning = block;
        ontologyView.reasoning = false;
        paintOntologyReasoning();
      } catch (error) {
        // 认的是「这一次弹窗」那一份 view：关掉再开同一个智能体会建新对象，
        // 在途的响应不该写进新弹窗（id 相同、seq 没变，光看 id 挡不住）。
        if (ontologyView !== view || seq !== ontologyReasonSeq) return undefined;
        ontologyView.reasoning = false;
        if (ontologyView.data !== data) {
          // 数据已刷新成另一份：旧请求的失败不属于新模型（与成功路径同一条判据）。
          paintOntologyReasoning();
          return undefined;
        }
        // 引擎跑不了（503）与别的失败不是一句话：前者有出路（换 RL），后者没有。
        // 与助手工具（catalog.js 的 panel_ontology_reason）同一条判据：「换 RL」只对 dl 说 ——
        // rl 自己不可用时（resolve_engine 同样抛 ontology_reasoner_unavailable）再说这句就自相矛盾了。
        const dlDown =
          error.code === "ontology_reasoner_unavailable" && engine === "dl";
        ontologyView.reasonError = dlDown
          ? t("ontology.reasoning.dlUnavailable", { detail: error.message })
          : t("ontology.reasoning.failed", { detail: error.message });
        paintOntologyReasoning();
      }
      return undefined;
    }
    case "ontology-raw": {
      if (!ontologyView) return undefined;
      const format = element && element.dataset ? element.dataset.format : "";
      const box = $("#ontology-raw-box");
      if (!format || !box) return undefined;
      const seq = ++ontologyRawSeq;
      box.innerHTML = `<p class="small muted">${esc(t("ontology.rawLoading"))}</p>`;
      try {
        const text = await apiText(
          `${API}/agents/${encodeURIComponent(ontologyView.id)}/ontology/raw?format=${encodeURIComponent(
            format,
          )}`,
        );
        // 连点两个「查看原文」时，先发的那条可能后回来：只许最新一号写。
        if (seq !== ontologyRawSeq || !box.isConnected) return undefined;
        box.innerHTML = `<pre class="ontology-raw-pre">${esc(text)}</pre>`;
      } catch (error) {
        if (seq !== ontologyRawSeq || !box.isConnected) return undefined;
        box.innerHTML = `<p class="small muted">${esc(error.message)}</p>`;
      }
      return undefined;
    }
    case "remove-agent":
      return openRemoveAgentDialog();
    case "add-agent":
      return openAddDialog();
    default:
      return undefined;
  }
}

/* ------------------------------------------------------------------ 弹窗 */

function openModal(html, { className = "" } = {}) {
  const root = $("#modal-root");
  // Another dialog is about to take `#modal-root`. If a confirmation was pending
  // there, settle it now as unanswered: leaving it armed would fire the model's
  // canceller later, when an unrelated dialog is closed.
  const pending = confirmCanceller;
  confirmCanceller = null;
  if (pending) pending();
  resetPress();
  const classes = className ? `modal ${className}` : "modal";
  root.innerHTML = `<div class="modal-backdrop" data-backdrop="1">
    <div class="${classes}" role="dialog" aria-modal="true">${html}</div>
  </div>`;
  document.body.style.overflow = "hidden";
  const focusable = root.querySelector("input, textarea, button");
  if (focusable) setTimeout(() => focusable.focus(), 0);
}

//: Who to tell when the dialog goes away without a decision (backdrop, Escape,
//: the close button). Without this a gated delete would look cancelled to the
//: user and still be pending to the model — for up to its 120s timeout.
let confirmCanceller = null;

//: pointerdown 的落点，`{ id, target }`。拖音量滑块拖出面板、松手落在遮罩上时，
//: click 的落点是按下点与松开点的**公共祖先** —— 正是遮罩。只看 click 就会把
//: 「滑块的松手」当成「点外面」，一段操作做到一半面板被抽走。判据在 modal.js。
//:
//: 带 pointerId，并且记下最后抬起的那一次：click 本身不带 pointerId，只能
//: 靠「最后一次 pointerup」把它绑到某一次按下。多指时手指 A 按在面板里、手指 B
//: 按下遮罩会覆盖 pressedOn，A 拖出面板松手时 click 的落点是公共祖先（遮罩）——
//: 不比对 id 就会拿 B 的落点判成「点外面」，面板被误关。
//: 它不需要定时器 —— 被下一次 pointerdown 覆盖、被 click 取走，就够干净了；
//: 靠事件时序（pointerup 的清空早于 click）反而会在触摸上失效。
let pressedOn = null;

//: 最近一次 pointerup 的 pointerId。click 与它比对，绑不上就当「没记录」。
let releasedId = null;

//: 最近一次 pointerup 的落点。判据要求它也在遮罩上 —— 从遮罩按下、拖进面板
//: 松手时 click 的落点同样是公共祖先（遮罩），只看按下点会误关。
let releasedOn = null;

/**
 * 清掉「这一次点击属于哪一次按下」的暂存。
 *
 * **所有会拆掉弹层的路径都要调**：`openModal()` / `closeModal()`（替换或清空
 * `#modal-root`）、`openPreview()` / `closePreview()`（替换或清空灯箱的 shell）。
 * 漏一处，一个针对旧弹层的按下点就会活到下一个弹层里，它的 `target` 还指着
 * 已被摘掉的 DOM 子树。「按下点不活过它所属的弹窗」这个不变量只靠这一个函数守住。
 */
function resetPress() {
  pressedOn = null;
  releasedId = null;
  releasedOn = null;
}

function closeModal() {
  const cancel = confirmCanceller;
  confirmCanceller = null;
  resetPress();
  $("#modal-root").innerHTML = "";
  document.body.style.overflow = "";
  if (cancel) cancel();
}

function confirmDialog({ title, sub, ok, onConfirm, onCancel }) {
  openModal(`
    <h2>${esc(title)}</h2>
    <p class="sub">${esc(sub)}</p>
    <footer>
      <button class="btn ghost" data-close="1" type="button">${esc(t("cancel"))}</button>
      <button class="btn primary" id="confirm-ok" type="button">${esc(ok)}</button>
    </footer>`);
  // Armed after mounting: `openModal` settles (and clears) the previous one.
  confirmCanceller = onCancel || null;
  $("#confirm-ok").addEventListener("click", () => {
    confirmCanceller = null;
    closeModal();
    onConfirm();
  });
}

function openRenameDialog() {
  const session = state.session;
  if (!session) return;
  openModal(`
    <h2>${esc(t("rename.title"))}</h2>
    <form id="rename-form">
      <div class="field">
        <label for="rename-input">${esc(t("rename.label"))}</label>
        <input id="rename-input" value="${esc(session.title || "")}" maxlength="80" required />
      </div>
      <footer>
        <button class="btn ghost" data-close="1" type="button">${esc(t("cancel"))}</button>
        <button class="btn primary" type="submit">${esc(t("save"))}</button>
      </footer>
    </form>`);

  $("#rename-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const title = $("#rename-input").value.trim();
    if (!title) return;
    try {
      const data = await api(`${API}/sessions/${encodeURIComponent(session.id)}`, {
        method: "PATCH",
        body: { title },
      });
      state.session = data.session;
      closeModal();
      renderTop();
      renderChat();
      await refreshSessions();
      toast(t("rename.ok"));
    } catch (error) {
      toast(error.message, "error");
    }
  });
}

function openDeleteSessionDialog() {
  const session = state.session;
  if (!session) return;
  confirmDialog({
    title: t("delete.title"),
    sub: t("delete.sub"),
    ok: t("delete"),
    onConfirm: async () => {
      try {
        await api(`${API}/sessions/${encodeURIComponent(session.id)}`, { method: "DELETE" });
        state.session = null;
        state.draft = true;
        await refreshSessions();
        go(`#/a/${encodeURIComponent(state.agentId)}/new`);
        toast(t("delete.ok"));
      } catch (error) {
        toast(error.message, "error");
      }
    },
  });
}

function openInfoDialog() {
  const agent = currentAgent();
  if (!agent) return;
  const skills = Array.isArray(agent.skills) && agent.skills.length
    ? agent.skills.join("、")
    : "—";
  openModal(`
    <h2>${esc(t("info.title"))}</h2>
    <dl class="kv">
      <dt>${esc(t("agents"))}</dt><dd>${esc(agent.name || agent.url)}</dd>
      <dt>${esc(t("info.description"))}</dt><dd>${esc(agent.description || "—")}</dd>
      <dt>${esc(t("info.skills"))}</dt><dd>${esc(skills)}</dd>
      <dt>${esc(t("info.status"))}</dt><dd>${esc(stateLabel(agent.status))}</dd>
      <dt>${esc(t("info.seen"))}</dt><dd>${esc(fmtTime(agent.lastOkAt) || "—")}</dd>
      <dt>${esc(t("info.sessions"))}</dt><dd>${esc(String(agent.sessionCount || 0))}</dd>
    </dl>
    <footer>
      <button class="btn" data-close="1" type="button">${esc(t("cancel"))}</button>
    </footer>`);
}

/* ------------------------------------------------------------------ 本体 */

//: 当前查看器的那一份（agent id + 数据 + 搜索词）。刷新、原文、搜索都从它出发 ——
//: 三个入口各存一份，改写其中一个就会留下一个看不见的旧值。
let ontologyView = null;
//: 搜索框的防抖定时器（模块级：重画整页时要能撤掉上一次还没触发的回调）。
let ontologySearchTimer = 0;
//: 每次读本体 / 读原文都领一个新号。两次请求乱序回来时，只有最新那一号许写
//: 界面 —— 否则一个慢的旧请求会把新请求的结果盖掉（刷新按钮尤其容易连点）。
let ontologySeq = 0;
let ontologyRawSeq = 0;
//: 推理请求的世代号（与上面两个同理：只许最新那一号写界面）。
let ontologyReasonSeq = 0;

function ontologyModel(data) {
  const model = (data && data.model) || {};
  const counts = model.counts || {};
  return {
    title: model.title || "",
    description: model.description || "",
    classes: Array.isArray(model.classes) ? model.classes : [],
    slots: Array.isArray(model.slots) ? model.slots : [],
    enums: Array.isArray(model.enums) ? model.enums : [],
    individuals: Array.isArray(model.individuals) ? model.individuals : [],
    // 公理层与推理块同样要带上：漏了它们，公理区永远说「没有公理层」、推理横幅永不出现。
    axioms: model.axioms && typeof model.axioms === "object" ? model.axioms : {},
    reasoning: model.reasoning && typeof model.reasoning === "object" ? model.reasoning : null,
    // 四个数一起给默认值：少一个就会把 `{individuals}` 印成 "undefined"。
    counts: {
      classes: counts.classes || 0,
      slots: counts.slots || 0,
      enums: counts.enums || 0,
      individuals: counts.individuals || 0,
    },
  };
}

/** 一个 id 的引用画法：`<code>id</code>` 加 label（与 id 不同时），推断与声明同一把尺子。 */
function ontologyRefHtml(id, byId) {
  const entry = byId && typeof byId.get === "function" ? byId.get(id) : null;
  const label =
    entry && entry.label && entry.label !== id
      ? ` <span class="ontology-label">${esc(entry.label)}</span>`
      : "";
  return `<code>${esc(id)}</code>${label}`;
}

function ontologyClassHtml(item, slotById, classById, inferredParents) {
  const rows = (item.slots || [])
    .map((id) => slotById.get(id))
    .filter(Boolean)
    .map((slot) => {
      const flags = [];
      if (slot.required === true) flags.push(t("ontology.required"));
      if (slot.multivalued === true) flags.push(t("ontology.multivalued"));
      return `<tr>
        <td><code>${esc(slot.id)}</code></td>
        <td>${esc(slot.label)}</td>
        <td>${esc(slot.range || "—")}</td>
        <td>${esc(flags.join(" · ") || "—")}</td>
        <td>${esc(slot.description || "")}</td>
      </tr>`;
    });
  const parents = (item.parents || []).length
    ? `<div class="ontology-parents"><span class="muted">${esc(t("ontology.parents"))}</span> ${item.parents
        .map((parent) => ontologyRefHtml(parent, classById))
        .join(" ")}</div>`
    : "";
  // 推断出来的父类不是本体里的声明：单列一行、写明「推断」，不与上面的声明混在一起。
  const inferred = (inferredParents || []).length
    ? `<div class="ontology-parents ontology-inferred"><span class="muted">${esc(
        t("ontology.inferred.parents"),
      )}</span> ${inferredParents.map((parent) => ontologyRefHtml(parent, classById)).join(" ")}</div>`
    : "";
  const table = rows.length
    ? `<table class="ontology-slots">
        <thead><tr>
          <th>${esc(t("ontology.slots"))}</th><th></th>
          <th>${esc(t("ontology.range"))}</th><th></th>
          <th>${esc(t("ontology.description"))}</th>
        </tr></thead>
        <tbody>${rows.join("")}</tbody>
      </table>`
    : "";
  return `<li class="ontology-class">
    <details>
      <summary><code>${esc(item.id)}</code> <span class="ontology-label">${esc(item.label)}</span></summary>
      ${item.description ? `<p class="ontology-desc">${esc(item.description)}</p>` : ""}
      ${parents}
      ${inferred}
      ${table}
    </details>
  </li>`;
}

function ontologyEnumHtml(item) {
  const values = (item.values || []).map((value) => `<code>${esc(value)}</code>`).join(" ");
  return `<li class="ontology-enum">
    <div><code>${esc(item.id)}</code> <span class="ontology-label">${esc(item.label)}</span></div>
    ${item.description ? `<p class="ontology-desc">${esc(item.description)}</p>` : ""}
    ${values ? `<div class="ontology-values">${values}</div>` : ""}
  </li>`;
}

//: 字段值最长画多少字符。实例图里的值可能是整段文字（一条记忆的 content），
//: 全量画进 DOM、每次击键再重建会卡 —— 截断并如实说出总长度，全文在「查看原文」里。
const ONTOLOGY_VALUE_CHARS = 300;

function ontologyValueHtml(value) {
  const text = String(value === null || value === undefined ? "" : value);
  // 空串不是「没有值」，但也不能画成一个空白 span（工具那边写成 note=""）；
  // 画 — 才和上方「空值写 —」同一把尺子。
  if (!text) return `<span class="muted">—</span>`;
  if (text.length <= ONTOLOGY_VALUE_CHARS) {
    return `<span class="ontology-value">${esc(text)}</span>`;
  }
  let head = text.slice(0, ONTOLOGY_VALUE_CHARS);
  // 别把代理对切成半个：半个代理对在页面上就是一个「�」。
  const last = head.charCodeAt(head.length - 1);
  if (last >= 0xd800 && last <= 0xdbff) head = head.slice(0, -1);
  return `<span class="ontology-value">${esc(head)}…</span>
    <span class="ontology-more muted">${esc(t("ontology.valueTruncated", { n: text.length }))}</span>`;
}

//: 一条个体最多画多少字段、每个字段最多画多少个值。JSON-LD 的数组 / @list 会
//: 全部摊平进 field.values —— 一条个体几十个字段、每个字段上百个值，每次击键
//: （paintOntology 整段重建）都画进 DOM 会卡，与上面「上限 + 如实说出省略」同理。
const ONTOLOGY_FIELD_LIMIT = 20;
const ONTOLOGY_FIELD_VALUE_LIMIT = 5;

function ontologyIndividualHtml(item, slotById, classById, inferredClasses) {
  // 类名也带上类标签（与槽位标签同一把尺子）：搜索按标签命中时，行里要看得见它。
  const classes = (item.classes || []).map((name) => ontologyRefHtml(name, classById)).join(" ");
  // 推断出来的类型单列一行（与类卡上的「推断父类」同一条规矩）：推断不是声明。
  const inferred = (inferredClasses || []).length
    ? `<div class="ontology-inferred"><span class="muted">${esc(
        t("ontology.inferred.types"),
      )}</span> ${inferredClasses.map((name) => ontologyRefHtml(name, classById)).join(" ")}</div>`
    : "";
  const allFields = item.fields || [];
  const shownFields = allFields.slice(0, ONTOLOGY_FIELD_LIMIT);
  const rows = shownFields.map((field) => {
    const allValues = field.values || [];
    const shownValues = allValues.slice(0, ONTOLOGY_FIELD_VALUE_LIMIT);
    const moreValues =
      allValues.length > shownValues.length
        ? ` <span class="ontology-more muted">${esc(
            t("ontology.moreValues", { more: allValues.length - shownValues.length }),
          )}</span>`
        : "";
    const values = shownValues.length
      ? shownValues.map(ontologyValueHtml).join(" ") + moreValues
      : `<span class="muted">—</span>`;
    // 槽位标签也画出来（与类的槽位表同一把尺子）：搜索是按标签命中的，
    // 只画 id 会让人搜到了标签、行里却什么也不匹配。
    const slot = slotById && slotById.get(field.slot);
    const slotLabel =
      slot && slot.label && slot.label !== field.slot
        ? ` <span class="ontology-label">${esc(slot.label)}</span>`
        : "";
    return `<tr>
      <td><code>${esc(field.slot)}</code>${slotLabel}</td>
      <td>${values}</td>
    </tr>`;
  });
  if (allFields.length > shownFields.length) {
    rows.push(`<tr><td colspan="2" class="small muted">${esc(
      t("ontology.moreFields", { more: allFields.length - shownFields.length }),
    )}</td></tr>`);
  }
  const table = rows.length
    ? `<table class="ontology-slots ontology-fields">
        <thead><tr><th>${esc(t("ontology.fields"))}</th><th>${esc(t("ontology.value"))}</th></tr></thead>
        <tbody>${rows.join("")}</tbody>
      </table>`
    : "";
  return `<li class="ontology-individual">
    <details>
      <summary><code>${esc(item.id)}</code>${classes ? ` <span class="ontology-label">${classes}</span>` : ""}${
        item.label ? ` <span class="ontology-label">${esc(item.label)}</span>` : ""
      }</summary>
      ${inferred}
      ${table}
    </details>
  </li>`;
}

function ontologySourceBadge(source) {
  const label = t(`ontology.source.${source.format}`);
  if (source.status === "ok") {
    return `<span class="badge ontology-badge-ok">${esc(label)} · ${esc(t("ontology.source.ok"))}</span>`;
  }
  const code = source.errorCode || "unreachable";
  // `t()` 认不得的键会把键名原样吐出来 —— 后端新加一个 code 就会印出
  // “ontology.source.agent_retired”。认不得就退回通用那句。
  const key = `ontology.source.${code}`;
  const known = (DICT[lang] && DICT[lang][key]) || (DICT.zh && DICT.zh[key]);
  const why = t(known ? key : "ontology.source.unreachable", {
    detail: source.errorDetail || code,
  });
  return `<span class="badge ontology-badge-error">${esc(label)} · ${esc(t("ontology.source.error"))}</span>
    <span class="ontology-why">${esc(why)}</span>`;
}

function ontologySlotHtml(slot) {
  const flags = [];
  if (slot.required === true) flags.push(t("ontology.required"));
  if (slot.multivalued === true) flags.push(t("ontology.multivalued"));
  const meta = [`${t("ontology.range")} ${slot.range || "—"}`, ...flags].join(" · ");
  return `<li class="ontology-slot">
    <div><code>${esc(slot.id)}</code> <span class="ontology-label">${esc(slot.label)}</span></div>
    ${slot.description ? `<p class="ontology-desc">${esc(slot.description)}</p>` : ""}
    <div class="ontology-meta muted">${esc(meta)}</div>
  </li>`;
}

//: 一次最多画多少条个体。实例可能成百上千条（一份实例图里就是上百条记忆），
//: 字段值还可能是一整段文字 —— 每次击键都整段重建会卡。超出部分如实说出条数。
const ONTOLOGY_INDIVIDUAL_LIMIT = 50;

/**
 * 公理区：按类别分块，一行一句人话（读法在 ontology.js 的 describeAxiom / describeAxiomEntry）。
 *
 * 助手工具的紧凑读法仍是 `formatAxiom`（它给模型看）；这里给人看 —— 所以有分组、
 * 中文骨架、label 与 id 一起写，还有一段「怎么读这些行」的图例。
 */
function ontologyAxiomsHtml(groups, lookups) {
  if (!groups || !groups.length) return "";
  const legend = `<details class="ontology-axiom-legend">
    <summary>${esc(t("ontology.axiom.legend"))}</summary>
    <p class="small muted">${esc(t("ontology.axiom.legendText"))}</p>
  </details>`;
  const sections = groups.map((group) => {
    const key = group.category
      ? `ontology.axiom.category.${group.category}`
      : "ontology.axiom.category.other";
    const lines = group.entries
      .map((entry) => `<li class="ontology-axiom">${esc(describeAxiomEntry(entry, lookups, t))}</li>`)
      .join("");
    return `<section class="ontology-axiom-group">
      <h4>${esc(t(key))} (${group.entries.length})</h4>
      <ul class="ontology-list">${lines}</ul>
    </section>`;
  });
  return legend + sections.join("");
}

/**
 * 推理块里「实际有结果的那一份」（可能被 skipped —— 横幅要照实说原因）。
 *
 * describe() 只算 RL：在能跑 DL 的宿主上 `resolved` 是 dl，而 byEngine 里只有 rl 的
 * 那一份（与 catalog.js 的 pickEngineKey 同一条规矩）。`resolved` 那一份在就用它，
 * 缺席才读实际有的那份 —— 别把「有推断」读成「没有推断」。横幅与卡片都走这一条规则。
 */
function ontologyEngineResult(reasoning) {
  const byEngine = (reasoning && reasoning.byEngine) || {};
  const resolved = String((reasoning && reasoning.resolved) || "");
  // resolved 那一份在（哪怕被 skipped）就用它：被跳过的原因要照实画出来，
  // 不能拿另一个引擎的结果顶上（「没跑」与「跑了没问题」长得一样最不该犯）。
  if (resolved && byEngine[resolved]) return byEngine[resolved];
  const first = Object.keys(byEngine)[0];
  return first ? byEngine[first] : null;
}

/** 推理块里当前生效引擎的那一份结果（没跑 / 被跳过 / 不可用时是 null）。 */
function ontologyReasoningResult(reasoning) {
  if (!reasoning || typeof reasoning !== "object") return null;
  const result = ontologyEngineResult(reasoning);
  if (!result || result.skipped) return null;
  return result;
}

//: 推断结果按推理块缓存：搜索每击键都会重画列表，而推断只随推理结果变
//:（与 ontology.js 的 axiomIndexCache 同一条规矩）。
const inferredCache = new WeakMap();

/**
 * 把推理块里的推断按「挂在谁身上」分好组：类 → 推断父类，个体 → 推断类型。
 *
 * 只认「实际有结果的那一份」（见 ontologyEngineResult）：把另一个引擎的结论也挂上卡片，
 * 就成了「两套推断混在一张表里」而页面上看不出哪条来自谁。
 */
function ontologyInferred(reasoning) {
  const cacheKey = reasoning && typeof reasoning === "object" ? reasoning : null;
  if (cacheKey && inferredCache.has(cacheKey)) return inferredCache.get(cacheKey);
  const parentsByClass = new Map();
  const typesByIndividual = new Map();
  const out = { parentsByClass, typesByIndividual };
  const result = ontologyReasoningResult(reasoning);
  if (!result) {
    if (cacheKey) inferredCache.set(cacheKey, out);
    return out;
  }
  const block = result.inferred || {};
  for (const pair of block.hierarchy || []) {
    if (!Array.isArray(pair) || pair.length < 2) continue;
    const child = String(pair[0]);
    const parent = String(pair[1]);
    if (!parentsByClass.has(child)) parentsByClass.set(child, []);
    const list = parentsByClass.get(child);
    if (!list.includes(parent)) list.push(parent);
  }
  for (const pair of block.types || []) {
    if (!Array.isArray(pair) || pair.length < 2) continue;
    const individual = String(pair[0]);
    const cls = String(pair[1]);
    if (!typesByIndividual.has(individual)) typesByIndividual.set(individual, []);
    const list = typesByIndividual.get(individual);
    if (!list.includes(cls)) list.push(cls);
  }
  if (cacheKey) inferredCache.set(cacheKey, out);
  return out;
}

/**
 * 推理横幅：引擎徽标 + 一致性 + 上限/降级/分歧 + 运行按钮。
 *
 * 没有推理块时返回空串（LinkML 源不推理）。有块但结果被 skipped 时照实写原因 ——
 * 「没跑」和「跑了没问题」长得一样，是这一块最不该犯的错。
 */
function ontologyReasoningHtml(model, error = "", chosenEngine = "", running = false) {
  const block = (model && model.reasoning) || null;
  if (!block) return "";
  const available = block.available || {};
  const resolved = String(block.resolved || "");
  const source = String(block.engineSource || "default");
  const head = t("ontology.reasoning.engine", {
    engine: resolved.toUpperCase() || "?",
    source: t(`ontology.reasoning.source.${source}`),
  });
  const engineBadge = (key) => {
    const entry = available[key] || {};
    const state = entry.ok ? t("ontology.reasoning.ok") : t("ontology.reasoning.unavailable");
    const detail = entry.ok ? entry.version || "" : entry.reason || "";
    return `<span class="badge ontology-engine ${entry.ok ? "ontology-engine-ok" : "ontology-engine-off"}">${
      esc(`${key.toUpperCase()} · ${state}${detail ? ` · ${detail}` : ""}`)
    }</span>`;
  };
  const lines = [];
  if (block.fallbackReason) {
    lines.push(
      `<p class="ontology-reasoning-line muted">${esc(t("ontology.reasoning.fallback", { reason: block.fallbackReason }))}</p>`,
    );
  }
  if ((block.pending || []).length) {
    lines.push(
      `<p class="ontology-reasoning-line muted">${esc(
        t("ontology.reasoning.pending", { engines: (block.pending || []).join(", ").toUpperCase() }),
      )}</p>`,
    );
  }
  const result = ontologyEngineResult(block);
  let state = "unknown";
  if (result) {
    if (result.skipped) {
      lines.push(
        `<p class="ontology-reasoning-line">${esc(t("ontology.reasoning.skipped", { reason: result.skipped }))}</p>`,
      );
    } else {
      state = result.consistent === false ? "bad" : "good";
      const counts = result.counts || {};
      lines.push(
        `<p class="ontology-reasoning-line">${esc(
          `${result.engine || resolved}${
            result.engineVersion ? ` ${result.engineVersion}` : ""
          } · ${result.consistent === false ? t("ontology.reasoning.inconsistent") : t("ontology.reasoning.consistent")}`,
        )} <span class="muted">${esc(
          t("ontology.reasoning.inferred", {
            types: counts.inferredTypes || 0,
            hierarchy: counts.inferredHierarchy || 0,
            sameAs:
              counts.inferredSameAs === null || counts.inferredSameAs === undefined
                ? "—"
                : counts.inferredSameAs,
          }),
        )}</span></p>`,
      );
      const inferred = result.inferred || {};
      const detail = [];
      for (const pair of inferred.hierarchy || []) {
        if (Array.isArray(pair) && pair.length >= 2) detail.push(`${pair[0]} ⊑ ${pair[1]}`);
      }
      for (const pair of inferred.types || []) {
        if (Array.isArray(pair) && pair.length >= 2) detail.push(`${pair[0]} : ${pair[1]}`);
      }
      for (const pair of inferred.sameAs || []) {
        if (Array.isArray(pair) && pair.length >= 2) detail.push(`${pair[0]} = ${pair[1]}`);
      }
      if (detail.length) {
        const shownDetail = detail.slice(0, 60);
        lines.push(
          `<details class="ontology-reasoning-detail"><summary>${esc(
            t("ontology.reasoning.inferredDetail"),
          )} (${detail.length})</summary>${shownDetail
            .map((line) => `<div class="ontology-reasoning-line"><code>${esc(line)}</code></div>`)
            .join("")}${
            detail.length > shownDetail.length
              ? `<p class="small muted">… +${detail.length - shownDetail.length}</p>`
              : ""
          }</details>`,
        );
      }
      if ((result.unsatisfiable || []).length) {
        lines.push(
          `<p class="ontology-reasoning-line">${esc(
            t("ontology.reasoning.unsat", { list: result.unsatisfiable.slice(0, 20).join(", ") }),
          )}</p>`,
        );
      }
      const conflicts = result.conflicts || [];
      if (conflicts.length) {
        const shown = conflicts.slice(0, 5).map((item) => {
          const subject = item.subject ? `${item.subject}: ` : "";
          return `${item.kind || "?"} ${subject}${item.detail || ""}`;
        });
        lines.push(
          `<p class="ontology-reasoning-line">${esc(
            t("ontology.reasoning.conflicts", { n: conflicts.length, list: shown.join("; ") }),
          )}</p>`,
        );
      }
    }
  }
  if (block.disagreement) {
    const d = block.disagreement;
    lines.push(
      `<p class="ontology-reasoning-line">${esc(
        t("ontology.reasoning.disagreement", {
          field: d.field || "consistent",
          rl: String(d.rl),
          dl: String(d.dl),
          preferred: d.preferred || "dl",
        }),
      )}</p>`,
    );
  }
  // 页面上直接能跑推理 —— 与助手的 `panel_ontology_reason` 打同一个端点、同一份缓存：
  // 这里点一下，模型接着读到的就是同一份结论（反之亦然）。
  const engineSelect = ["auto", ...Object.keys(available)]
    .map((name) => {
      const entry = available[name];
      const off = entry && entry.ok === false;
      const why = off ? entry.reason || "" : "";
      const label = name === "auto" ? t("ontology.reasoning.engine.auto") : name.toUpperCase();
      const selected = name === chosenEngine ? " selected" : "";
      return `<option value="${esc(name)}"${selected}${off ? " disabled" : ""}${why ? ` title="${esc(why)}"` : ""}>${esc(label)}</option>`;
    })
    .join("");
  // 推理在跑时按钮与下拉都是禁用的（刷新 / 搜索重画横幅之后也要一样）：
  // 只靠点击时那一下判断，人会看到一个能点却没反应的按钮。
  const runningAttr = running ? " disabled" : "";
  const runLabel = t(running ? "ontology.reasoning.running" : "ontology.reasoning.run");
  const controls = `<span class="ontology-reasoning-actions">
      <select id="ontology-reason-engine" class="ontology-engine-select" aria-label="${esc(
        t("ontology.reasoning.engineLabel"),
      )}"${runningAttr}>${engineSelect}</select>
      <button class="btn sm" type="button" data-act="ontology-reason"${runningAttr}>${esc(runLabel)}</button>
    </span>`;
  // 失败照实写进这块（不是只弹一个会消失的 toast）：引擎跑不了的原因得留在眼前。
  if (error) lines.push(`<p class="ontology-reasoning-line">${esc(error)}</p>`);
  return `<div class="ontology-reasoning ontology-reasoning-${state}" id="ontology-reasoning">
    <div class="ontology-reasoning-head">
      <strong>${esc(t("ontology.reasoning"))}</strong>
      <span class="ontology-reasoning-engine">${esc(head)}</span>
      ${engineBadge("rl")}${engineBadge("dl")}
      ${controls}
    </div>
    ${lines.join("")}
  </div>`;
}

function ontologyListsHtml(model, query) {
  const filtered = ontologyFilter(model, query);
  const slotById = new Map(model.slots.map((slot) => [slot.id, slot]));
  const classById = new Map(model.classes.map((cls) => [cls.id, cls]));
  const individualById = new Map(model.individuals.map((item) => [item.id, item]));
  const lookups = { classById, slotById, individualById };
  // 推断结果（引擎跑过才有）：标在类卡与个体卡上，写明是「推断」而不是声明。
  const inferred = ontologyInferred(model.reasoning);
  const classes = filtered.classes
    .map((item) => ontologyClassHtml(item, slotById, classById, inferred.parentsByClass.get(item.id) || []))
    .join("");
  // 槽位也要单独列：模型里可以有没有被任何类引用的槽位，只在类下面看是看不到的。
  const slots = filtered.slots.map(ontologySlotHtml).join("");
  const enums = filtered.enums.map(ontologyEnumHtml).join("");
  // 公理按类别分组；计数按**组**（两两互不相交的一组合成一条，图例里写清楚）。
  const axiomGroupList = axiomGroups(filtered.axioms);
  const axiomCount = axiomGroupList.reduce((total, group) => total + group.entries.length, 0);
  const axioms = ontologyAxiomsHtml(axiomGroupList, lookups);
  const shown = filtered.individuals.slice(0, ONTOLOGY_INDIVIDUAL_LIMIT);
  const individuals = shown
    .map((item) =>
      ontologyIndividualHtml(item, slotById, classById, inferred.typesByIndividual.get(item.id) || []),
    )
    .join("");
  const individualMore =
    filtered.individuals.length > shown.length
      ? `<p class="small muted">${esc(
          t("ontology.moreIndividuals", {
            shown: shown.length,
            more: filtered.individuals.length - shown.length,
          }),
        )}</p>`
      : "";
  // 只有**搜索**没匹配到才说「没有匹配的条目」：空搜索时一个枚举都没有的模型
  // 很常见（LinkML 里大量如此），把那叫做「搜索没匹配」是说反了。
  const none = filtered.needle
    ? `<p class="small muted">${esc(t("ontology.noMatch"))}</p>`
    : "";
  return {
    classCount: filtered.classes.length,
    slotCount: filtered.slots.length,
    enumCount: filtered.enums.length,
    individualCount: filtered.individuals.length,
    axiomCount,
    // ontologyAxiomsHtml 自己带回容器（图例 <details> + 每类的 <section>/<ul>）：
    // 外面再套一层 <ul> 会把 <section> 塞进列表里（无效标记）。
    axioms: axioms || none || `<p class="small muted">${esc(t("ontology.axioms.none"))}</p>`,
    classes: classes ? `<ul class="ontology-list">${classes}</ul>` : none,
    slots: slots ? `<ul class="ontology-list">${slots}</ul>` : none,
    enums: enums ? `<ul class="ontology-list">${enums}</ul>` : none,
    individuals: individuals
      ? `<ul class="ontology-list">${individuals}</ul>${individualMore}`
      : none,
  };
}

/** 文本查看器里那条「新标签页打开本体图」的链接（agent 缺 id 就不画）。 */
function ontologyGraphLink(agent) {
  const id = agent && agent.id;
  if (!id) return "";
  return `<a class="link ontology-graph-link" href="${esc(ontologyGraphUrl(id))}" target="_blank" rel="noopener" title="${esc(
    t("ontology.graphHint"),
  )}">${esc(t("ontology.graph"))}</a>`;
}

function ontologyModalHtml(agent, data, query, reason = {}) {
  const model = ontologyModel(data);
  const reasonError = reason.error || "";
  const reasonEngine = reason.engine || "";
  const reasoning = Boolean(reason.running);
  // 全部源都没取到 / 没解析出来时 `model` 是 null：那时**没有模型**，
  // 不是「搜索没匹配」—— 一句「没有匹配的条目」会把这两件事说成一件。
  const hasModel = Boolean(data && data.model);
  const lists = hasModel ? ontologyListsHtml(model, query) : null;
  const sources = (data && data.sources) || [];
  const warnings = ((data && data.warnings) || [])
    .map((warning) => `<li>${esc(warning)}</li>`)
    .join("");
  // 只有真的取回过字节的源才有原文可看；取不回来的源点下去只会得到一句 502。
  const raw = sources
    .filter((source) => Number(source.bytes) > 0)
    .map(
      (source) =>
        `<button class="btn ghost sm" type="button" data-act="ontology-raw" data-format="${esc(
          source.format,
        )}">${esc(t("ontology.raw"))} · ${esc(t(`ontology.source.${source.format}`))}</button>`,
    )
    .join("");
  const sub = hasModel ? [model.title, model.description].filter(Boolean).join(" — ") : "";
  const body = hasModel
    ? `<div class="ontology-counts">${esc(t("ontology.counts", model.counts))}</div>
    <input id="ontology-search" class="ontology-search" type="search" autocomplete="off"
      placeholder="${esc(t("ontology.search"))}" value="${esc(query || "")}" />
    ${warnings ? `<ul class="ontology-warnings">${warnings}</ul>` : ""}
    ${ontologyReasoningHtml(model, reasonError, reasonEngine, reasoning)}
    <section class="ontology-section">
      <h3 id="ontology-classes-title">${esc(t("ontology.classes"))} (${lists.classCount})</h3>
      <div id="ontology-classes">${lists.classes}</div>
    </section>
    <section class="ontology-section">
      <h3 id="ontology-slots-title">${esc(t("ontology.slots"))} (${lists.slotCount})</h3>
      <div id="ontology-slots">${lists.slots}</div>
    </section>
    <section class="ontology-section">
      <h3 id="ontology-enums-title">${esc(t("ontology.enums"))} (${lists.enumCount})</h3>
      <div id="ontology-enums">${lists.enums}</div>
    </section>
    <section class="ontology-section">
      <h3 id="ontology-individuals-title">${esc(t("ontology.individuals"))} (${lists.individualCount})</h3>
      <div id="ontology-individuals">${lists.individuals}</div>
    </section>
    <section class="ontology-section">
      <h3 id="ontology-axioms-title">${esc(t("ontology.axioms"))} (${lists.axiomCount})</h3>
      <div id="ontology-axioms">${lists.axioms}</div>
    </section>`
    : `<p class="small muted">${esc(t("ontology.noModel"))}</p>
    ${warnings ? `<ul class="ontology-warnings">${warnings}</ul>` : ""}`;
  return `
    <h2>${esc(t("ontology.title"))}${agent && agent.name ? ` · ${esc(agent.name)}` : ""}</h2>
    ${sub ? `<p class="sub">${esc(sub)}</p>` : ""}
    <div class="ontology-topbar">
      <div class="ontology-sources">${sources.map(ontologySourceBadge).join("")}</div>
      ${ontologyGraphLink(agent)}
    </div>
    ${body}
    ${raw
      ? `<section class="ontology-raw">
      <div class="ontology-raw-actions">${raw}</div>
      <div id="ontology-raw-box"></div>
    </section>`
      : ""}
    <footer>
      <button class="btn ghost" type="button" data-act="ontology-refresh">${esc(t("ontology.refresh"))}</button>
      <button class="btn" data-close="1" type="button">${esc(t("ontology.close"))}</button>
    </footer>`;
}

async function openOntologyDialog(agentId) {
  const id = agentId || state.agentId;
  if (!id) return "";
  let agent = state.agents.find((item) => item.id === id) || null;
  if (!agent) {
    // 不在已加载的列表里（列表有 limit）：先向服务端问一次这个智能体的声明。
    // 不看一眼就返回 id，等于替服务端答应「已打开」—— 而它可能压根没声明。
    try {
      const data = await api(`${API}/agents/${encodeURIComponent(id)}`);
      // 详情接口把本体声明放在**顶层**（与 agent 并列），不在 agent 里面：
      // 不并回来，下面的 absent / retired 两道关就都不认，弹窗会开成空本体。
      agent = data.agent ? { ...data.agent, ontology: data.ontology } : null;
    } catch (error) {
      toast(error.message, "warn");
      return "";
    }
  }
  // 卡片没有声明本体：不打开一个空窗 —— 与面板上不出现入口是同一条规矩。
  if (agent && agent.ontology && agent.ontology.state === "absent") {
    toast(t("ontology.empty"), "warn");
    return "";
  }
  // 已被接替的条目：服务端会拒（409 agent_retired），地址现在属于别的智能体。
  // 在这里就拦住并返回空串 —— 否则 `ui_open` 会向模型报告「已打开」，
  // 而人在页面上看到的只是一张错误弹窗。
  if (agent && agent.status === "retired") {
    toast(t("ontology.retired"), "warn");
    return "";
  }
  ontologyView = { id, agent, data: null, query: "", reasonError: "", reasonEngine: "" };
  openModal(`<h2>${esc(t("ontology.title"))}</h2><p class="sub">${esc(t("ontology.loading"))}</p>`, {
    className: "ontology-modal",
  });
  // 不等抓取：首读要连源站抓文档（每个源最长一分钟），而 `ui_open` 只有 10 秒
  // 的预算。弹窗已经开在屏幕上了，数据到了再画 —— 让它等，模型就会被判超时。
  loadOntology(id, false).catch((error) => console.warn("ontology load failed", error));
  return (agent && agent.name) || id;
}

/** 刷新进行中：把按钮按下去并换文案 —— 一次刷新可能要重抓两个源（各一分钟）。 */
function markOntologyRefreshing(loading) {
  const button = $('[data-act="ontology-refresh"]');
  if (!button) return;
  button.disabled = Boolean(loading);
  button.textContent = loading ? t("ontology.refreshing") : t("ontology.refresh");
}

async function loadOntology(id, refresh) {
  if (!ontologyView || ontologyView.id !== id) return;
  if (refresh && ontologyView.loading) return;
  const seq = ++ontologySeq;
  ontologyView.loading = true;
  if (refresh) markOntologyRefreshing(true);
  try {
    const data = await api(
      `${API}/agents/${encodeURIComponent(id)}/ontology${refresh ? "?refresh=1" : ""}`,
    );
    // 强制刷新要重抓每个源（可能各一分钟）：连点两下刷新、或关掉再打开同一个
    // 智能体时，旧那一条会晚回来 —— 只许最新一号写进视图。
    if (!ontologyView || ontologyView.id !== id || seq !== ontologySeq) return;
    ontologyView.data = data;
    ontologyView.reasonError = "";
  } catch (error) {
    if (!ontologyView || ontologyView.id !== id || seq !== ontologySeq) return;
    ontologyView.loading = false;
    markOntologyRefreshing(false);
    if (!$(".ontology-modal")) {
      ontologyView = null;
      return;
    }
    // 屏幕上已经有内容时，一次刷新失败不该把它擦掉：说一句就够。
    if (ontologyView.data) {
      toast(t("ontology.refreshFailed", { detail: error.message }), "warn");
      return;
    }
    openModal(
      `<h2>${esc(t("ontology.title"))}</h2>
       <p class="sub">${esc(t("ontology.failed", { detail: error.message }))}</p>
       <footer><button class="btn" data-close="1" type="button">${esc(t("ontology.close"))}</button></footer>`,
      { className: "ontology-modal" },
    );
    return;
  }
  ontologyView.loading = false;
  markOntologyRefreshing(false);
  paintOntology(true);
}

/** 弹窗里当前展开着的 <details>（按 summary 文本认）：重画列表前后保住展开状态。 */
function ontologyOpenDetails() {
  const open = [];
  document.querySelectorAll(".ontology-modal details[open]").forEach((node) => {
    const summary = node.querySelector("summary");
    if (summary) open.push(summary.textContent);
  });
  return open;
}

function ontologyRestoreDetails(open) {
  if (!open || !open.length) return;
  const wanted = new Set(open);
  document.querySelectorAll(".ontology-modal details").forEach((node) => {
    const summary = node.querySelector("summary");
    if (summary && wanted.has(summary.textContent)) node.open = true;
  });
}

/** 推理跑完（或失败）只重画横幅与列表：搜索框的输入与光标留在原地。 */
function paintOntologyReasoning() {
  if (!ontologyView || !ontologyView.data || !ontologyView.data.model) return;
  const model = ontologyModel(ontologyView.data);
  const html = ontologyReasoningHtml(
    model,
    ontologyView.reasonError || "",
    ontologyView.reasonEngine || "",
    Boolean(ontologyView.reasoning),
  );
  const current = $("#ontology-reasoning");
  if (current) {
    if (html) current.outerHTML = html;
    else current.remove();
  }
  // 推断结果变了，卡片上的「推断父类 / 推断类型」也得跟着变。
  paintOntology(false);
}

function paintOntology(full) {
  if (!ontologyView || !ontologyView.data) return;
  const { agent, data, query } = ontologyView;
  // 抓取途中人可能已经关掉弹窗（或被别的弹窗顶掉）：那时不要再把它弹回来。
  if (!$(".ontology-modal")) {
    ontologyView = null;
    return;
  }
  if (data.state !== "declared") {
    openModal(
      `<h2>${esc(t("ontology.title"))}</h2><p class="sub">${esc(t("ontology.empty"))}</p>
       <footer><button class="btn" data-close="1" type="button">${esc(t("ontology.close"))}</button></footer>`,
      { className: "ontology-modal" },
    );
    return;
  }
  if (full) {
    // 重画整页时先撤掉上一次还没触发的搜索防抖：旧回调会对着新 DOM 再重建一遍
    // （还会把刚展开的 <details> 收回去）。
    clearTimeout(ontologySearchTimer);
    openModal(
      ontologyModalHtml(agent, data, query, {
        error: ontologyView.reasonError || "",
        engine: ontologyView.reasonEngine || "",
        running: Boolean(ontologyView.reasoning),
      }),
      { className: "ontology-modal" },
    );
    const search = $("#ontology-search");
    if (search) {
      // 每次击键整段重建列表（50 个体 × 20 字段 × 5 值）会卡；压一小段再画。
      search.addEventListener("input", () => {
        ontologyView.query = search.value;
        clearTimeout(ontologySearchTimer);
        ontologySearchTimer = setTimeout(() => paintOntology(false), 120);
      });
    }
    return;
  }
  // 只换列表：搜索框本身不重画，光标与输入法都在原地。
  // 展开着的卡片（类 / 个体 / 图例）要保住 —— 每按一次键就全收回去，等于把人刚
  // 展开的那张看丢了。
  const open = ontologyOpenDetails();
  const lists = ontologyListsHtml(ontologyModel(data), query);
  const boxes = [
    ["#ontology-classes", "#ontology-classes-title", "ontology.classes", lists.classes, lists.classCount],
    ["#ontology-slots", "#ontology-slots-title", "ontology.slots", lists.slots, lists.slotCount],
    ["#ontology-enums", "#ontology-enums-title", "ontology.enums", lists.enums, lists.enumCount],
    [
      "#ontology-individuals",
      "#ontology-individuals-title",
      "ontology.individuals",
      lists.individuals,
      lists.individualCount,
    ],
    ["#ontology-axioms", "#ontology-axioms-title", "ontology.axioms", lists.axioms, lists.axiomCount],
  ];
  for (const [box, title, key, html, count] of boxes) {
    const node = $(box);
    const heading = $(title);
    if (node) node.innerHTML = html;
    if (heading) heading.textContent = `${t(key)} (${count})`;
  }
  ontologyRestoreDetails(open);
}

function openRemoveAgentDialog() {
  const agent = currentAgent();
  if (!agent) return;
  confirmDialog({
    title: t("remove.title"),
    sub: t("remove.sub"),
    ok: t("remove"),
    onConfirm: async () => {
      let tokens = {};
      try {
        tokens = JSON.parse(localStorage.getItem(MANAGE_KEY) || "{}");
      } catch {
        tokens = {};
      }
      try {
        await api(`${API}/agents/${encodeURIComponent(agent.id)}`, {
          method: "DELETE",
          body: { token: tokens[agent.id] || "" },
        });
        delete tokens[agent.id];
        localStorage.setItem(MANAGE_KEY, JSON.stringify(tokens));
        state.agentId = null;
        state.session = null;
        state.sessions = [];
        await loadAgents();
        go("#/");
        toast(t("remove.ok"));
      } catch (error) {
        toast(error.message, "error");
      }
    },
  });
}

function openAddDialog() {
  openModal(`
    <h2>${esc(t("add.title"))}</h2>
    <p class="sub">${esc(t("add.sub"))}</p>
    <div id="add-error"></div>
    <form id="add-form">
      <div class="field">
        <label for="add-url">${esc(t("add.label"))}</label>
        <input id="add-url" type="url" required spellcheck="false"
               placeholder="${esc(t("add.placeholder"))}" />
        <span class="hint">${esc(t("add.hint"))}</span>
      </div>
      <footer>
        <button class="btn ghost" data-close="1" type="button">${esc(t("cancel"))}</button>
        <button class="btn primary" type="submit">${esc(t("add.submit"))}</button>
      </footer>
    </form>`);

  $("#add-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const url = $("#add-url").value.trim();
    if (!url) return;
    const submit = event.target.querySelector("button[type=submit]");
    submit.disabled = true;
    submit.textContent = t("add.fetching");
    try {
      const result = await api("/v1/agents", {
        method: "POST",
        body: { url },
        noAuthPrompt: true,
      });
      if (result.manageToken) {
        let tokens = {};
        try {
          tokens = JSON.parse(localStorage.getItem(MANAGE_KEY) || "{}");
        } catch {
          tokens = {};
        }
        tokens[result.id] = result.manageToken;
        localStorage.setItem(MANAGE_KEY, JSON.stringify(tokens));
        toast(t("add.ok"));
      } else {
        toast(t("add.exists"));
      }
      closeModal();
      await loadAgents();
      go(`#/a/${encodeURIComponent(result.id)}`);
    } catch (error) {
      submit.disabled = false;
      submit.textContent = t("add.submit");
      const detail = error.payload && error.payload.detail;
      const problems = (detail && detail.problems) || [];
      $("#add-error").innerHTML = `<div class="alert">${esc(error.message)}${
        problems.length ? `<br>${problems.map(esc).join("<br>")}` : ""
      }</div>`;
    }
  });
}

function openTokenDialog() {
  if ($("#token-form")) return;
  openModal(`
    <h2>${esc(t("token.title"))}</h2>
    <p class="sub">${esc(t("token.sub"))}</p>
    <form id="token-form">
      <div class="field">
        <label for="token-input">${esc(t("token.label"))}</label>
        <input id="token-input" type="password" autocomplete="off" required />
      </div>
      <footer>
        <button class="btn ghost" data-close="1" type="button">${esc(t("cancel"))}</button>
        <button class="btn primary" type="submit">${esc(t("token.submit"))}</button>
      </footer>
    </form>`);

  $("#token-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const value = $("#token-input").value.trim();
    if (!value) return;
    localStorage.setItem(TOKEN_KEY, value);
    // 旧口令取回的 blob 不能带进新口令。
    dropAttachmentCache();
    location.reload();
  });
}

/* ------------------------------------------------------------------ 设置 */

/** 权限 → 一句人话。四种状态都要有话说：`default` 不是错误，是「还没问过」。 */
function permissionHint(permission) {
  if (permission === "granted") return t("settings.desktop.granted");
  if (permission === "denied") return t("settings.desktop.denied");
  if (permission === "unsupported") return t("settings.desktop.unsupported");
  return t("settings.desktop.default");
}

// 设置弹窗对偏好 store 的订阅。弹窗被 openModal 换掉之后，订阅自己退场
// （`paint` 找不到控件就 unsubscribe），不会留着去碰一个不存在的 DOM。
let settingsOff = null;
//: 钉钉那一节的状态刷新器。弹窗没了（`paint` 找不到节点）就自己退场 ——
//: 与上面那条订阅同一条纪律：不留一个定时器去碰已经不存在的 DOM。
let dingTalkTimer = null;
//: 一次轮询还飞在路上。`fetch` 没有超时，不挡一下就会每 3 秒叠一个请求。
let dingTalkBusy = false;
//: 轮询间隔与单次上限。不设上限的话，一个永不返回的请求会把 `dingTalkBusy` 一直
//: 卡在 true，状态行从此冻在最后一个值上 —— 而这一行的全部意义就是说真话。
const DINGTALK_POLL_MS = 3000;
const DINGTALK_POLL_TIMEOUT_MS = 5000;
//: 每次保存 +1。保存之前发出的轮询，回来时读到的是旧凭据的状态，不许再画。
let dingTalkGen = 0;

/** 收掉状态刷新器：弹窗没了，就不该再有一个定时器去碰已经不存在的 DOM。 */
function stopDingTalkTimer() {
  if (dingTalkTimer) {
    clearInterval(dingTalkTimer);
    dingTalkTimer = null;
  }
}

/** 一次钉钉请求的上限。读设置与轮询共用一份 —— 两处各写一份，迟早会漂。 */
function dingTalkSignal() {
  return typeof AbortSignal !== "undefined" && AbortSignal.timeout
    ? AbortSignal.timeout(DINGTALK_POLL_TIMEOUT_MS)
    : undefined;
}

//: 服务端可能给出的状态。两边各写一份会漂，问一句「这是不是一个已知状态」时，
//: 文本与颜色又各写一遍，就会漂第二次。
const DINGTALK_STATES = ["off", "incomplete", "connecting", "online", "error", "denied", "unsupported"];

/** 服务端状态 → 这里认得的那个键；不认得的一律归到 `unknown`。文本与颜色共用它。 */
function dingTalkStateKey(status) {
  const state = String((status && status.state) || "off");
  return DINGTALK_STATES.includes(state) ? state : "unknown";
}

/**
 * 钉钉渠道的一条状态 → 一句人话。
 *
 * 状态名是服务端定的（`oacp.channels.dingtalk` 里的常量），这里只负责翻译：
 * 两边各写一份句子，迟早出现「弹窗说在线、实际在报错」。原因要带出来 ——
 * 「连不上」和「凭据被拒」是两件事，人要改的地方也不同。
 */
function dingTalkStateText(status) {
  const detail = String((status && status.detail) || "");
  // 服务端将来多一个状态时，说「连不上」是假话 —— 未知就说未知。
  const key = dingTalkStateKey(status);
  let text = t(`settings.dingtalk.state.${key}`);
  // 标点是语言的一部分：英文界面里不该出现全角括号与全角冒号。
  const wrap = (value) => (lang === "zh" ? `（${value}）` : ` (${value})`);
  if (detail && (key === "error" || key === "denied")) text += wrap(detail);
  else if (detail && key === "incomplete") text += (lang === "zh" ? "：" : ": ") + detail;
  return text;
}

/** 把一条状态画到面板上；节点不在 = 弹窗已经关了，顺手收掉定时器。 */
function paintDingTalk(data) {
  const line = $("#dingtalk-status");
  if (!line) {
    stopDingTalkTimer();
    return;
  }
  const status = (data && data.status) || { state: "off" };
  // 与句子里用的是同一个归一化：文字说「未知」时，颜色也得是「未知」的，否则
  // 一个方言般的新状态会同时得到一句「未知」和一种「正常」的颜色。
  line.dataset.state = dingTalkStateKey(status);
  line.textContent = dingTalkStateText(status);
}

/**
 * 设置面板里的「钉钉」一节：三个字段 + 一个开关，其余都是只读的。
 *
 * 它不属于上面那半「只存在这台浏览器」的偏好 —— 这三样存在服务端（与数据库
 * 同目录的 `dingtalk.json`），换浏览器也还在，所以副标题也跟着改了。
 */
function dingTalkSection(data) {
  // `undefined` = 还在读。这时**不画输入框**：一个空表单被点一下保存，就会真的
  // 把服务端的配置清掉。画成「读取中」，读回来之后整节替换。
  if (data === undefined) {
    return `
      <section id="dingtalk-section" data-loading="1">
        <h3 class="section-title">${esc(t("settings.dingtalk"))}</h3>
        <p class="hint">${esc(t("settings.dingtalk.loading"))}</p>
      </section>`;
  }
  // `null` = 读不到。这时**不画表单**：一张空表单被点一下保存，就会把服务端的
  // clientId、绑定和启用开关一起清掉 —— 一次网络抖动不该让人重新配一遍。
  if (data === null) {
    return `
      <section id="dingtalk-section" data-loading="0">
        <h3 class="section-title">${esc(t("settings.dingtalk"))}</h3>
        <p class="hint">${esc(t("settings.dingtalk.unreadable"))}</p>
        <div class="settings-actions">
          <button class="btn sm ghost" id="dingtalk-retry" type="button">${esc(t("settings.dingtalk.retry"))}</button>
        </div>
      </section>`;
  }
  const settings = (data && data.settings) || {};
  const available = data.available !== false;
  const status = (data && data.status) || { state: "off" };
  const selected = String(settings.agentId || "");
  const agents = state.agents || [];
  // 面板内置助手不是注册表里的一行，却是一个合法的绑定目标（钉钉里发
  // /use 智能体面板助手 选的就是它）。名字取自服务端 —— 两边各写一份中文，
  // 迟早出现「设置里叫一个名、/list 里叫另一个名」。
  // `available === false`：这个部署到不了内置助手（--no-agent、或没装 aaas），
  // 就别把它列成可绑定目标 —— 选了它也只会每条消息回一句「没有可用的助手」。
  // 不画选项、也不算「已知」，所以真存过的绑定仍由下面「已不在」的分支保住原值。
  const helper =
    data && data.assistant && data.assistant.available !== false ? data.assistant : null;
  const helperId = (helper && helper.id) || "";
  const known = [...(helperId ? [helperId] : []), ...agents.map((agent) => agent.id)];
  const options = [
    `<option value=""${selected ? "" : " selected"}>${esc(t("settings.dingtalk.agent.none"))}</option>`,
    ...(helperId
      ? [
          `<option value="${esc(helperId)}"${helperId === selected ? " selected" : ""}>${esc(helper.name || helperId)}</option>`,
        ]
      : []),
    ...agents.map(
      (agent) =>
        `<option value="${esc(agent.id)}"${agent.id === selected ? " selected" : ""}>${esc(agent.name || agent.url || agent.id)}</option>`,
    ),
    // 绑的智能体可能已经不在了（在别处移除）：照样把它列出来，否则下拉框会
    // 静默跳到第一项，人一保存就把绑定换成了另一个。内置助手就在这种情况里：
    // 名字由服务端给，所以这里也不该露出 `panel:assistant` 这个合成 id。
    ...(selected && !known.includes(selected)
      ? [
          `<option value="${esc(selected)}" selected>${esc(
            (data && data.assistant && data.assistant.id === selected && data.assistant.name) ||
              selected,
          )}</option>`,
        ]
      : []),
  ].join("");
  return `
    <section id="dingtalk-section" data-loading="0">
    <h3 class="section-title">${esc(t("settings.dingtalk"))}</h3>
    <p class="sub">${esc(t("settings.dingtalk.sub"))}</p>
    <div class="settings">
      <div class="setting-row">
        <label for="dingtalk-client">${esc(t("settings.dingtalk.clientId"))}</label>
        <input id="dingtalk-client" type="text" autocomplete="off" spellcheck="false"
               value="${esc(settings.clientId || "")}" />
      </div>
      <div class="setting-row">
        <label for="dingtalk-secret">${esc(t("settings.dingtalk.clientSecret"))}</label>
        <input id="dingtalk-secret" type="password" autocomplete="new-password"
               placeholder="${esc(settings.hasSecret ? t("settings.dingtalk.secret.kept") : "")}" />
      </div>
      <div class="setting-row">
        <label for="dingtalk-agent">${esc(t("settings.dingtalk.agent"))}</label>
        <select id="dingtalk-agent">${options}</select>
      </div>
      <div class="setting">
        <input type="checkbox" id="dingtalk-card"${settings.cardMode ? " checked" : ""} />
        <span class="setting-main">
          <label for="dingtalk-card">${esc(t("settings.dingtalk.card"))}</label>
          <span class="hint">${esc(t("settings.dingtalk.card.hint"))}</span>
        </span>
      </div>
      <div class="setting-row">
        <label for="dingtalk-card-template">${esc(t("settings.dingtalk.cardTemplate"))}</label>
        <input id="dingtalk-card-template" type="text" autocomplete="off" spellcheck="false"
               value="${esc(settings.cardTemplateId || "")}" />
      </div>
      <div class="setting">
        <input type="checkbox" id="dingtalk-enabled"${settings.enabled ? " checked" : ""} />
        <span class="setting-main">
          <label for="dingtalk-enabled">${esc(t("settings.dingtalk.enabled"))}</label>
          <span class="hint" id="dingtalk-status" data-state="${esc(dingTalkStateKey(status))}">${esc(dingTalkStateText(status))}</span>
        </span>
      </div>
      <p class="hint">${esc(t("settings.dingtalk.commands"))}</p>
      ${available ? "" : `<p class="hint">${esc(t("settings.dingtalk.install"))}</p>`}
      <div class="settings-actions">
        <button class="btn sm" id="dingtalk-save" type="button">${esc(t("settings.dingtalk.save"))}</button>
      </div>
    </div>
    </section>`;
}


/**
 * 读一次钉钉设置，把结果补进面板里那一节。
 *
 * 打开面板与「重试」按钮走的是同一条路 —— 两处各写一份的话，改了一边（比如 401
 * 时不许顶掉口令框）另一边就会漏。它只补这一节，从不重开弹窗。
 */
async function loadDingTalk() {
  // 与轮询同一个上限：`fetch` 没有超时，一次不回来的读取会让这一节永远停在
  // 「读取中」—— 那段骨架里一个能点的按钮都没有。
  const data = await api(`${API}/dingtalk`, { signal: dingTalkSignal() }).catch(() => null);
  const box = $("#dingtalk-section");
  // 弹窗已经被换掉（关掉了，或 401 时 api() 弹了口令框）就什么也不做 —— 顶掉
  // 口令框等于让人再也输不进口令。
  if (box && box.dataset.loading === "1") {
    box.outerHTML = dingTalkSection(data);
    bindDingTalkSection();
  }
}

async function openSettingsDialog() {
  if (!notifyStore) return;
  // 已经有一份读取画在屏幕上，才不再开一个 —— 重开会把人改过的本地偏好丢回去。
  // 只认「请求还在飞」不行：`fetch` 没有超时，那样一来「关掉弹窗再点一次设置」
  // 就变成了一个没有反应的点击。
  const loading = $("#dingtalk-section");
  if (loading && loading.dataset.loading === "1") return;
  // 先把弹窗开出来，再去读服务端的钉钉设置：上面那一半是本地偏好，不该被一次
  // 取数挡住；服务器慢的时候，「设置」按钮更不能看起来像死的。
  openSettingsDialogWith(undefined);
  await loadDingTalk();
}

function openSettingsDialogWith(dingtalk) {
  if (!notifyStore) return;
  const current = notifyStore.state;
  const checkbox = (id, key, label, hint = "") => `
    <div class="setting">
      <input type="checkbox" id="${id}"${current[key] ? " checked" : ""} />
      <span class="setting-main">
        <label for="${id}">${esc(label)}</label>
        ${hint ? `<span class="hint">${esc(hint)}</span>` : ""}
      </span>
    </div>`;
  // 音色选项来自 notify.js 的 SOUND_NAMES：界面上能选的就是音效表里真有的，
  // 不另抄一份名单。
  const tones = SOUND_NAMES.map(
    (name) =>
      `<option value="${name}"${name === current.tone ? " selected" : ""}>${esc(t(`settings.tone.${name}`))}</option>`,
  ).join("");
  openModal(
    `
    <h2>${esc(t("settings.title"))}</h2>
    <p class="sub">${esc(t("settings.sub"))}</p>
    <div class="settings">
      ${checkbox("notify-enabled", "enabled", t("settings.enabled"), t("settings.enabled.hint"))}
      ${checkbox("notify-sound", "sound", t("settings.sound"))}
      <div class="setting-row">
        <label for="notify-tone">${esc(t("settings.tone"))}</label>
        <select id="notify-tone">${tones}</select>
        <button class="btn sm ghost" id="notify-preview" type="button">${esc(t("settings.preview"))}</button>
      </div>
      <div class="setting-row">
        <label for="notify-volume">${esc(t("settings.volume"))}</label>
        <input type="range" id="notify-volume" min="${VOLUME.min}" max="${VOLUME.max}"
               step="1" value="${current.volume}" />
        <output id="notify-volume-out">${current.volume}%</output>
      </div>
      ${checkbox("notify-background", "backgroundOnly", t("settings.background"), t("settings.background.hint"))}
      ${checkbox("notify-desktop", "desktop", t("settings.desktop"))}
      <span class="hint" id="notify-desktop-hint">${esc(permissionHint(notifyPermission()))}</span>
    </div>
    ${dingTalkSection(dingtalk)}
    <footer>
      <button class="btn ghost" id="notify-reset" type="button">${esc(t("settings.reset"))}</button>
      <button class="btn" data-close="1" type="button">${esc(t("settings.close"))}</button>
    </footer>`,
    { className: "settings-modal" },
  );
  bindSettingsDialog();
}

function bindSettingsDialog() {
  const write = (patch) => {
    try {
      notifyStore.apply(patch);
    } catch (error) {
      toast(error.message, "error");
    }
  };
  const preview = () => {
    const current = notifyStore.state;
    // 试听是一次明确的手势：即使「播放提示音」关着也响 —— 人点的就是
    // 「让我听一声」。音量 0 是「本来就没声」，不是「浏览器出不了声」：
    // 先看音量，免得把人引到一个根本不存在的故障上。
    if (current.volume === 0) return;
    if (!playSound(current.tone, current.volume)) toast(t("settings.previewFailed"), "warn");
  };
  // 从 store 回写控件，而不是只在打开时写一次：模型也可能在这时调
  // ui_notify_settings，弹窗里显示的值必须与真正生效的值是同一份。
  const paint = () => {
    const enabled = $("#notify-enabled");
    if (!enabled) {
      // 弹窗已经被关掉（openModal 换掉了 #modal-root）：订阅到此为止。
      if (settingsOff) {
        settingsOff();
        settingsOff = null;
      }
      return;
    }
    const current = notifyStore.state;
    enabled.checked = current.enabled;
    $("#notify-sound").checked = current.sound;
    $("#notify-tone").value = current.tone;
    $("#notify-volume").value = String(current.volume);
    $("#notify-volume-out").textContent = `${current.volume}%`;
    $("#notify-background").checked = current.backgroundOnly;
    $("#notify-desktop").checked = current.desktop;
    $("#notify-preview").disabled = current.volume === 0;
    $("#notify-desktop-hint").textContent = permissionHint(notifyPermission());
  };
  if (settingsOff) settingsOff();
  settingsOff = notifyStore.subscribe(paint);

  $("#notify-enabled").addEventListener("change", (event) => write({ enabled: event.target.checked }));
  $("#notify-sound").addEventListener("change", (event) => write({ sound: event.target.checked }));
  $("#notify-tone").addEventListener("change", (event) => {
    write({ tone: event.target.value });
    preview();
  });
  $("#notify-volume").addEventListener("input", (event) => {
    // 拖动中只改内存、不落盘：每跳写一次 localStorage 会卡，而一次拖拽只该
    // 落一次盘 —— 与 layout.js 的拖拽同一条规矩。
    try {
      notifyStore.apply({ volume: Number(event.target.value) }, { persist: false });
    } catch (error) {
      toast(error.message, "error");
    }
  });
  // 松手才落盘、才响：拖动过程中每一格都响一声，没人受得了。
  $("#notify-volume").addEventListener("change", (event) => {
    write({ volume: Number(event.target.value) });
    preview();
  });
  $("#notify-preview").addEventListener("click", preview);
  $("#notify-background").addEventListener("change", (event) =>
    write({ backgroundOnly: event.target.checked }),
  );
  $("#notify-desktop").addEventListener("change", async (event) => {
    const box = event.target;
    if (!box.checked) {
      write({ desktop: false });
      return;
    }
    const permission = notifyPermission();
    if (permission === "unsupported" || permission === "denied") {
      box.checked = false;
      toast(permissionHint(permission), "warn");
      return;
    }
    // 这个勾选是**用户手势**：浏览器允许在这里弹授权框。任务完成那一刻没有
    // 手势，所以系统通知的授权只能发生在这里。
    let answer = permission;
    if (permission !== "granted") {
      try {
        answer = await Notification.requestPermission();
      } catch {
        // 有的环境里 requestPermission 会直接抛：以事后的真实权限为准。
        answer = notifyPermission();
      }
    }
    if (answer !== "granted") {
      box.checked = false;
      // 关掉授权框拿到的是 `default`，不是 `denied`：照实说，别把人送去改一个
      // 根本没被拒过的站点设置。
      toast(permissionHint(answer), "warn");
      return;
    }
    write({ desktop: true });
  });
  $("#notify-reset").addEventListener("click", () => notifyStore.reset());
  paint();
  // 钉钉那一节可能还没画出来（还在读），补上之后会再绑一次。
  bindDingTalkSection();
}

/**
 * 绑定钉钉那一节的事件。
 *
 * 读回设置之后整节会被替换成真的表单，所以它必须能重复调 —— 每次都绑在新节点上。
 */
function bindDingTalkSection() {
  const retry = $("#dingtalk-retry");
  if (retry) {
    retry.addEventListener("click", async () => {
      const box = $("#dingtalk-section");
      if (box) box.outerHTML = dingTalkSection(undefined);
      await loadDingTalk();
    });
  }
  // 钉钉：保存即生效（服务端会立刻按新配置重连），状态行随后跟着变。
  const dingTalkSave = $("#dingtalk-save");
  if (dingTalkSave) {
    dingTalkSave.addEventListener("click", async () => {
      dingTalkSave.disabled = true;
      try {
        const data = await api(`${API}/dingtalk`, {
          method: "PUT",
          body: {
            clientId: $("#dingtalk-client").value.trim(),
            // 留空 = 不改：表单里显示的是「已保存」，不是那一串字符。
            clientSecret: $("#dingtalk-secret").value.trim(),
            agentId: $("#dingtalk-agent").value,
            enabled: $("#dingtalk-enabled").checked,
            cardMode: $("#dingtalk-card").checked,
            cardTemplateId: $("#dingtalk-card-template").value.trim(),
          },
        });
        // 请求飞在路上时弹窗可能已经被关掉、或换成了另一个：这时取到的元素是
        // null，而那个 TypeError 会被下面的 catch 变成一句「保存失败」的假报错。
        // 这次保存之后，任何在它之前发出的轮询都过期了：它们读到的是旧凭据的
        // 状态，画回来就是「刚保存完，马上显示一个已经被替换掉的状态」。
        dingTalkGen += 1;
        const secret = $("#dingtalk-secret");
        if (secret) {
          secret.value = "";
          secret.placeholder =
            data && data.settings && data.settings.hasSecret
              ? t("settings.dingtalk.secret.kept")
              : "";
        }
        if (data) paintDingTalk(data);
        toast(t("settings.dingtalk.saved"));
      } catch (error) {
        toast(error.message, "error");
      } finally {
        dingTalkSave.disabled = false;
      }
    });
    // 状态是活的：连接在后台建起来，几秒后才知道成没成。只在弹窗开着时刷新。
    if (!dingTalkTimer) {
      dingTalkTimer = setInterval(() => {
        if (!$("#dingtalk-status")) {
          // 直接收定时器。`null` 在这一节已经是「读不到」的意思（见
          // `dingTalkSection`），让它兼职「顺手清个定时器」迟早会画错。
          stopDingTalkTimer();
          return;
        }
        // 上一枪还没回来就不发下一枪：叠着发会让一个早发的旧结果盖掉刚画的
        // 新状态，面板慢的时候还会越积越多。
        if (dingTalkBusy) return;
        dingTalkBusy = true;
        const gen = dingTalkGen;
        const signal = dingTalkSignal();
        // 读不到就说读不到：留着上一次的「已连上」，是这一行能说的最坏的谎话。
        // `noAuthPrompt`: 这是后台轮询。401 时弹口令框会把 `#modal-root` 整个
        // 换掉，人在表单里刚敲的 secret 也跟着没了 —— 等他自己动手时再弹。
        api(`${API}/dingtalk`, { signal, noAuthPrompt: true })
          .then((data) => {
            if (gen === dingTalkGen) paintDingTalk(data);
          })
          .catch(() => {
            if (gen === dingTalkGen) paintDingTalk({ status: { state: "unknown" } });
          })
          .finally(() => {
            dingTalkBusy = false;
          });
      }, DINGTALK_POLL_MS);
    }
  }
}

/**
 * `ui_notify_settings` 的唯一落点 —— 与设置面板共用 `notifyStore.apply`。
 *
 * `desktop=true` 只有在浏览器**已经允许**通知时才落地：模型调用不是用户
 * 手势，在那条路径上弹授权框只会被静默拒绝，然后「系统通知已开启」就是
 * 谎话。所以这里如实回 `desktopBlocked`，由能力层说给模型听。
 */
async function applyNotifySettings(patch = {}) {
  if (!notifyStore) throw new Error("notification settings are not ready");
  const request = patch && typeof patch === "object" ? patch : {};
  // 与 layout 那条接缝同一条理由：只带字段、不给 action 就当成 set；字段名写错
  // 由 store 当场报错（这里不过滤，否则一次「volumn=80」会静默变成 get）。
  const fields = Object.keys(request).filter((key) => key !== "action" && request[key] !== undefined);
  const action = request.action === undefined ? (fields.length ? "set" : "get") : request.action;
  const withPermission = (state, desktopBlocked = "") => ({
    ...state,
    permission: notifyPermission(),
    desktopBlocked,
  });

  if (action === "reset") {
    if (fields.length) {
      throw new Error(`notify reset: drop ${fields.join(" / ")} — reset restores every knob`);
    }
    return withPermission(notifyStore.reset());
  }
  if (action === "get") {
    if (fields.length) throw new Error("notify get only reads: drop the fields, or use action=set");
    // `adjusted` 属于**上一次写入**（夹过多少）：一次纯读不该重播它，否则模型
    // 会对着一次什么都没改的读取说「你的值被调整了」。
    return withPermission({ ...notifyStore.state, adjusted: [] });
  }
  if (action !== "set") {
    throw new Error(`notify: unknown action ${String(action)} (expected get / set / reset)`);
  }
  if (!fields.length) {
    throw new Error(
      "notify set: name at least one of enabled / sound / tone / volume / backgroundOnly / desktop",
    );
  }
  const next = {};
  for (const key of fields) next[key] = request[key];
  if (next.desktop === true) {
    const permission = notifyPermission();
    if (permission !== "granted") {
      const state = notifyStore.apply({ ...next, desktop: false });
      const blocked =
        permission === "unsupported" || permission === "denied" ? permission : "prompt-required";
      return withPermission(state, blocked);
    }
  }
  return withPermission(notifyStore.apply(next));
}

/* ------------------------------------------------------------------ 启动 */

function bindDom() {
  $("#search").addEventListener("input", (event) => {
    state.q = event.target.value;
    renderAgents();
  });

  $("#add-agent").addEventListener("click", () => openAddDialog());
  $("#lang").addEventListener("click", () => setLang(lang === "zh" ? "en" : "zh"));
  $("#settings").addEventListener("click", () => openSettingsDialog());
  $("#new-session").addEventListener("click", () => {
    if (state.agentId) go(`#/a/${encodeURIComponent(state.agentId)}/new`);
  });

  $("#composer").addEventListener("submit", (event) => {
    event.preventDefault();
    send();
  });

  // 可选类型只在 IMAGE_TYPES 声明一次，选择器的 accept 由它派生。
  // 文本附件也走这个 input。只列图片时系统选择器会把 .txt / .md / .log 滤掉，
  // 而按钮现在承诺它们能选。accept 只影响选择器的过滤，不参与校验：
  // 到底是不是文本仍然由字节说了算（decodeText），服务端还会再判一次。
  $("#attach-input").accept = [
    ...IMAGE_TYPES,
    ".txt", ".md", ".markdown", ".csv", ".json", ".log", ".yaml", ".yml",
    ".toml", ".ini", ".conf", ".xml", ".html", ".css", ".js", ".ts",
    "text/plain", "text/markdown", "text/csv", "application/json",
  ].join(",");
  $("#attach").addEventListener("click", () => $("#attach-input").click());
  $("#attach-input").addEventListener("change", (event) => {
    const picker = event.target;
    addFiles(picker.files).finally(() => {
      // 清空 value：同一个文件再选一次也要能触发 change。
      picker.value = "";
    });
  });

  // Ctrl+V 粘一张截图。挂在 document 上，不是挂在 #composer 上 —— 理由见 pasteAllowed。
  document.addEventListener("paste", (event) => {
    const clipboard = event.clipboardData;
    if (!clipboard) return;
    // 剪贴板只扫一次：纯文字粘贴一根手指都不碰，完整交还浏览器。
    // 抽好的列表往下传，pastedFiles 不再自己扫一遍 —— 两次 getAsFile()
    // 万一给出不同的东西，「有没有文件」与「收了什么」就会各说各话。
    const raw = pasteFiles(clipboard);
    if (!raw.length) return;
    if (event.target && event.target.id === "agent-input") {
      // 内置助手不收图（服务端也不收）；静默忽略等于「贴了，什么也没发生」。
      toast(t("attach.drawerNoImages"), "warn");
      return;
    }
    if (!pasteAllowed(event.target)) return;
    // 不 preventDefault：图片进附件条，文字照常落进 textarea。浏览器的原生粘贴
    // 一行都不用接管，也就没有「接管错了把文字吃掉」这一类 bug。
    pastedFiles(raw)
      .then((files) => {
        // 剪贴板里有文件、却没有一张是我们能收的（BMP/TIFF/PDF…）。
        // 静默丢弃正是这个仓库反复在修的那种失败，必须说一句话。
        // 粘贴这条路上仍然只收图片：`pastedFiles` 把非图片都滤掉了，而文字
        // 粘贴必须继续落进 textarea。所以这里说的是「粘贴只收图片」，不是
        // 「不支持这种类型」—— 后者会把一句正确的提示用在错误的场景里。
        if (!files.length) {
          toast(t("attach.typeImages"), "error");
          return;
        }
        // 截图混着一个 PDF 一起贴进来：图收下了，PDF 不能悄悄没掉。
        // 选文件那条路是逐个报的，两条入口该说同样的话。
        if (files.length < raw.length) toast(t("attach.typeImages"), "warn");
        // 准入闸门（有没有智能体、收不收图、忙不忙）统在 addFiles 里，不在这里
        // 再抄一遍 —— 抄两处，迟早一处改了另一处忘了，而两边一旦不一致，
        // 就会出现「按钮是灰的、Ctrl+V 却进得去」这种说不清的事。
        return addFiles(files);
      })
      .catch((error) => {
        // 只进 console 等于「贴了没反应」—— 正是本文件反复在修的那种静默丢弃。
        console.warn("paste failed", error);
        toast(t("error.generic"), "error");
      });
  });

  const input = $("#input");
  input.addEventListener("input", () => {
    autosize(input);
    $("#send").disabled = state.busy || (!input.value.trim() && !state.pending.length);
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      send();
    }
  });

  // 按下点记录器：capture 阶段，赶在面板里任何控件自己处理之前拿到它。
  document.addEventListener(
    "pointerdown",
    (event) => {
      pressedOn = { id: event.pointerId, target: event.target };
    },
    true,
  );
  // 只有 pointercancel 要立刻清：那之后**必定**没有 click（拖到一半被系统取消、
  // 触屏手势被接管）。pointerup 不能清 —— 它的 click 未必与本事件同一个 task：
  // 鼠标是 pointerup → mouseup → click 一口气派发，触摸 tap 的 click 却由浏览器
  // 的 tap 管线生成，可能落在更晚的 task 里。用 setTimeout 赌「同一轮」在触摸上
  // 会赌输，那时落点已空，于是**手机上点遮罩不关窗** —— 正是这次要修的那条路。
  // 留着也不串味：它会被下一次 pointerdown 覆盖、被 click 取走，且带着 pointerId。
  document.addEventListener(
    "pointercancel",
    (event) => {
      if (pressedOn && pressedOn.id === event.pointerId) pressedOn = null;
    },
    true,
  );
  // 哪一根手指刚抬起。click 用它与 pressedOn.id 比对 —— 绑不上就不采信。
  document.addEventListener(
    "pointerup",
    (event) => {
      releasedId = event.pointerId;
      releasedOn = event.target;
    },
    true,
  );

  document.addEventListener("click", (event) => {
    // 这一次点击对应的是哪一次按下。配对规则在 modal.js（pressedTarget）：
    // 键盘触发、没记过落点、多指借了别人的落点，都会得到 null —— 那时按
    // 「没记录」处理，失败方向是**不关**。取走即清，落点不会被第二次点击复用。
    const pressed = pressedTarget(event.detail, pressedOn, releasedId);
    // 抬起点也要在清空**之前**取走 —— 判据读的是 `releasedOn`，先清再读就永远是
    // null，「两头都在遮罩上」不成立，正常的点遮罩也关不掉（真机探针抓到的）。
    const released = releasedOn;
    resetPress();
    // 灯箱先于弹窗：它的根节点与 #modal-root 是两个，谁也不该被对方关掉。
    const preview = event.target.closest("[data-preview]");
    if (preview) {
      const id = preview.dataset.preview;
      const items = previewItems();
      const index = items.findIndex((item) => String(item.id) === String(id));
      // 找不到就是视图过期了（附件被删、或已经换了会话）。回退到 0 会打开一张
      // 毫不相干的图 —— 正是 openPreview 文档注释里警告的那种结果。
      if (index < 0) return;
      openPreview(items, index);
      return;
    }
    if (event.target.closest("[data-lightbox-close]")) {
      closePreview();
      return;
    }
    // 灯箱与弹窗共用同一条判据（modal.js）。这里原先自己写了一份
    // `event.target === closest(".lightbox-backdrop")`：它只解决了「后代不算」，
    // 没解决「在预览里按下、松手落在遮罩上」—— 同一个手势在灯箱里照样把预览
    // 抽走。两种弹层共用一份判据，行为才不会分叉。
    if (
      isOutsideClick(event.target, event.target.closest(LIGHTBOX_BACKDROP_SELECTOR), pressed, released)
    ) {
      closePreview();
      return;
    }
    const save = event.target.closest("[data-lightbox-download]");
    if (save) {
      downloadAttachment(save.dataset.lightboxDownload);
      return;
    }
    const newTab = event.target.closest("[data-lightbox-open]");
    if (newTab) {
      openAttachmentTab(newTab.dataset.lightboxOpen);
      return;
    }
    // 只切视图，不重取字节：切换按钮永远不触发网络请求。
    if (event.target.closest("[data-lightbox-view]")) {
      togglePreviewView();
      return;
    }
    // 点遮罩空白处才关。判据在 modal.js：遮罩是对话框的**父节点**，用
    // closest("[data-close]") 找关闭处会把面板里的每一次点击都认成点在外面
    // （设置面板里点一下复选框，整个面板就没了）。`data-close` 现在只属于
    // 显式关闭按钮 —— 这里先看遮罩，再看按钮，两者不共用一条判据。
    if (isOutsideClick(event.target, event.target.closest(BACKDROP_SELECTOR), pressed, released)) {
      closeModal();
      return;
    }
    const close = event.target.closest("[data-close]");
    if (close) {
      closeModal();
      return;
    }
    const agent = event.target.closest("[data-agent]");
    if (agent) {
      go(`#/a/${encodeURIComponent(agent.dataset.agent)}`);
      return;
    }
    const session = event.target.closest("[data-session]");
    if (session) {
      const id = session.dataset.session;
      const base = `#/a/${encodeURIComponent(state.agentId)}`;
      go(id ? `${base}/${encodeURIComponent(id)}` : `${base}/new`);
      return;
    }
    const detach = event.target.closest("[data-detach]");
    if (detach) {
      state.pending.splice(Number(detach.dataset.detach), 1);
      renderComposer();
      return;
    }
    const action = event.target.closest("[data-act]");
    // 元素本身也要传下去：`data-act="reading"` 的三个按钮靠 `data-value`
    // 区分档位，只传动作名等于把参数丢了。
    if (action) handleAction(action.dataset.act, action);
  });

  document.addEventListener("keydown", (event) => {
    // 灯箱声明了 aria-modal，焦点就不能走到背后的页面上：Tab / Shift+Tab 在
    // 它自己的可聚焦元素之间循环。没有这一条，aria-modal 只是一句声明。
    if (event.key === "Tab" && isPreviewOpen()) {
      const root = $("#lightbox-root");
      const focusable = Array.from(
        root.querySelectorAll(
          "button, [href], input, select, textarea, [tabindex]:not([tabindex='-1'])",
        ),
      ).filter((node) => !node.disabled);
      if (!focusable.length) {
        event.preventDefault();
      } else {
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        // 点了图或一句说明之后 activeElement 是 body：这时默认的 Tab 会落到
        // 遮罩背后的页面上（灯箱是 body 的最后一个节点）。所以「焦点不在层里」
        // 也算一次环绕，否则 aria-modal 只是一句声明。
        if (!root.contains(document.activeElement)) {
          event.preventDefault();
          (event.shiftKey ? last : first).focus();
        } else if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
      return;
    }
    if (event.key !== "Escape") return;
    // 灯箱在上层：Esc 先关它，再关弹窗。反过来会让人按一次 Esc 关掉一个
    // 看不见的弹窗，而眼前的图还开着。
    if (isPreviewOpen()) {
      closePreview();
      return;
    }
    closeModal();
  });

  window.addEventListener("hashchange", () => {
    // 路由变了，图还挂在上一个会话的附件上：先关掉，再渲染新页面。
    closePreview();
    route();
  });
}

async function boot() {
  // 先定布局再画第一屏：CSS 默认值与默认布局相同，所以只有「存过非默认值」
  // 的页面才会因为顺序而闪一下，而这里一步不差地在下一次 paint 之前就绪。
  layout = createLayout({ doc: document, win: window });
  layout.bind();
  layout.refresh();
  layout.subscribe(paintLayoutControls);
  // subscribe 不会回放当前状态，所以第一屏的按钮状态要在这儿落一次 ——
  // 否则 `#agent-dock` 一直停在 HTML 里的 aria-pressed="false"，明明默认是停靠。
  paintLayoutControls();
  applyLang();
  // 主题：与社区页同一个入口（`theme.js` 的 applyStoredTheme）—— 读存储、
  // 取不到 = 没选过、`auto` = 删属性，三条规则只有一份。
  applyStoredTheme({ root: document.documentElement });
  // 完成提醒的偏好。与布局同一条纪律：唯一写入口、坏存储回默认。
  notifyStore = createNotifyStore({ storage: safeStorage() });
  // 浏览器只允许在用户手势里启动 AudioContext，而任务完成的那一刻不一定有
  // 手势：第一次点击 / 按键时先把音频上下文预热好（失败静默 —— 没声音不等于
  // 页面坏了）。
  const prime = () => primeSound();
  document.addEventListener("pointerdown", prime, { once: true });
  document.addEventListener("keydown", prime, { once: true });
  bindDom();
  // 社区的链接是一扇门：只有 policy 回答 200 才打开（C2「存在即声明」）。
  // 关掉社区的部署里，一条通向 404 的链接比没有链接更糟 —— 人把正文写完，
  // 按下发送那一刻才被拒，写下的东西就白写了。所以它在 HTML 里默认 hidden，
  // 问过再开；问不出来（网络错、5xx）也当「没有」，宁可不给门。
  //
  // **同一个答案也决定助手能不能用社区。** 关掉社区的部署里，四个
  // `community_*` 不该出现在 declare 里：否则模型拿到一组只会 404 的能力，
  // 而 `community_publish` 还会先问身份、把人指向一个 404 的页面。
  const door = communityDoorOpens(fetch).catch((error) => {
    // 探针自己已经吞掉并 warn 过错误；这里兜的是「它之外」的意外 ——
    // 这条链接唯一的失效方式就是「永不出现」，不许再静默一次。
    console.warn(DOOR_TRACE, error);
    return false;
  });
  await loadSummary();
  await loadAgents().catch((error) => toast(error.message, "error"));
  await route();
  // 探针在 loadSummary 之前就发出去了，这里等的是它已经跑完的结果 ——
  // 正常部署里不额外花时间，而助手必须在**声明之前**知道答案。
  const communityOpen = await door;
  revealDoor(document, communityOpen);
  window.oacp.community = communityOpen ? communityAccess : null;
  startAgent();
}

/* ------------------------------------------------- 内置助手（agent native）
 *
 * The drawer is the only module that may touch the page from the agent side, so
 * it gets one explicit façade instead of reaching into this file's closures.
 * Everything here already existed; nothing is exported from app.js itself, which
 * keeps the page a page rather than a library.
 */

/**
 * 社区客户端。懒加载：关掉社区的部署不该为它多下载一份客户端，而面板页与
 * 社区页同源 —— 身份（IndexedDB 里的私钥）与端点从这里都可达。
 */
let communityClient = null;
async function communityModule() {
  if (!communityClient) communityClient = await import("./community.js");
  return communityClient;
}

/**
 * 读这台浏览器存的身份；读不到（IndexedDB 被拦 / 版本变更中止）就当没有。
 *
 * 与 `theme.js` 对被拦的 `localStorage` 同一条 fail-closed 规则：读不到 = 没选过，
 * 而不是把 DOMException 漏给模型（那会是一句它读不懂、也修不了的错）。
 *
 * 预检（`identity()`）与签名（`publish()`）共用它：两处各写一遍，改一处就会让
 * 「说有身份」与「签得出来」悄悄不一致。
 */
async function loadStoredIdentity(mod) {
  try {
    return await mod.loadIdentity();
  } catch {
    return null;
  }
}

/**
 * 社区：内置助手读帖 / 发帖的唯一入口。
 *
 * 签名只在这里发生 —— 私钥不出浏览器，也不经过模型：模型给的是正文，
 * 签的是用户自己的钥。没有身份时**绝不代生成**一把：那把钥就是「本站账号」
 * 的身份，生成它必须是人在社区页上的一次明确动作。
 *
 * 它**不**直接挂在 `window.oacp` 上：挂不挂由 boot() 的门探针决定 —— 关掉社区
 * 的部署里，四个工具不该出现在 declare 里。
 */
const communityAccess = {
  async policy() {
    return (await communityModule()).policy();
  },
  async posts(query) {
    return (await communityModule()).listPosts(query);
  },
  async post(id) {
    return (await communityModule()).getPost(id);
  },
  /**
   * 这台浏览器有没有可签名的身份。**只回答，不创建** —— 助手在弹确认门之前
   * 先问它，于是「没有身份」不会等到人读完正文、点了确认才说。
   */
  async identity() {
    const mod = await communityModule();
    const identity = await loadStoredIdentity(mod);
    // 判据与 `signHumanPost` 共用 `hasSigningKey`：有记录 ≠ 有钥（IndexedDB
    // 可以被改坏），两处各写一遍就会在「人点了确认之后」才说没有身份。
    return mod.hasSigningKey(identity) ? { kid: identity.kid || "" } : null;
  },
  async publish({ body, inReplyTo } = {}) {
    const mod = await communityModule();
    const identity = await loadStoredIdentity(mod);
    // 签名与「没有身份就抛」都在 community.js 的 signHumanPost：与社区页的
    // composer 同一条路，于是「绝不代生成一把钥」只有一处要守。
    return mod.publish(await mod.signHumanPost(identity, { body, inReplyTo }));
  },
};

window.oacp = {
  api,
  go,
  state,
  t,
  toast,
  addFiles,
  setLang,
  setTheme: applyTheme,
  // 完成提醒：设置面板与模型共用一条写入口（notifyStore.apply），于是
  // 「模型说改了、页面没变」在这里不可能发生。
  notifySettings: (patch = {}) => applyNotifySettings(patch),
  notifyDone: (info = {}) => notifyDone(info),
  // 本体查看器：助手 `ui_open(kind="ontology")` 走这一条，与面板上那个按钮同路。
  openOntology: (id) => openOntologyDialog(id),
  /**
   * 布局：模型与人共用同一条写入口（layout.apply → CSS 变量 → localStorage）。
   * `action` 只决定「读 / 写 / 复位」，写法本身只有一份 —— 两条路迟早会
   * 分叉成「模型以为改了、页面没变」。
   */
  setLayout: (patch = {}) => {
    const request = patch && typeof patch === "object" ? patch : {};
    if (!layout) return null;
    const fields = ["reading", "sidebar", "drawer", "docked"].filter((key) => request[key] !== undefined);
    const action = request.action === undefined ? (fields.length ? "set" : "get") : request.action;
    if (action === "reset") {
      // 复位会把每个旋钮都还原，所以带上其它字段一定是模型理解错了：
      // 静默丢掉那些字段，等于告诉它「复位 + reading=wide」两件事都做了。
      if (fields.length) {
        throw new Error(`layout reset: drop ${fields.join(" / ")} — reset restores every knob`);
      }
      return layout.reset();
    }
    if (action === "get") {
      if (fields.length) throw new Error("layout get only reads: drop the fields, or use action=set");
      return layout.state;
    }
    if (action !== "set") {
      // 未知动作以前会掉进「返回现状」—— 调用方拿到一个长得像成功的快照，
      // 其实什么都没发生。和 apply() 拒绝陌生字段是同一条规矩。
      throw new Error(`layout: unknown action ${String(action)} (expected get / set / reset)`);
    }
    // **显式**翻译模型那边的字段名。这里绝不能用 `...rest` 透传：
    // `ui_layout` 声明的是 `sidebar`，控制器内部叫 `side`，透传等于把每一次
    // 「把左栏调宽」静默丢掉（这个 bug 真的发生过，e2e 抓到的）。
    const next = {};
    if (request.reading !== undefined) next.reading = request.reading;
    if (request.sidebar !== undefined) next.side = request.sidebar;
    if (request.drawer !== undefined) next.drawer = request.drawer;
    if (request.docked !== undefined) next.docked = request.docked;
    if (!Object.keys(next).length) {
      throw new Error("layout set: name at least one of reading / sidebar / drawer / docked");
    }
    return layout.apply(next);
  },
  // 读状态走 `setLayout({ action: "get" })`，不单开一条出口 —— 少一个
  // 「没人调用、也没人测」的公共表面。
  renderAll,
  openModal,
  closeModal,
  confirmDialog,
  // 助手层的 ui_preview：打开灯箱的是页面，不是抽屉 —— 抽屉只传 id，
  // 会话守卫与「这个 id 属于当前会话」都在 panel.js 那一侧判。
  openPreview,
  closePreview,
  previewItems,
  lang: () => lang,
  panelToken: () => localStorage.getItem(TOKEN_KEY) || "",
  // The assistant removes agents through the same endpoint the page does, so it
  // needs the same per-agent manage token; without it a network-exposed panel
  // answers 401 to the assistant while a manual removal succeeds.
  // 由 boot() 的门探针决定：关掉社区的部署里这里是 null，四个 community_*
  // 工具因此根本不会被声明（见 boot() 里那段注释）。
  community: null,
  manageToken: (id) => {
    try {
      const tokens = JSON.parse(localStorage.getItem(MANAGE_KEY) || "{}");
      return tokens[id] || "";
    } catch {
      return "";
    }
  },
};

async function startAgent() {
  let panel = null;
  try {
    // Imported lazily. A static import would make a parse or evaluation error in the
    // assistant's modules abort *this* module before `boot()` ever runs — a blank
    // panel, which is the one failure "never a precondition" promises not to happen.
    const { createAgentPanel } = await import("./agent/panel.js");
    panel = createAgentPanel({ host: window.oacp });
    panel.bind();
  } catch (error) {
    // Absent, not broken: the page must still be the page. But a module that fails to
    // import or start is a bug, not "feature disabled", and silence would hide it.
    console.warn("assistant panel unavailable", error);
    return;
  }
  window.oacp.agent = panel;
  // Deliberately not awaited — connecting must never delay first paint, and a
  // server that is not there must not surface as an error on an unrelated page.
  panel.boot().catch((error) => console.warn("assistant panel failed to start", error));
}

boot();
