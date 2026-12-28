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

/**
 * 按 q 过滤一个归一化本体模型，返回 `{needle, classes, slots, enums}`。
 *
 * 类还要按**它自己的槽位**匹配：搜索框许诺的是「类、槽位、枚举」，而槽位在
 * 页面上挂在类下面显示 —— 查一个槽位名却什么都不出来，就是那句话在撒谎。
 * 槽位单独也列（有的本体有没被任何类引用的槽位）。
 */
export function ontologyFilter(model, query) {
  const needle = String(query || "").trim().toLowerCase();
  const classes = Array.isArray(model && model.classes) ? model.classes : [];
  const slots = Array.isArray(model && model.slots) ? model.slots : [];
  const enums = Array.isArray(model && model.enums) ? model.enums : [];
  const slotById = new Map(slots.map((slot) => [slot.id, slot]));
  return {
    needle,
    classes: classes.filter((item) => {
      const own = (item.slots || [])
        .map((id) => slotById.get(id))
        .filter(Boolean)
        .flatMap((slot) => [slot.id, slot.label, slot.description]);
      return hit(needle, item.id, item.label, item.description, ...(item.slots || []), ...own);
    }),
    slots: slots.filter((item) =>
      hit(needle, item.id, item.label, item.description, item.range),
    ),
    enums: enums.filter((item) =>
      hit(needle, item.id, item.label, item.description, ...(item.values || [])),
    ),
  };
}
