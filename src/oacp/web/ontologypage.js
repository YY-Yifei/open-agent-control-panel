/* ontologypage.js —— /ontology 本体可视化页的入口（查看器里点出来，开在新标签页）。
 *
 * 文本型的本体查看器（弹窗）不变；这一页把同一份模型画成一张图：
 *   - 节点：类 / 枚举卡片（label、id、基元类型的槽位、实例数）
 *   - 连线：继承（实线指父类）、槽位（域 → 范围，带槽位名）、
 *     等价定义（点线）、互不相交（虚线，默认关；点开才画）
 *   - 点一张卡片：右侧详情（父类 / 槽位 / 实例 / 公理）
 *
 * 判据（谁连谁、谁在上谁在下、摆在哪）在 ontologygraph.js 里，node 里能单测；
 * 这一层只管 DOM 与交互。没有外部依赖、没有构建步骤。
 */

import { esc } from "./html.js";
import { applyStoredTheme } from "./theme.js";
import {
  ONTOLOGY_AGENT_PARAM,
  axiomGroups,
  describeAxiomEntry,
  ontologyAxioms,
} from "./ontology.js";
import {
  EDGE_KINDS,
  buildOntologyGraph,
  edgeGeometry,
  layoutOntologyGraph,
  nodeKey,
} from "./ontologygraph.js";

/** 词表只有这一份：中文与英文的键必须一一对应（测试钉住）。 */
export const TEXT = {
  zh: {
    "og.brand": "智能体面板",
    "og.title": "本体图",
    "og.back": "返回面板",
    "og.loading": "正在读取本体…",
    "og.missing": "地址里没有 agent 参数 —— 请从面板的本体查看器点进来",
    "og.token": "这个面板要求口令：回到面板输入口令后再打开这张图",
    "og.failed": "读不出本体：{detail}",
    "og.absent": "这个智能体没有声明本体数据源",
    "og.noModel": "没有可展示的模型：声明的源都没取回来，或者解析失败",
    "og.counts": "{classes} 个类 · {slots} 个槽位 · {enums} 个枚举 · {individuals} 个实例",
    "og.search": "筛选类、枚举、槽位",
    "og.hint": "点一个节点，看它的父类、槽位、实例与公理；点空白处取消选择",
    "og.legend.subclass": "继承",
    "og.legend.slot": "槽位关系",
    "og.legend.equivalence": "等价定义",
    "og.legend.disjoint": "互不相交",
    "og.instanceCount": "{n} 个实例",
    "og.enumCount": "{n} 个取值",
    "og.moreAttrs": "+{n}",
    "og.parents": "父类",
    "og.slots": "槽位",
    "og.individuals": "实例",
    "og.axioms": "公理",
    "og.values": "取值",
    "og.noSlots": "没有槽位",
    "og.noIndividuals": "没有实例",
    "og.noAxioms": "没有涉及这个类的公理",
    "og.moreIndividuals": "还有 {n} 个未列出",
    "og.moreFields": "还有 {n} 个字段未列出",
    "og.moreValues": "（还有 {n} 个值未列出）",
    "og.required": "必填",
    "og.multivalued": "多值",
    "og.orphanSlots": "未归属任何类的槽位：{list}",

    // —— 本体助手（panel.js 的抽屉认这些键：状态、思考、提示、确认门）
    "agent.title": "本体助手",
    "agent.input": "本体助手输入框",
    "agent.placeholder": "问我这个本体里的事：类、槽位、实例、公理、推理",
    "agent.send": "发送",
    "agent.online": "在线",
    "agent.offline": "未连接",
    "agent.elsewhere": "助手在另一个标签页运行",
    "agent.ready": "已连接，{n} 个能力可用",
    "agent.thinking": "正在回答…",
    "agent.clear": "清空",
    "agent.stop": "停止",
    "agent.cleared": "对话已清空",
    "agent.cancelled": "这一轮被取消了",
    "agent.failed": "这一轮失败了",
    "agent.empty": "这一轮没有文字输出",
    "agent.confirm.ok": "确认",
    "agent.close": "关闭",

    // duration.js 的 formatDuration 也走这一份 t()：缺了这四键，用时会被念成 "dur.s"。
    "dur.under": "不到 1 秒",
    "dur.s": "{n} 秒",
    "dur.ms": "{m} 分 {s} 秒",
    "dur.hm": "{h} 小时 {m} 分",

    // —— 公理的人读骨架（与 app.js 的 DICT 同词；describeAxiom 从这一份取词）——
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
  },
  en: {
    "og.brand": "Agent panel",
    "og.title": "Ontology map",
    "og.back": "Back to panel",
    "og.loading": "Loading the ontology…",
    "og.missing": "No agent in the address — open this page from the ontology viewer in the panel",
    "og.token": "This panel asks for a token: enter it in the panel, then open this page again",
    "og.failed": "Could not read the ontology: {detail}",
    "og.absent": "This agent declares no ontology source",
    "og.noModel": "Nothing to draw: no declared source was fetched, or parsing failed",
    "og.counts": "{classes} classes · {slots} slots · {enums} enums · {individuals} individuals",
    "og.search": "Filter classes, enums, slots",
    "og.hint": "Click a node for its parents, slots, individuals and axioms; click empty space to clear",
    "og.legend.subclass": "is-a",
    "og.legend.slot": "slot",
    "og.legend.equivalence": "definition",
    "og.legend.disjoint": "disjoint",
    "og.instanceCount": "{n} individuals",
    "og.enumCount": "{n} values",
    "og.moreAttrs": "+{n}",
    "og.parents": "Parents",
    "og.slots": "Slots",
    "og.individuals": "Individuals",
    "og.axioms": "Axioms",
    "og.values": "Values",
    "og.noSlots": "No slots",
    "og.noIndividuals": "No individuals",
    "og.noAxioms": "No axioms mention this class",
    "og.moreIndividuals": "{n} more not listed",
    "og.moreFields": "{n} more fields are not listed",
    "og.moreValues": "({n} more values are not listed)",
    "og.required": "required",
    "og.multivalued": "multi-valued",
    "og.orphanSlots": "Slots with no class: {list}",

    "agent.title": "Ontology assistant",
    "agent.input": "Message to the ontology assistant",
    "agent.placeholder": "Ask about this ontology: classes, slots, individuals, axioms, reasoning",
    "agent.send": "Send",
    "agent.online": "online",
    "agent.offline": "not connected",
    "agent.elsewhere": "The assistant is running in another tab",
    "agent.ready": "connected, {n} capabilities available",
    "agent.thinking": "Answering…",
    "agent.clear": "Clear",
    "agent.stop": "Stop",
    "agent.cleared": "Conversation cleared",
    "agent.cancelled": "The turn was cancelled",
    "agent.failed": "The turn failed",
    "agent.empty": "The turn produced no text",
    "agent.confirm.ok": "Confirm",
    "agent.close": "Close",

    "dur.under": "under 1s",
    "dur.s": "{n}s",
    "dur.ms": "{m}m {s}s",
    "dur.hm": "{h}h {m}m",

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
  },
};

