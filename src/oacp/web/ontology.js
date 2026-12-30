/* 本体模型的过滤判据 —— 查看器的搜索框与内置助手共用这一份。
 *
 * 为什么单独一个模块：`panel_get_agent_ontology` 与面板查看器对同一个 `q` 必须
 * 给出同一个答案。两处各写一份，迟早分叉成「页面上搜到了、工具说没有」——
 * 而两边都是模型拿来作答的依据。它不碰 DOM，能在 node 里直接测。
 */

/* ---------------------------------------------------------------- 可视化页地址 */

/** 可视化页的路径与查询参数名 —— 查看器的链接与页面自己都从这里取，不写两遍。 */
export const ONTOLOGY_GRAPH_PATH = "/ontology";
export const ONTOLOGY_AGENT_PARAM = "agent";

/** 某个智能体本体可视化页的地址（查看器里新标签页打开的链接用它）。 */
export function ontologyGraphUrl(agentId) {
  return `${ONTOLOGY_GRAPH_PATH}?${ONTOLOGY_AGENT_PARAM}=${encodeURIComponent(String(agentId ?? ""))}`;
}

/** 一个条目的若干字段里有没有这个词（不区分大小写；空查询匹配全部）。 */
function hit(needle, ...fields) {
  return !needle || fields.some((value) => String(value || "").toLowerCase().includes(needle));
}

/** 一个 id → 匹配用的词（id / label / description；表里查不到就只有 id 本身）。 */
function termsById(byId, id) {
  const entry = byId.get(id);
  return [id, entry && entry.label, entry && entry.description];
}

//: 个体字段值的小写化缓存（按个体对象）。值可能是整段正文（一条记忆的 content），
//: 而过滤每击键跑一次 —— 同一个 model 只换 q 时不该把整份实例图重新小写一遍。
const lowerValuesCache = new WeakMap();

function lowerFieldValues(item) {
  const key = item && typeof item === "object" ? item : null;
  let values = key ? lowerValuesCache.get(key) : undefined;
  if (!values) {
    values = ((item && item.fields) || []).flatMap((field) =>
      (field.values || []).map((value) => String(value ?? "").toLowerCase()),
    );
    if (key) lowerValuesCache.set(key, values);
  }
  return values;
}

/** 一个类表达式的读法：命名类写名字，其它写 `op(...)`。 */
export function expressionText(part) {
  if (!part || typeof part !== "object") return String(part ?? "");
  const op = String(part.op || "?");
  const of = (part.of || []).map((item) => expressionText(item));
  if (op === "class") return of.join("");
  if (op === "restriction") {
    const count = part.value === null || part.value === undefined ? "" : ` ${part.value}`;
    const filler = part.filler ? ` ${expressionText(part.filler)}` : "";
    return `restriction(${part.onProperty || "?"} ${part.kind || "?"}${count}${filler})`;
  }
  return `${op}(${of.join(", ")})`;
}

/** 一条公理的读法（查看器公理区与助手同一套词）。 */
export function formatAxiom(item) {
  const category = String((item && item.category) || "");
  const value = item && item.value;
  const list = Array.isArray(value) ? value.map((part) => String(part)).join(", ") : "";
  if (category === "restriction") {
    const scope = item.onClass ? `${item.onClass}.` : "";
    const count = item.value === null || item.value === undefined ? "" : ` ${item.value}`;
    const filler = item.filler ? ` ${expressionText(item.filler)}` : "";
    return `restriction ${scope}${item.onProperty} ${item.kind || "?"}${count}${filler}`;
  }
  if (category === "equivalence") {
    return `equivalence ${item.left} == ${expressionText(item.right)}`;
  }
  if (category === "disjoint") return `disjoint ${list}`;
  if (category === "classExpression") {
    return `${item.id} ${item.op || "?"}(${(item.of || []).map((part) => expressionText(part)).join(", ")})`;
  }
  if (category === "property") {
    if (item.axiom === "chains") {
      const chain = Array.isArray(value && value.chain) ? value.chain.join(" + ") : "";
      return `property chain ${(value && value.property) || "?"} <- ${chain}`;
    }
    if (item.axiom === "characteristics") {
      return `property ${(value && value.property) || "?"} ${(value && value.kind) || "?"}`;
    }
    return `property ${item.axiom || "?"} ${Array.isArray(value) ? list : JSON.stringify(value)}`;
  }
  if (category === "individual") {
    return `individual ${item.axiom || "?"} ${Array.isArray(value) ? list : JSON.stringify(value)}`;
  }
  if (category === "import") {
    return `import ${item.iri} ${item.status || "?"}${item.detail ? ` (${item.detail})` : ""}`;
  }
  return `${category || "axiom"} ${JSON.stringify(item)}`;
}

