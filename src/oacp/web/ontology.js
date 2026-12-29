/* 本体模型的过滤判据 —— 查看器的搜索框与内置助手共用这一份。
 *
 * 为什么单独一个模块：`panel_get_agent_ontology` 与面板查看器对同一个 `q` 必须
 * 给出同一个答案。两处各写一份，迟早分叉成「页面上搜到了、工具说没有」——
 * 而两边都是模型拿来作答的依据。它不碰 DOM，能在 node 里直接测。
 */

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

function axiomIndex(model) {
  // Keyed on `model.axioms`, not the wrapper: the viewer rebuilds the wrapper
  // (ontologyModel) on every keystroke, while the axioms object is the same one.
  const axioms = model && typeof model === "object" ? model.axioms : null;
  if (!axioms || typeof axioms !== "object") return [];
  const cached = axiomIndexCache.get(axioms);
  if (cached) return cached;
  const index = ontologyAxioms(model).map((item) => ({
    item,
    // Same yardstick as the backend's /ontology/axioms?q=: the item's own JSON.
    text: JSON.stringify(item).toLowerCase(),
  }));
  axiomIndexCache.set(axioms, index);
  return index;
}

/**
 * 按 q 过滤一个归一化本体模型，返回
 * `{needle, classes, slots, enums, individuals, axioms}`。
 *
 * 类还要按**它自己的槽位**匹配：搜索框许诺的是「类、槽位、枚举、实例」，而槽位在
 * 页面上挂在类下面显示 —— 查一个槽位名却什么都不出来，就是那句话在撒谎。
 * 槽位单独也列（有的本体有没被任何类引用的槽位）。个体按它的 id、类、字段名
 * 与字段值匹配 —— 查一个字段值（例如个体叫什么）也该把它找出来。公理按渲染后
 * 的文本与它自己的 JSON 匹配 —— 与后端 /ontology/axioms?q= 同一把尺子。
 */
export function ontologyFilter(model, query) {
  const needle = String(query || "").trim().toLowerCase();
  const classes = Array.isArray(model && model.classes) ? model.classes : [];
  const slots = Array.isArray(model && model.slots) ? model.slots : [];
  const enums = Array.isArray(model && model.enums) ? model.enums : [];
  const individuals = Array.isArray(model && model.individuals) ? model.individuals : [];
  const slotById = new Map(slots.map((slot) => [slot.id, slot]));
  const classById = new Map(classes.map((item) => [item.id, item]));
  return {
    needle,
    axioms: axiomIndex(model)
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