//: 一条个体最多画多少字段、每个字段最多画多少个值（与 app.js 的 ONTOLOGY_FIELD_LIMIT /
//: ONTOLOGY_FIELD_VALUE_LIMIT 同一把尺子）：JSON-LD 的数组 / @list 会全摊进 values，
//: 不设上限，点一张有几十条实例的类就能把页面冻住。
const OG_FIELD_LIMIT = 20;
const OG_FIELD_VALUE_LIMIT = 5;

const ARROW_MARKERS =
  '<marker id="og-arrow-subclass" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto" markerUnits="userSpaceOnUse" class="og-arrow og-arrow-subclass"><path d="M0,0 L10,5 L0,10 z"/></marker>' +
  '<marker id="og-arrow-slot" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto" markerUnits="userSpaceOnUse" class="og-arrow og-arrow-slot"><path d="M0,0 L10,5 L0,10 z"/></marker>';

function detectLang() {
  try {
    const stored = localStorage.getItem("oacp.lang");
    if (stored === "zh" || stored === "en") return stored;
  } catch {
    /* private mode: fall through to the navigator */
  }
  return (navigator.language || "").toLowerCase().startsWith("en") ? "en" : "zh";
}

/** 页面的翻译函数：缺键原样吐键名（显眼地坏），`{name}` 按下表填。 */
function makeT(lang) {
  const dict = TEXT[lang] || TEXT.zh;
  return (key, vars) => {
    const template = Object.prototype.hasOwnProperty.call(dict, key) ? dict[key] : (TEXT.zh[key] ?? key);
    if (!vars) return template;
    return template.replace(/\{(\w+)\}/g, (whole, name) =>
      Object.prototype.hasOwnProperty.call(vars, name) ? String(vars[name]) : whole,
    );
  };
}

/** 把 /ontology 接口给的模型收成这一页要的样子（数组、计数都有默认值）。 */
export function normalizeModel(raw) {
  const model = raw && typeof raw === "object" ? raw : {};
  const counts = model.counts && typeof model.counts === "object" ? model.counts : {};
  const classes = Array.isArray(model.classes) ? model.classes : [];
  const slots = Array.isArray(model.slots) ? model.slots : [];
  const enums = Array.isArray(model.enums) ? model.enums : [];
  const individuals = Array.isArray(model.individuals) ? model.individuals : [];
  return {
    title: model.title || "",
    description: model.description || "",
    classes,
    slots,
    enums,
    individuals,
    axioms: model.axioms && typeof model.axioms === "object" ? model.axioms : {},
    counts: {
      classes: counts.classes ?? classes.length,
      slots: counts.slots ?? slots.length,
      enums: counts.enums ?? enums.length,
      individuals: counts.individuals ?? individuals.length,
    },
  };
}

/** 这台浏览器存的面板口令（与 app.js 的 TOKEN_KEY 同一个键）。 */
function panelToken() {
  try {
    return localStorage.getItem("oacp.token") || "";
  } catch {
    /* storage blocked: send no token, the server will say if it needs one */
    return "";
  }
}