/* ---------------------------------------------------------------- 公理的人读骨架 */

//: 没有传翻译函数时的兜底：把键名原样吐出来。调用方（app.js）必须传 `t`，
//: 这只是防呆 —— 让它显眼地坏，而不是悄悄印出一句假装翻译过的话。
const keyOnly = (key) => String(key);

/** 一张 id 表里查一个名字：label 与 id 不同时两个都写（写 label 就带上 id，不然对不上号）。 */
function labelOf(byId, id) {
  const name = String(id ?? "");
  if (!name) return "";
  const entry = byId && typeof byId.get === "function" ? byId.get(name) : null;
  const label = entry && entry.label ? String(entry.label) : "";
  return label && label !== name ? `${label} (${name})` : name;
}

/**
 * 一个引用（类表达式里的类名 / 个体名）的名字：先查类表，再查个体表。
 *
 * `{op:"class"}` 的成员不总是类：`oneOf` 的成员与 `hasValue` 的取值是个体，
 * 后端 `_expression_of` 把它们写成同一个形状（`{op:"class", of:[个体 id]}`），
 * 只查类表会把个体的 label 丢掉。
 */
function refLabel(lookups, id) {
  const name = String(id ?? "");
  if (!name) return "";
  const get = (table) =>
    table && typeof table.get === "function" ? table.get(name) : null;
  const entry = get(lookups.classById) || get(lookups.individualById);
  const label = entry && entry.label ? String(entry.label) : "";
  return label && label !== name ? `${label} (${name})` : name;
}

/** 一条 restriction 的谓语部分（`hasTier 恰好有 1 个` / `exposes 至少要有一个 Tier`）。 */
function restrictionClause(part, lookups, t) {
  const prop = labelOf(lookups.slotById, part && part.onProperty);
  const kind = String((part && part.kind) || "");
  const fillerText = part && part.filler ? describeExpression(part.filler, lookups, t) : "";
  const count =
    part && part.value !== null && part.value !== undefined ? String(part.value) : "?";
  if (kind === "someValuesFrom") {
    return `${prop} ${t("ontology.axiom.someValuesFrom", { filler: fillerText || "?" })}`;
  }
  if (kind === "allValuesFrom") {
    return `${prop} ${t("ontology.axiom.allValuesFrom", { filler: fillerText || "?" })}`;
  }
  if (kind === "hasValue") {
    return `${prop} ${t("ontology.axiom.hasValue", { value: fillerText || "?" })}`;
  }
  if (kind === "minCardinality" || kind === "maxCardinality" || kind === "cardinality") {
    return `${prop} ${t(`ontology.axiom.${kind}`, {
      n: count,
      filler: fillerText ? ` ${fillerText}` : "",
    })}`;
  }
  // 不认识的 kind：把 OWL 词原样摆出来，不吞掉这一条。
  const rest = part && part.value !== null && part.value !== undefined ? ` ${part.value}` : "";
  return `${prop} ${kind || "?"}${rest}`;
}

/**
 * 一个类表达式的读法（`A 且 B` / `A 或 B` / `非 A` / 约束短语）。
 *
 * 与 `expressionText` 的区别：这是给人读的骨架（名字取 label、连接词取 DICT），
 * `expressionText` 是助手工具与 `<code>` 里保留下来的原词。
 */
export function describeExpression(part, lookups = {}, t = keyOnly) {
  // 具名类的 filler / disjointUnionOf 的成员是裸字符串（parse.py 的 _filler_name）：
  // 名字照样要从表里解析出来，否则人看到的是 id 而不是 label。
  if (!part || typeof part !== "object") return refLabel(lookups, part);
  const op = String(part.op || "");
  if (op === "class") return refLabel(lookups, (part.of || [])[0] ?? "");
  if (op === "restriction") return restrictionClause(part, lookups, t);
  const parts = (part.of || []).map((item) => describeExpression(item, lookups, t));
  const fold = (key) => parts.reduce((acc, item) => (acc ? t(key, { a: acc, b: item }) : item), "");
  if (op === "intersectionOf") return fold("ontology.axiom.and");
  if (op === "unionOf") return fold("ontology.axiom.or");
  if (op === "complementOf") {
    return t("ontology.axiom.not", { a: parts.join(t("ontology.axiom.listSep")) });
  }
  if (op === "oneOf") return t("ontology.axiom.oneOf", { list: parts.join(t("ontology.axiom.listSep")) });
  // 嵌套的互斥并集：保留原词（expressionText），不把它说成普通并集 —— 「互斥」这半意思不能丢。
  if (op === "disjointUnionOf") return expressionText(part);
  return expressionText(part);
}

