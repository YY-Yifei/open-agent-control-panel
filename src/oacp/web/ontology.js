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

/**
 * 按 q 过滤一个归一化本体模型，返回 `{needle, classes, slots, enums, individuals}`。
 *
 * 类还要按**它自己的槽位**匹配：搜索框许诺的是「类、槽位、枚举、实例」，而槽位在
 * 页面上挂在类下面显示 —— 查一个槽位名却什么都不出来，就是那句话在撒谎。
 * 槽位单独也列（有的本体有没被任何类引用的槽位）。个体按它的 id、类、字段名
 * 与字段值匹配 —— 查一个字段值（例如个体叫什么）也该把它找出来。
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