/**
 * 一次面板 API 调用：口令头、401 的稳定 code、错误里的 detail 都按 app.js 的
 * `panelFetch` 来 —— 助手的工具与页面自己取数是同一条路，不会一边说「口令要重输」
 * 另一边说 HTTP 401。
 */
async function api(path, options = {}, lang = "zh") {
  const headers = {
    "accept-language": lang === "zh" ? "zh-CN,zh;q=0.9" : "en",
    ...(options.headers || {}),
  };
  const token = panelToken();
  if (token) headers["x-panel-token"] = token;
  const init = { ...options, headers };
  if (options.body !== undefined && typeof options.body !== "string") {
    init.body = JSON.stringify(options.body);
    headers["content-type"] = "application/json";
  }
  const response = await fetch(path, init);
  if (response.status === 401) {
    const error = new Error("panel token required");
    error.code = "panel_token_required";
    throw error;
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const detail = payload && (payload.detail || payload.message);
    const error = new Error(
      typeof detail === "string" && detail ? detail : `HTTP ${response.status}`,
    );
    error.code = payload && payload.code;
    throw error;
  }
  if (response.status === 204) return null;
  return response.json();
}

async function fetchOntology(agentId, lang) {
  return api(`/api/panel/agents/${encodeURIComponent(agentId)}/ontology`, {}, lang);
}

/**
 * 把页面接起来。
 *
 * 拆成 `boot()` 而不是模块顶层执行：`modules.test.mjs` 会在没有 document 的进程里
 * 导入每一个模块，导入时不能碰 DOM。
 */
export async function boot() {
  applyStoredTheme();
  const lang = detectLang();
  const t = makeT(lang);
  document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
  document.title = `${t("og.title")} · ${t("og.brand")}`;
  const byId = (id) => document.getElementById(id);
  const titleEl = byId("title");
  if (titleEl) titleEl.textContent = t("og.title");
  const brandEl = document.querySelector(".brand");
  if (brandEl) brandEl.textContent = t("og.brand");
  const backEl = document.querySelector("[data-back]");
  if (backEl) backEl.textContent = t("og.back");
  const setText = (id, text) => {
    const node = byId(id);
    if (node) node.textContent = text;
  };
  setText("agent-title", t("agent.title"));
  setText("agent-send", t("agent.send"));
  setText("agent-clear", t("agent.clear"));
  setText("agent-stop", t("agent.stop"));
  const agentInput = byId("agent-input");
  if (agentInput) {
    agentInput.placeholder = t("agent.placeholder");
    agentInput.setAttribute("aria-label", t("agent.input"));
  }

  const notice = byId("notice");
  const showNotice = (message, kind = "warn") => {
    if (!notice) return;
    notice.hidden = false;
    notice.dataset.kind = kind;
    notice.textContent = message;
  };
  const hideNotice = () => {
    if (notice) notice.hidden = true;
  };
  // 助手的 toast 走同一条反馈条：这一页没有 toast 根节点，而「对话已清空」之类的
  // 短提示仍要说出口。几秒后自己收回去，不占着图底下的位置。
  let toastTimer = 0;
  const toast = (message, kind = "warn") => {
    const level = { error: "error", ok: "info" }[kind] || "warn";
    showNotice(message, level);
    clearTimeout(toastTimer);
    toastTimer = setTimeout(hideNotice, 4000);
  };

  const params = new URLSearchParams(location.search);
  const agentId = (params.get(ONTOLOGY_AGENT_PARAM) || "").trim();
  if (!agentId) {
    showNotice(t("og.missing"));
    return;
  }

  showNotice(t("og.loading"), "info");
  let data;
  try {
    data = await fetchOntology(agentId, lang);
  } catch (error) {
    if (error && error.code === "panel_token_required") showNotice(t("og.token"));
    else showNotice(t("og.failed", { detail: (error && error.message) || String(error) }));
    return;
  }
  hideNotice();
  if (!data || data.state !== "declared") {
    showNotice(t("og.absent"));
    return;
  }
  if (!data.model) {
    showNotice(t("og.noModel"));
    return;
  }
  const model = normalizeModel(data.model);
  const graph = buildOntologyGraph(model);
  if (!graph.nodes.length) {
    showNotice(t("og.noModel"));
    return;
  }
  const rendered = render({ model, graph, t });
  if (rendered) {
    await startAssistant({ agentId, model, t, lang, graph: rendered.graph, toast });
  }
}

/**
 * 这一页的专属助手（本体助手）：同一套抽屉（AgentClient + tablock + 转录），
 * 但换一份声明（catalog 里 `page: "ontology"` 那 8 条）、一份指令、一把锁、一份转录。
 * 连不上（没配 aaas / 面板不可达）就什么都不显示 —— 没有这一块，页面照旧。
 */