/** 一条 restriction 的 OWL 原词尾巴（`cardinality 1` / `someValuesFrom Tier`）。 */
function restrictionRaw(item) {
  const parts = [String((item && item.kind) || "?")];
  if (item && item.value !== null && item.value !== undefined) parts.push(String(item.value));
  if (item && item.filler) parts.push(expressionText(item.filler));
  return parts.join(" ");
}

/**
 * 一条公理的人读读法（查看器公理区用；助手工具的紧凑读法仍是 `formatAxiom`）。
 *
 * 每行先是一句人话、括号里留 OWL 原词：`声明 (Declaration) 的 所属档位 (hasTier)
 * 恰好有 1 个（cardinality 1）`。`(id)` 用 ASCII 括号（这个文件不抄语言相关的标点）。人话里的词只活在 DICT 里（`t` 传进来，与
 * duration.js 同一条规矩），这个文件不抄第二份词表。
 *
 * @param {object} item 一条摊平后的公理（带 `category`）
 * @param {{classById?: Map, slotById?: Map, individualById?: Map}} lookups id → 条目
 * @param {(key: string, vars?: object) => string} t 页面的翻译函数
 * @returns {string} 一句人话（纯文本，调用方负责转义）
 */
export function describeAxiom(item, lookups = {}, t = keyOnly) {
  const category = String((item && item.category) || "");
  const value = item && item.value;
  const raw = (text) => (text ? t("ontology.axiom.raw", { raw: text }) : "");
  const pair = (list) => (Array.isArray(list) ? list.map((part) => String(part)) : []);
  if (category === "restriction") {
    const clause = restrictionClause(item, lookups, t);
    const owner = item && item.onClass ? labelOf(lookups.classById, item.onClass) : "";
    const sentence = owner ? t("ontology.axiom.owner", { owner, clause }) : clause;
    return `${sentence}${raw(restrictionRaw(item))}`;
  }
  if (category === "equivalence") {
    const left = labelOf(lookups.classById, item && item.left);
    const right = describeExpression(item && item.right, lookups, t);
    return `${t("ontology.axiom.equivalent", { left, right })}${raw("equivalence")}`;
  }
  if (category === "disjoint") {
    const names = pair(value).map((name) => labelOf(lookups.classById, name));
    return `${t("ontology.axiom.disjointPair", { a: names[0] || "?", b: names[1] || "?" })}${raw(
      "disjoint",
    )}`;
  }
  if (category === "classExpression") {
    const owner = labelOf(lookups.classById, item && item.id);
    const op = String((item && item.op) || "?");
    const list = (item.of || [])
      .map((part) => describeExpression(part, lookups, t))
      .join(t("ontology.axiom.listSep"));
    const key = `ontology.axiom.expr.${op}`;
    const template = t(key, { owner, list });
    // `t` 认不得的键会把键名原样吐回来（app.js 的 `t` 就是这样）—— 认不得退回通用写法。
    const sentence = template === key ? `${owner} ${op}(${list})` : template;
    return `${sentence}${raw(op)}`;
  }
  if (category === "property") {
    const axiom = String((item && item.axiom) || "");
    if (axiom === "subPropertyOf" || axiom === "inverseOf") {
      const names = pair(value).map((name) => labelOf(lookups.slotById, name));
      const key = axiom === "subPropertyOf" ? "ontology.axiom.subPropertyOf" : "ontology.axiom.inverseOf";
      return `${t(key, { sub: names[0] || "?", sup: names[1] || "?", a: names[0] || "?", b: names[1] || "?" })}${raw(
        axiom,
      )}`;
    }
    if (axiom === "chains") {
      const chain = Array.isArray(value && value.chain)
        ? value.chain.map((name) => labelOf(lookups.slotById, name)).join(" + ")
        : "";
      return `${t("ontology.axiom.chains", {
        property: labelOf(lookups.slotById, value && value.property),
        chain: chain || "?",
      })}${raw("property chains")}`;
    }
    if (axiom === "characteristics") {
      const kind = String((value && value.kind) || "");
      const key = `ontology.axiom.char.${kind}`;
      const named = t(key);
      return `${t("ontology.axiom.characteristic", {
        property: labelOf(lookups.slotById, value && value.property),
        kind: named === key ? kind || "?" : named,
      })}${raw(kind)}`;
    }
    return formatAxiom(item);
  }
  if (category === "individual") {
    const axiom = String((item && item.axiom) || "");
    if (axiom === "sameAs" || axiom === "differentFrom") {
      const names = pair(value).map((name) => labelOf(lookups.individualById, name) || "?");
      const key = axiom === "sameAs" ? "ontology.axiom.sameAs" : "ontology.axiom.differentFrom";
      return `${t(key, { a: names[0] || "?", b: names[1] || "?" })}${raw(axiom)}`;
    }
    return formatAxiom(item);
  }
  if (category === "import") {
    const status = String((item && item.status) || "unfollowed");
    const key = `ontology.axiom.import.${status}`;
    const named = t(key);
    const detail = item && item.detail ? ` — ${item.detail}` : "";
    return t("ontology.axiom.import", {
      iri: String((item && item.iri) || "?"),
      status: `${named === key ? status : named}${detail}`,
    });
  }
  return formatAxiom(item);
}