async function startAssistant({ agentId, model, t, lang, graph, toast }) {
  let panel = null;
  try {
    // 懒加载：助手的模块里有语法错或 import 失败时，不该把整张图也拖下去。
    const [{ createAgentPanel }, { ONTOLOGY_INSTRUCTIONS }] = await Promise.all([
      import("./agent/panel.js"),
      import("./agent/catalog.js"),
    ]);
    const host = {
      api: (path, options) => api(path, options, lang),
      t,
      toast,
      lang: () => lang,
      panelToken,
      // 图接缝：catalog 的 graph_state / graph_select / graph_search / graph_edges 打到这里。
      graph,
      state: {},
    };
    const title = model && model.title ? `（${model.title}）` : "";
    panel = createAgentPanel({
      host,
      scope: {
        page: "ontology",
        agentId,
        instructions: `${ONTOLOGY_INSTRUCTIONS}\n\n这一页对应的智能体：${agentId}${title}。`,
        // 转录与锁都按 agentId 分开：两个不同本体的图页各聊各的；同一个本体多开时
        // 仍然只有一个连接（与面板页那把锁也是分开的，两页可以同时用）。
        logKey: `oacp.ontology.agent.log.${agentId}`,
        lock: {
          ownerKey: `oacp.ontology.agent.owner.${agentId}`,
          channelName: "oacp.ontology.agent",
        },
        // 连上（或另一个标签页握着锁）才把这一列放出来 —— 与面板页同一个回答：
        // 连不上就当这个功能不存在，而不是留一个永远「未连接」的空列。
        onStatus: (state) => {
          const box = document.getElementById("ontology-agent");
          if (box && (state === "online" || state === "elsewhere")) box.hidden = false;
        },
      },
    });
    panel.bind();
  } catch (error) {
    console.warn("ontology assistant unavailable", error);
    return;
  }
  try {
    await panel.boot();
  } catch (error) {
    // 连不上就什么都不显示 —— 图已经画好了，别把这一块的不在场变成整页的错。
    console.warn("ontology assistant unavailable", error);
  }
}

function render({ model, graph, t }) {
  const byId = (id) => document.getElementById(id);
  const sub = byId("sub");
  const counts = byId("counts");
  const search = byId("og-search");
  const toggles = byId("toggles");
  const orphans = byId("orphans");
  const stage = byId("stage");
  const canvas = byId("canvas");
  const nodesLayer = byId("nodes");
  const detail = byId("detail");

  // 与 buildOntologyGraph 同一条判据：没有 id 的条目跳过、同 id 先到先得
  // （图的卡片与这一层的详情于是永远是同一个条目）。
  const indexOf = (list) => {
    const map = new Map();
    for (const item of list) {
      if (item && item.id && !map.has(item.id)) map.set(item.id, item);
    }
    return map;
  };
  const classById = indexOf(model.classes);
  const slotById = indexOf(model.slots);
  const individualById = indexOf(model.individuals);
  const enumById = indexOf(model.enums);

  const state = {
    t,
    model,
    graph,
    classById,
    slotById,
    individualById,
    enumById,
    lookups: { classById, slotById, individualById },
    axiomItems: ontologyAxioms(model),
    hiddenKinds: new Set(["disjoint"]),
    selected: "",
    query: "",
    sizes: new Map(),
    cards: new Map(),
    nodesByKey: new Map(),
    layout: null,
    maxWidth: 0,
  };

  if (sub) sub.textContent = [model.title, model.description].filter(Boolean).join(" — ");
  if (counts) counts.textContent = t("og.counts", model.counts);
  if (search) {
    search.placeholder = t("og.search");
    search.setAttribute("aria-label", t("og.search"));
  }
  if (orphans) {
    if (graph.orphanSlots.length) {
      orphans.hidden = false;
      orphans.textContent = t("og.orphanSlots", {
        list: graph.orphanSlots
          .map((slot) => slot.label || slot.id)
          .join(t("ontology.axiom.listSep")),
      });
    } else {
      orphans.hidden = true;
    }
  }

  // 画布与节点层是这一页的骨架（pages/ontology.html 里一定在）；缺了就没什么可画。
  if (!stage || !canvas || !nodesLayer) return;
  nodesLayer.innerHTML = "";
  for (const node of graph.nodes) {
    const card = document.createElement("div");
    card.className = `og-node og-${node.kind}`;
    card.dataset.key = node.key;
    card.setAttribute("role", "button");
    card.setAttribute("tabindex", "0");
    card.setAttribute("aria-label", `${node.label} (${node.id})`);
    card.innerHTML = cardInnerHtml(node, state);
    nodesLayer.appendChild(card);
    state.cards.set(node.key, card);
    // 测量要在排布之前：卡片是流式内容，真实宽高由内容决定（长 label 会换行）
  }
  for (const node of graph.nodes) {
    const card = state.cards.get(node.key);
    if (card) state.sizes.set(node.key, { w: card.offsetWidth, h: card.offsetHeight });
  }

  buildToggles(state, toggles);

  const applyLayout = (width) => {
    state.maxWidth = width;
    const layout = layoutOntologyGraph(graph, { sizes: state.sizes, maxWidth: width });
    state.layout = layout;
    state.nodesByKey = new Map(layout.nodes.map((node) => [node.key, node]));
    canvas.style.width = `${layout.width}px`;
    canvas.style.height = `${layout.height}px`;
    for (const spot of layout.nodes) {
      const card = state.cards.get(spot.key);
      if (!card) continue;
      card.style.left = `${spot.x - spot.w / 2}px`;
      card.style.top = `${spot.y - spot.h / 2}px`;
    }
    applyHighlight(state);
  };

  const currentWidth = () => Math.max(560, stage.clientWidth - 4);
  applyLayout(currentWidth());

  let resizeTimer = 0;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      const width = currentWidth();
      if (Math.abs(width - state.maxWidth) > 60) applyLayout(width);
    }, 120);
  });

  nodesLayer.addEventListener("click", (event) => {
      const card = event.target.closest(".og-node");
      if (!card) return;
      const key = card.dataset.key;
    selectNode(state, state.selected === key ? "" : key);
  });
  nodesLayer.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    const card = event.target.closest(".og-node");
    if (!card) return;
    event.preventDefault();
    const key = card.dataset.key;
    selectNode(state, state.selected === key ? "" : key);
  });
  canvas.addEventListener("click", (event) => {
    if (event.target === canvas) selectNode(state, "");
  });
  if (detail) {
    detail.addEventListener("click", (event) => {
      const chip = event.target.closest("[data-key]");
      if (!chip) return;
      const key = chip.dataset.key;
      selectNode(state, key);
      const card = state.cards.get(key);
      if (card && typeof card.scrollIntoView === "function") {
        card.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
    });
  }
  if (search) {
    search.addEventListener("input", () => {
      state.query = search.value;
      applyHighlight(state);
    });
  }
  paintDetail(state);

  // 本体助手的图接缝（catalog 的 graph_* 能力打到这里）。判据仍在这一层：模型与
  // 人点的是同一张卡片、同一个搜索框、同一排勾选框。
  const graphSeam = createGraphSeam({
    view: {
      get selected() {
        return state.selected;
      },
      get query() {
        return state.query;
      },
      set query(value) {
        state.query = value;
      },
      hiddenKinds: state.hiddenKinds,
      nodes: state.graph.nodes,
      edges: state.graph.edges,
    },
    selectNode: (key) => selectNode(state, key),
    scrollToCard: (key) => {
      const card = state.cards.get(key);
      if (card && typeof card.scrollIntoView === "function") {
        card.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
    },
    writeSearch: (text) => {
      if (search) search.value = text;
    },
    syncToggle: (kind, visible) => {
      const input = toggles ? toggles.querySelector(`input[data-kind="${kind}"]`) : null;
      if (input) input.checked = visible;
    },
    highlight: () => applyHighlight(state),
  });
  return { graph: graphSeam };
}

/**
 * 图接缝的判据层（不碰 DOM）：把「选中 / 搜索 / 连线开关」这三条规则从页面里提出来，
 * 于是它们能在 node 里单测 —— 替身不会和真实实现分叉。
 *
 * `view` 是页面的那份状态视图：`{ selected, query, hiddenKinds: Set, nodes, edges }`；
 * 五个回调负责真正碰 DOM（选中 / 滚动 / 写搜索框 / 同步勾选框 / 重画高亮）。
 */
export function createGraphSeam({
  view,
  selectNode: pick,
  scrollToCard,
  writeSearch,
  syncToggle,
  highlight,
}) {
  const seam = {
    state() {
      const node = view.selected ? view.nodes.find((item) => item.key === view.selected) : null;
      return {
        nodes: view.nodes.length,
        edges: view.edges.length,
        selected: node ? { kind: node.kind, id: node.id, label: node.label } : null,
        query: view.query,
        hiddenKinds: EDGE_KINDS.filter((kind) => view.hiddenKinds.has(kind)),
        visibleKinds: EDGE_KINDS.filter((kind) => !view.hiddenKinds.has(kind)),
      };
    },
    select(kind, id) {
      const key = nodeKey(kind, id);
      const node = view.nodes.find((item) => item.key === key);
      if (!node) throw new Error(`no ${kind} named ${id} in this graph`);
      pick(key);
      scrollToCard(key);
      return { kind: node.kind, id: node.id, label: node.label };
    },
    search(text) {
      view.query = String(text || "");
      writeSearch(view.query);
      highlight();
      return view.query;
    },
    edges(kind, visible) {
      if (!EDGE_KINDS.includes(kind)) throw new Error(`unknown edge kind: ${kind}`);
      if (visible) view.hiddenKinds.delete(kind);
      else view.hiddenKinds.add(kind);
      syncToggle(kind, Boolean(visible));
      highlight();
      return seam.state();
    },
  };
  return seam;
}

function selectNode(state, key) {
  state.selected = key || "";
  paintDetail(state);
  applyHighlight(state);
}

/** 选中 / 搜索造成的明暗变化：节点卡片换 class，连线整层重画（边少，便宜）。 */
function applyHighlight(state) {
  const selected = state.selected;
  const needle = state.query.trim().toLowerCase();
  const neighbors = new Set();
  if (selected) {
    for (const edge of state.graph.edges) {
      if (state.hiddenKinds.has(edge.kind)) continue;
      if (edge.from === selected) neighbors.add(edge.to);
      if (edge.to === selected) neighbors.add(edge.from);
    }
  }
  const matched = new Set();
  if (needle) {
    for (const node of state.graph.nodes) {
      if (nodeSearchText(state, node).includes(needle)) matched.add(node.key);
    }
  }
  for (const [key, card] of state.cards) {
    const near = !selected || key === selected || neighbors.has(key);
    const hit = !needle || matched.has(key);
    card.classList.toggle("og-selected", Boolean(selected) && key === selected);
    card.classList.toggle("og-neighbor", Boolean(selected) && key !== selected && neighbors.has(key));
    card.classList.toggle("og-hit", Boolean(needle) && matched.has(key));
    card.classList.toggle("og-dim", (Boolean(selected) || Boolean(needle)) && !(near && hit));
  }
  drawEdges(state, { selected, needle, matched });
}

function drawEdges(state, marks) {
  const svg = document.getElementById("edges");
  const layout = state.layout;
  if (!svg || !layout) return;
  svg.setAttribute("width", layout.width);
  svg.setAttribute("height", layout.height);
  svg.setAttribute("viewBox", `0 0 ${layout.width} ${layout.height}`);
  const parts = [];
  for (const edge of layout.edges) {
    if (state.hiddenKinds.has(edge.kind)) continue;
    const from = state.nodesByKey.get(edge.from);
    const to = state.nodesByKey.get(edge.to);
    const geo = edgeGeometry(from, to);
    if (!geo) continue;
    const labels = edge.labels.join(" · ");
    let active = true;
    if (marks.selected) active = edge.from === marks.selected || edge.to === marks.selected;
    if (active && marks.needle) {
      const hitLabel = labels.toLowerCase().includes(marks.needle);
      const hitEnd = marks.matched.has(edge.from) || marks.matched.has(edge.to);
      active = hitLabel || hitEnd;
    }
    const classes = ["og-edge", `og-edge-${edge.kind}`];
    if (!active) classes.push("og-edge-dim");
    let marker = "";
    if (edge.kind === "subclass") marker = "og-arrow-subclass";
    else if (edge.kind === "slot") marker = "og-arrow-slot";
    const arrow = marker ? ` marker-end="url(#${marker})"` : "";
    const label = labels
      ? `<text class="og-edge-label" x="${round(geo.mx)}" y="${round(geo.my)}">${esc(labels)}</text>`
      : "";
    parts.push(
      `<g class="${classes.join(" ")}" data-from="${esc(edge.from)}" data-to="${esc(edge.to)}">` +
        `<path d="M ${round(geo.x1)} ${round(geo.y1)} L ${round(geo.x2)} ${round(geo.y2)}"${arrow}/>` +
        label +
        `</g>`,
    );
  }
  svg.innerHTML = `<defs>${ARROW_MARKERS}</defs>${parts.join("")}`;
}

function buildToggles(state, container) {
  if (!container) return;
  const present = new Set(state.graph.edges.map((edge) => edge.kind));
  const kinds = EDGE_KINDS.filter((kind) => present.has(kind));
  container.innerHTML = kinds
    .map((kind) => {
      const checked = state.hiddenKinds.has(kind) ? "" : " checked";
      return (
        `<label class="og-toggle"><input type="checkbox" data-kind="${kind}"${checked} />` +
        `<svg class="og-swatch og-swatch-${kind}" viewBox="0 0 26 8" aria-hidden="true"><line x1="1" y1="4" x2="25" y2="4"/></svg>` +
        `<span>${esc(state.t(`og.legend.${kind}`))}</span></label>`
      );
    })
    .join("");
  for (const input of container.querySelectorAll("input[data-kind]")) {
    input.addEventListener("change", () => {
      const kind = input.dataset.kind;
      if (input.checked) state.hiddenKinds.delete(kind);
      else state.hiddenKinds.add(kind);
      applyHighlight(state);
    });
  }
}

/* --------------------------------------------------------------- 卡片与详情 */

function cardInnerHtml(node, state) {
  const t = state.t;
  const label =
    node.label && node.label !== node.id
      ? `<span class="og-node-label">${esc(node.label)}</span>`
      : "";
  const id = `<span class="og-node-id">${esc(node.id)}</span>`;
  const attributes = node.attributes || [];
  const slots = attributes.slice(0, 8);
  const attrs = slots
    .map((attr) => {
      const name = attr.label && attr.label !== attr.id ? attr.label : attr.id;
      const range = attr.range
        ? `<span class="og-attr-arrow"> → </span><span class="og-attr-range">${esc(attr.range)}</span>`
        : "";
      return `<span class="og-attr" title="${esc(attr.id)}"><span class="og-attr-name">${esc(name)}</span>${range}</span>`;
    })
    .join("");
  const moreAttrs =
    attributes.length > slots.length
      ? `<span class="og-attr og-attr-more">${esc(t("og.moreAttrs", { n: attributes.length - slots.length }))}</span>`
      : "";
  let count = "";
  if (node.kind === "enum") {
    if (node.values.length) {
      count = `<span class="og-node-count">${esc(t("og.enumCount", { n: node.values.length }))}</span>`;
    }
  } else if (node.individualCount) {
    count = `<span class="og-node-count">${esc(t("og.instanceCount", { n: node.individualCount }))}</span>`;
  }
  return (
    `<span class="og-node-title">${label}${id}</span>` +
    (attrs ? `<span class="og-node-attrs">${attrs}${moreAttrs}</span>` : "") +
    count
  );
}

function chipHtml(state, kind, id) {
  const entry = kind === "enum" ? state.enumById.get(id) : state.classById.get(id);
  const label = entry && entry.label;
  const text = label && label !== id ? `${label} (${id})` : id;
  return `<button type="button" class="og-chip" data-key="${esc(nodeKey(kind, id))}">${esc(text)}</button>`;
}

function rangeChipHtml(state, range) {
  if (state.classById.has(range)) return chipHtml(state, "class", range);
  if (state.enumById.has(range)) return chipHtml(state, "enum", range);
  return `<span class="og-type">${esc(range)}</span>`;
}

function slotRowHtml(state, slotId) {
  const t = state.t;
  const slot = state.slotById.get(slotId);
  const label =
    slot && slot.label && slot.label !== slotId
      ? ` <span class="og-slot-label">${esc(slot.label)}</span>`
      : "";
  const range = slot ? String(slot.range || "") : "";
  const rangeHtml = range
    ? ` <span class="og-slot-arrow">→</span> ${rangeChipHtml(state, range)}`
    : "";
  const flags = [];
  if (slot && slot.required === true) flags.push(t("og.required"));
  if (slot && slot.multivalued === true) flags.push(t("og.multivalued"));
  const flagHtml = flags.length ? ` <span class="og-flag">${esc(flags.join(" · "))}</span>` : "";
  const desc =
    slot && slot.description
      ? `<div class="og-slot-desc muted">${esc(slot.description)}</div>`
      : "";
  return `<li class="og-slot-row"><div><code>${esc(slotId)}</code>${label}${rangeHtml}${flagHtml}</div>${desc}</li>`;
}

function individualListHtml(state, node) {
  const t = state.t;
  const limit = 50;
  const shown = node.individuals.slice(0, limit);
  const rows = shown
    .map((id) => {
      const item = state.individualById.get(id);
      if (!item) return `<li><code>${esc(id)}</code></li>`;
      const allFields = item.fields || [];
      const shownFields = allFields.slice(0, OG_FIELD_LIMIT);
      const fieldRows = shownFields.map((field) => {
        const slot = state.slotById.get(field.slot);
        const name =
          slot && slot.label && slot.label !== field.slot
            ? `${slot.label} (${field.slot})`
            : field.slot;
        const allValues = field.values || [];
        const shownValues = allValues.slice(0, OG_FIELD_VALUE_LIMIT);
        const values = shownValues
          .map((value) => shorten(String(value ?? ""), 160))
          .join(" · ");
        const moreValues =
          allValues.length > shownValues.length
            ? ` <span class="muted">${esc(
                state.t("og.moreValues", { n: allValues.length - shownValues.length }),
              )}</span>`
            : "";
        return `<div class="og-ind-field"><span class="muted">${esc(name)}</span> <span>${esc(values || "—")}</span>${moreValues}</div>`;
      });
      const moreFields =
        allFields.length > shownFields.length
          ? `<div class="og-ind-field muted">${esc(
              state.t("og.moreFields", { n: allFields.length - shownFields.length }),
            )}</div>`
          : "";
      const fields = fieldRows.join("") + moreFields;
      const label = item.label && item.label !== id ? `<span>${esc(item.label)}</span> ` : "";
      return `<li><details class="og-ind"><summary>${label}<code>${esc(id)}</code></summary>${fields || `<div class="og-ind-field muted">—</div>`}</details></li>`;
    })
    .join("");
  const more =
    node.individuals.length > shown.length
      ? `<p class="muted small">${esc(t("og.moreIndividuals", { n: node.individuals.length - shown.length }))}</p>`
      : "";
  return `<ul class="og-ind-list">${rows}</ul>${more}`;
}

//: 公理条目里不是「引用」的键：类别、类表达式的算子、restriction 的种类。
//: 它们装的是 OWL 关键词（"restriction" / "class" / "someValuesFrom"…），不是被引用的 id。
const AXIOM_META_KEYS = new Set(["category", "op", "kind"]);

/**
 * 一条公理引用到的所有字符串（类 / 槽位 / 个体 id）。
 *
 * 只认「值」不认「键」：类 id 恰好叫 `value` / `id` 时，拿 JSON 串做子串匹配会把
 * 一堆无关公理认成它的。这里递归收集字符串叶子，跳过 AXIOM_META_KEYS。
 *
 * @param {object} item 一条摊平后的公理（带 `category`）
 * @param {Set<string>} [out] 累加器
 * @returns {Set<string>} 引用到的字符串
 */
export function axiomRefs(item, out = new Set()) {
  if (item === null || item === undefined) return out;
  if (typeof item === "string") {
    out.add(item);
    return out;
  }
  if (Array.isArray(item)) {
    for (const part of item) axiomRefs(part, out);
    return out;
  }
  if (typeof item === "object") {
    for (const [key, value] of Object.entries(item)) {
      if (AXIOM_META_KEYS.has(key)) continue;
      axiomRefs(value, out);
    }
  }
  return out;
}

function classAxiomsHtml(state, node) {
  const items = state.axiomItems.filter((item) => axiomRefs(item).has(node.id));
  if (!items.length) return `<p class="muted small">${esc(state.t("og.noAxioms"))}</p>`;
  return axiomGroups(items)
    .map((group) => {
      const category = state.t(`ontology.axiom.category.${group.category || "other"}`);
      const lines = group.entries
        .map((entry) => `<li>${esc(describeAxiomEntry(entry, state.lookups, state.t))}</li>`)
        .join("");
      return `<div class="og-axiom-group"><h5>${esc(category)}</h5><ul class="og-axioms">${lines}</ul></div>`;
    })
    .join("");
}

function classDetailHtml(state, node) {
  const t = state.t;
  const parts = [
    `<div class="og-detail-head"><h3>${esc(node.label)}</h3> <code>${esc(node.id)}</code></div>`,
  ];
  if (node.description) parts.push(`<p class="og-detail-desc">${esc(node.description)}</p>`);
  if (node.parents.length) {
    parts.push(
      `<section class="og-detail-section"><h4>${esc(t("og.parents"))}</h4>` +
        `<div class="og-chips">${node.parents.map((id) => chipHtml(state, "class", id)).join("")}</div></section>`,
    );
  }
  const slots = node.slots.length
    ? `<ul class="og-slot-list">${node.slots.map((id) => slotRowHtml(state, id)).join("")}</ul>`
    : `<p class="muted small">${esc(t("og.noSlots"))}</p>`;
  parts.push(
    `<section class="og-detail-section"><h4>${esc(t("og.slots"))} (${node.slots.length})</h4>${slots}</section>`,
  );
  const people = node.individuals.length
    ? individualListHtml(state, node)
    : `<p class="muted small">${esc(t("og.noIndividuals"))}</p>`;
  parts.push(
    `<section class="og-detail-section"><h4>${esc(t("og.individuals"))} (${node.individuals.length})</h4>${people}</section>`,
  );
  parts.push(
    `<section class="og-detail-section"><h4>${esc(t("og.axioms"))}</h4>${classAxiomsHtml(state, node)}</section>`,
  );
  return parts.join("");
}

function enumDetailHtml(state, node) {
  const t = state.t;
  const parts = [
    `<div class="og-detail-head"><h3>${esc(node.label)}</h3> <code>${esc(node.id)}</code></div>`,
  ];
  if (node.description) parts.push(`<p class="og-detail-desc">${esc(node.description)}</p>`);
  const values = node.values.length
    ? `<div class="og-values">${node.values.map((value) => `<code>${esc(value)}</code>`).join(" ")}</div>`
    : `<p class="muted small">—</p>`;
  parts.push(
    `<section class="og-detail-section"><h4>${esc(t("og.values"))} (${node.values.length})</h4>${values}</section>`,
  );
  return parts.join("");
}

function paintDetail(state) {
  const detail = document.getElementById("detail");
  if (!detail) return;
  const node = state.selected
    ? state.graph.nodes.find((item) => item.key === state.selected)
    : null;
  if (!node) {
    detail.innerHTML = `<p class="muted small">${esc(state.t("og.hint"))}</p>`;
    return;
  }
  detail.innerHTML =
    node.kind === "enum" ? enumDetailHtml(state, node) : classDetailHtml(state, node);
}

function nodeSearchText(state, node) {
  const parts = [node.id, node.label, node.description];
  for (const attr of node.attributes || []) parts.push(attr.id, attr.label, attr.range);
  for (const value of node.values || []) parts.push(value);
  for (const slotId of node.slots || []) {
    const slot = state.slotById.get(slotId);
    parts.push(slotId, slot && slot.label, slot && slot.description);
  }
  return parts.filter(Boolean).join(" ").toLowerCase();
}

function shorten(text, max) {
  const value = String(text ?? "");
  if (value.length <= max) return value;
  let head = value.slice(0, max);
  // 别把代理对切成两半（emoji 之类的字符会留下一个替换符）
  const last = head.charCodeAt(head.length - 1);
  if (last >= 0xd800 && last <= 0xdbff) head = head.slice(0, -1);
  return `${head}…`;
}

function round(value) {
  return Math.round(value * 10) / 10;
}