//: 公理类别的固定顺序（与后端 `_flatten_axioms` 的摊平顺序一致）。
export const AXIOM_CATEGORIES = Object.freeze([
  "restriction",
  "equivalence",
  "disjoint",
  "classExpression",
  "property",
  "individual",
  "import",
]);

/** 一对 disjoint 的规范键（无序）。 */
function pairKey(a, b) {
  return [String(a), String(b)].sort().join("\u0000");
}

/**
 * 一列 disjoint 对 → 可读条目。
 *
 * 连通分量里若**两两都有边**（完全图，n 个类彼此都声明了不相交），合成一条
 * 「两两互不相交：A、B、C」；否则逐对写。只按连通性合并是说谎 —— 链
 * `A—B—C` 连通但 A 与 C 并不互斥。搜索把一对滤掉时分量不再是完全图，自动退回逐对。
 */
function disjointEntries(items) {
  const edges = new Map();
  const adjacency = new Map();
  const entries = [];
  for (const item of items) {
    const value = Array.isArray(item && item.value) ? item.value.map((part) => String(part)) : [];
    if (value.length !== 2 || value[0] === value[1]) {
      // 自环（owl:disjointWith 指向自己 / AllDisjoint 列表重复成员）：没法与别人成对，
      // 但也不能吞掉 —— 照实单列一行，计数才与后端对得上。
      entries.push({ items: [item], members: [] });
      continue;
    }
    const key = pairKey(value[0], value[1]);
    if (edges.has(key)) {
      // 同一对出现两次（源里写重了）：照实各占一行，不悄悄合并掉一条。
      entries.push({ items: [item], members: [] });
      continue;
    }
    edges.set(key, item);
    if (!adjacency.has(value[0])) adjacency.set(value[0], new Set());
    if (!adjacency.has(value[1])) adjacency.set(value[1], new Set());
    adjacency.get(value[0]).add(value[1]);
    adjacency.get(value[1]).add(value[0]);
  }
  const seen = new Set();
  for (const start of adjacency.keys()) {
    if (seen.has(start)) continue;
    const component = [];
    const stack = [start];
    seen.add(start);
    while (stack.length) {
      const node = stack.pop();
      component.push(node);
      for (const next of adjacency.get(node) || []) {
        if (!seen.has(next)) {
          seen.add(next);
          stack.push(next);
        }
      }
    }
    const members = component.sort();
    // 连通分量的边全在分量内：从邻接表数（每条数两次）就对，不必扫全图。
    const memberSet = new Set(members);
    let have = 0;
    for (const node of members) {
      for (const next of adjacency.get(node) || []) {
        if (memberSet.has(next)) have += 1;
      }
    }
    have /= 2;
    const need = (members.length * (members.length - 1)) / 2;
    const grouped = members.length > 2 && have === need;
    // 直接走邻接表：每条边只看一次（node < next 定方向），代价随边数而非成员数平方。
    for (const node of members) {
      for (const next of adjacency.get(node) || []) {
        if (!(node < next)) continue;
        const item = edges.get(pairKey(node, next));
        if (!item) continue;
        entries.push(
          grouped
            ? { items: [item], members, grouped: true }
            : { items: [item], members: [node, next] },
        );
      }
    }
  }
  // 合组的那一条：每个成员只记一次（上面的循环按对展开，这里收成一条）。
  if (!entries.some((entry) => entry.grouped)) return entries;
  const out = [];
  const folded = new Map();
  for (const entry of entries) {
    if (!entry.grouped) {
      out.push(entry);
      continue;
    }
    const key = entry.members.join("\u0000");
    const bucket = folded.get(key);
    if (bucket) {
      bucket.items.push(...entry.items);
    } else {
      const created = { items: [...entry.items], members: entry.members };
      folded.set(key, created);
      out.push(created);
    }
  }
  return out;
}

/**
 * 把一列公理排成能读的组：按类别分块（固定顺序），disjoint 两两成组的合成一条。
 *
 * 返回 `[{category, entries}]`，每个 entry 是 `{items: [...], members: [...]}` ——
 * `members.length > 2` 表示合组的那一条（两两互不相交），其余一对一。
 * 「属于哪个类别」之外的条目（不认识的 category）单列一组，不静默丢掉。
 */
export function axiomGroups(items) {
  const list = Array.isArray(items) ? items : [];
  const known = new Set(AXIOM_CATEGORIES);
  const groups = [];
  for (const category of AXIOM_CATEGORIES) {
    const entries = list.filter((item) => String((item && item.category) || "") === category);
    if (!entries.length) continue;
    groups.push({
      category,
      entries:
        category === "disjoint"
          ? disjointEntries(entries)
          : entries.map((item) => ({ items: [item], members: [] })),
    });
  }
  const others = list.filter((item) => !known.has(String((item && item.category) || "")));
  if (others.length) {
    groups.push({ category: "", entries: others.map((item) => ({ items: [item], members: [] })) });
  }
  return groups;
}

/** 一个公理组条目的人读读法：合组的 disjoint 写一句「两两互不相交」，其余走 describeAxiom。 */
export function describeAxiomEntry(entry, lookups = {}, t = keyOnly) {
  const members = (entry && entry.members) || [];
  if (members.length > 2) {
    const names = members
      .map((name) => labelOf(lookups.classById, name))
      .join(t("ontology.axiom.listSep"));
    return t("ontology.axiom.disjointGroup", { list: names });
  }
  const first = ((entry && entry.items) || [])[0];
  return describeAxiom(first || {}, lookups, t);
}

/**
 * 一条公理的搜索文本：它自己的 JSON + 它引用到的 id 解析出的 label / description。
 *
 * 与后端 `OntologyService._axiom_search_text`（`/ontology/axioms?q=`）是同一把尺子：
 * 同一个 q，页面与工具必须给出同一个答案。改一边必须改另一边。
 */
export function axiomSearchText(item, lookups = {}) {
  const parts = [JSON.stringify(item)];
  const tables = [lookups.classById, lookups.slotById, lookups.individualById];
  const walk = (value) => {
    if (typeof value === "string") {
      for (const table of tables) {
        const entry = table && typeof table.get === "function" ? table.get(value) : null;
        if (!entry) continue;
        // 与后端 `_axiom_lookups` 同序：id、label、description（少一个词就不叫同一把尺子）。
        parts.push(String(entry.id ?? value));
        if (entry.label) parts.push(String(entry.label));
        if (entry.description) parts.push(String(entry.description));
      }
      return;
    }
    if (Array.isArray(value)) {
      for (const nested of value) walk(nested);
      return;
    }
    if (value && typeof value === "object") {
      for (const nested of Object.values(value)) walk(nested);
    }
  };
  walk(item);
  return parts.join(" ").toLowerCase();
}

/** 把 `model.axioms` 摊平成一列带 `category` 的公理（与后端 `_flatten_axioms` 同一形状）。 */
export function ontologyAxioms(model) {
  const axioms = (model && model.axioms) || {};
  const items = [];
  const list = (value) => (Array.isArray(value) ? value : []);
  for (const entry of list(axioms.restrictions)) items.push({ category: "restriction", ...entry });
  for (const entry of list(axioms.equivalences)) items.push({ category: "equivalence", ...entry });
  for (const pair of list(axioms.disjoints)) items.push({ category: "disjoint", value: pair });
  for (const entry of list(axioms.classExpressions)) {
    items.push({ category: "classExpression", ...entry });
  }
  const propertyAxioms = axioms.propertyAxioms || {};
  for (const name of ["subPropertyOf", "inverseOf", "chains", "characteristics"]) {
    for (const entry of list(propertyAxioms[name])) {
      items.push({ category: "property", axiom: name, value: entry });
    }
  }
  const individualAxioms = axioms.individualAxioms || {};
  for (const name of ["sameAs", "differentFrom"]) {
    for (const entry of list(individualAxioms[name])) {
      items.push({ category: "individual", axiom: name, value: entry });
    }
  }
  for (const entry of list(axioms.imports)) items.push({ category: "import", ...entry });
  return items;
}

// 搜索框每敲一个字都会跑 ontologyFilter：按 model 缓存摊平后的公理索引（已小写），
// 免得每次按键都把整层公理重新摊平、重新序列化。
const axiomIndexCache = new WeakMap();

function axiomIndex(model, lookups) {
  // Keyed on `model.axioms`, not the wrapper: the viewer rebuilds the wrapper
  // (ontologyModel) on every keystroke, while the axioms object is the same one.
  // The search text now also resolves labels through the class/slot/individual
  // tables, so those arrays are part of the cache key too (identity compare).
  const axioms = model && typeof model === "object" ? model.axioms : null;
  if (!axioms || typeof axioms !== "object") return [];
  const cached = axiomIndexCache.get(axioms);
  if (
    cached &&
    cached.classes === model.classes &&
    cached.slots === model.slots &&
    cached.individuals === model.individuals
  ) {
    return cached.entries;
  }
  const entries = ontologyAxioms(model).map((item) => ({
    item,
    // Same yardstick as the backend's /ontology/axioms?q=: the item's own JSON
    // plus the labels/descriptions of every id it references.
    text: axiomSearchText(item, lookups),
  }));
  axiomIndexCache.set(axioms, {
    classes: model.classes,
    slots: model.slots,
    individuals: model.individuals,
    entries,
  });
  return entries;
}

/**
 * 按 q 过滤一个归一化本体模型，返回
 * `{needle, classes, slots, enums, individuals, axioms}`。
 *
 * 类还要按**它自己的槽位**匹配：搜索框许诺的是「类、槽位、枚举、实例」，而槽位在
 * 页面上挂在类下面显示 —— 查一个槽位名却什么都不出来，就是那句话在撒谎。
 * 槽位单独也列（有的本体有没被任何类引用的槽位）。个体按它的 id、类、字段名
 * 与字段值匹配 —— 查一个字段值（例如个体叫什么）也该把它找出来。公理按它自己的
 * JSON 与它引用到的 id 的 label / description 匹配 —— 与后端 /ontology/axioms?q=
 * 同一把尺子（`axiomSearchText`）。
 */
export function ontologyFilter(model, query) {
  const needle = String(query || "").trim().toLowerCase();
  const classes = Array.isArray(model && model.classes) ? model.classes : [];
  const slots = Array.isArray(model && model.slots) ? model.slots : [];
  const enums = Array.isArray(model && model.enums) ? model.enums : [];
  const individuals = Array.isArray(model && model.individuals) ? model.individuals : [];
  const slotById = new Map(slots.map((slot) => [slot.id, slot]));
  const classById = new Map(classes.map((item) => [item.id, item]));
  const individualById = new Map(individuals.map((item) => [item.id, item]));
  const lookups = { classById, slotById, individualById };
  return {
    needle,
    axioms: axiomIndex(model, lookups)
      .filter((entry) => !needle || entry.text.includes(needle))
      .map((entry) => entry.item),
    classes: classes.filter((item) => {
      const own = (item.slots || []).flatMap((id) => termsById(slotById, id));
      return hit(needle, item.id, item.label, item.description, ...(item.slots || []), ...own);
    }),
    slots: slots.filter((item) =>
      hit(needle, item.id, item.label, item.description, item.range),
    ),
    enums: enums.filter((item) =>
      hit(needle, item.id, item.label, item.description, ...(item.values || [])),
    ),
    individuals: individuals.filter((item) => {
      // 类名与字段名都经 id 表解析出 label/description：它们的 label 可能与 id 不同
      // （LinkML 的 label 取 title），类、槽位、个体必须同一把尺子，否则搜一个标签时
      // 类/槽位搜得到、个体却报「没匹配」。
      const ownClasses = (item.classes || []).flatMap((name) => termsById(classById, name));
      if (hit(needle, item.id, item.label, ...ownClasses)) return true;
      const fieldNames = (item.fields || []).flatMap((field) => termsById(slotById, field.slot));
      if (hit(needle, ...fieldNames)) return true;
      // 字段值走缓存版（已小写化）：只做 includes，不再逐字 toLowerCase。
      return !needle || lowerFieldValues(item).some((value) => value.includes(needle));
    }),
  };
}
