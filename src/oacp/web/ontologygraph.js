/* 本体图的数据层与布局 —— /ontology 可视化页用这一份，不碰 DOM。
 *
 * 输入是 `ontologyModel()` 归一化后的模型（classes / slots / enums / individuals /
 * axioms），输出「节点 + 连线」以及它们在画布上的位置。单独一个模块的理：图的
 * 判据（谁连谁、谁在上谁在下、摆在哪）与画法（HTML 卡片 / SVG 线）分开，就能在
 * node 里直接测 —— 页面加载完才知道对不对，代价是一次刷新。
 */

/** 连线的种类（顺序即图例顺序）。 */
export const EDGE_KINDS = Object.freeze(["subclass", "slot", "equivalence", "disjoint"]);

/** 节点的唯一键：类与枚举可能同名，名字里带种类。 */
export function nodeKey(kind, id) {
  return `${kind}:${id}`;
}

/**
 * 一份归一化模型 → 图：`{nodes, edges, orphanSlots}`。
 *
 * - 节点：每个类、每个枚举一个。类的 `attributes` 是「范围不是类/枚举」的槽位
 *   （画在卡片里）；范围是类/枚举的槽位变成一条 `slot` 连线，不重复写进卡片。
 * - 连线：`subclass`（子→父）、`slot`（域类→范围类/枚举，带标签）、
 *   `equivalence`（定义类→被引用的类）、`disjoint`（一对）。
 * - `orphanSlots`：没有挂到任何类上的槽位（按模型顺序），页面单列一行。
 *
 * 同一对 (kind, from, to) 只出一条边，多个标签合到一个 `labels` 数组里。
 */
export function buildOntologyGraph(model) {
  const source = model && typeof model === "object" ? model : {};
  const classes = Array.isArray(source.classes) ? source.classes : [];
  const slots = Array.isArray(source.slots) ? source.slots : [];
  const enums = Array.isArray(source.enums) ? source.enums : [];
  const individuals = Array.isArray(source.individuals) ? source.individuals : [];
  const axioms = source.axioms && typeof source.axioms === "object" ? source.axioms : {};

  const classById = new Map();
  for (const item of classes) {
    if (item && item.id && !classById.has(item.id)) classById.set(item.id, item);
  }
  const enumById = new Map();
  for (const item of enums) {
    if (item && item.id && !enumById.has(item.id)) enumById.set(item.id, item);
  }
  const slotById = new Map();
  for (const item of slots) {
    if (item && item.id && !slotById.has(item.id)) slotById.set(item.id, item);
  }

  // 每个类挂哪些槽位：类自己的 slots 列表 + 槽位显式写的 domains（两边取并集）。
  const slotIdsOf = new Map();
  const domainsOf = new Map(); // slotId -> [classId]
  const addSlot = (classId, slotId) => {
    if (!classId || !slotId) return;
    if (!slotIdsOf.has(classId)) slotIdsOf.set(classId, []);
    const list = slotIdsOf.get(classId);
    if (!list.includes(slotId)) list.push(slotId);
    if (!domainsOf.has(slotId)) domainsOf.set(slotId, []);
    const domains = domainsOf.get(slotId);
    if (!domains.includes(classId)) domains.push(classId);
  };
  for (const cls of classById.values()) {
    for (const slotId of Array.isArray(cls.slots) ? cls.slots : []) addSlot(cls.id, slotId);
  }
  for (const slot of slotById.values()) {
    for (const classId of Array.isArray(slot.domains) ? slot.domains : []) {
      if (classById.has(classId)) addSlot(classId, slot.id);
    }
  }

  // 一个槽位的范围名（字符串），空串 = 没有写。
  const rangeOf = (slot) => {
    if (!slot) return "";
    if (typeof slot.range === "string" && slot.range) return slot.range;
    const ranges = Array.isArray(slot.ranges) ? slot.ranges : [];
    return typeof ranges[0] === "string" ? ranges[0] : "";
  };
  // 范围若指向一个类或枚举 → 那个节点的 key；否则是基元类型（画进卡片）。
  const targetOf = (slot) => {
    const range = rangeOf(slot);
    if (!range) return "";
    if (classById.has(range)) return nodeKey("class", range);
    if (enumById.has(range)) return nodeKey("enum", range);
    return "";
  };

  const edges = [];
  const edgeByKey = new Map();
  const addEdge = (kind, from, to, label = "") => {
    if (!from || !to || from === to) return;
    const key = `${kind}\u0000${from}\u0000${to}`;
    let edge = edgeByKey.get(key);
    if (!edge) {
      edge = { key, kind, from, to, labels: [] };
      edgeByKey.set(key, edge);
      edges.push(edge);
    }
    if (label && !edge.labels.includes(label)) edge.labels.push(label);
  };

  const nodes = [];
  const peopleOf = new Map(); // classId -> [individual id]
  for (const item of individuals) {
    if (!item || !item.id) continue;
    for (const classId of Array.isArray(item.classes) ? item.classes : []) {
      if (!classById.has(classId)) continue;
      if (!peopleOf.has(classId)) peopleOf.set(classId, []);
      const list = peopleOf.get(classId);
      if (!list.includes(item.id)) list.push(item.id);
    }
  }

  for (const cls of classById.values()) {
    const slotIds = (slotIdsOf.get(cls.id) || []).slice();
    const attributes = [];
    for (const slotId of slotIds) {
      const slot = slotById.get(slotId);
      const target = slot ? targetOf(slot) : "";
      // 变成连线了，不重复写进卡片；但自指槽位（范围 == 本类）不会成为连线
      // （addEdge 跳过 from === to），必须留下，否则它在图上就凭空消失了。
      if (target && target !== nodeKey("class", cls.id)) continue;
      attributes.push({
        id: slotId,
        label: (slot && slot.label) || slotId,
        range: slot ? rangeOf(slot) : "",
      });
    }
    const parents = (Array.isArray(cls.parents) ? cls.parents : []).filter((name) =>
      classById.has(name),
    );
    const individualsOfClass = peopleOf.get(cls.id) || [];
    nodes.push({
      key: nodeKey("class", cls.id),
      kind: "class",
      id: cls.id,
      label: cls.label || cls.id,
      description: cls.description || "",
      parents,
      slots: slotIds,
      attributes,
      individuals: individualsOfClass,
      individualCount: individualsOfClass.length,
    });
    for (const parent of parents) {
      addEdge("subclass", nodeKey("class", cls.id), nodeKey("class", parent));
    }
  }
  for (const item of enumById.values()) {
    nodes.push({
      key: nodeKey("enum", item.id),
      kind: "enum",
      id: item.id,
      label: item.label || item.id,
      description: item.description || "",
      values: Array.isArray(item.values) ? item.values.map((value) => String(value)) : [],
      individuals: [],
      individualCount: 0,
    });
  }

  const orphanSlots = [];
  for (const slot of slotById.values()) {
    const target = targetOf(slot);
    const domains = domainsOf.get(slot.id) || [];
    if (target) {
      for (const classId of domains) {
        addEdge("slot", nodeKey("class", classId), target, slot.label || slot.id);
      }
    }
    if (!domains.length) {
      orphanSlots.push({ id: slot.id, label: slot.label || slot.id, range: rangeOf(slot) });
    }
  }

  for (const item of Array.isArray(axioms.equivalences) ? axioms.equivalences : []) {
    const left = item && item.left;
    if (!left || !classById.has(left)) continue;
    for (const ref of classRefsIn(item.right, classById)) {
      if (ref !== left) addEdge("equivalence", nodeKey("class", left), nodeKey("class", ref));
    }
  }
  for (const pair of Array.isArray(axioms.disjoints) ? axioms.disjoints : []) {
    if (!Array.isArray(pair) || pair.length !== 2) continue;
    // disjoint 是对称的：[A, B] 与 [B, A] 是同一对，只画一条（与 ontology.js 的 pairKey 一致）。
    const [a, b] = String(pair[0]) <= String(pair[1]) ? [pair[0], pair[1]] : [pair[1], pair[0]];
    if (!classById.has(a) || !classById.has(b)) continue;
    addEdge("disjoint", nodeKey("class", a), nodeKey("class", b));
  }

  return { nodes, edges, orphanSlots };
}

/** 一个类表达式里引用到的类名（忽略个体与槽位）。 */
function classRefsIn(value, classById, out = new Set()) {
  if (!value) return out;
  if (typeof value === "string") {
    if (classById.has(value)) out.add(value);
    return out;
  }
  if (Array.isArray(value)) {
    for (const part of value) classRefsIn(part, classById, out);
    return out;
  }
  if (typeof value === "object") {
    if (value.op === "class") {
      for (const name of Array.isArray(value.of) ? value.of : []) {
        if (typeof name === "string" && classById.has(name)) out.add(name);
      }
      return out;
    }
    if (value.op === "restriction") {
      if (value.filler) classRefsIn(value.filler, classById, out);
      return out;
    }
    for (const part of Array.isArray(value.of) ? value.of : []) {
      classRefsIn(part, classById, out);
    }
    if (value.filler) classRefsIn(value.filler, classById, out);
  }
  return out;
}

const DEFAULT_SIZE = Object.freeze({
  class: { w: 168, h: 58 },
  enum: { w: 148, h: 50 },
});

/**
 * 排布：每个连通分量各排一块（按依赖关系分层），再货架式打包到画布里。
 *
 * 纵向约定（被依赖的一层在上）：
 *   - `subclass`：父类在上、子类在下；
 *   - `equivalence`：被引用的类在上、定义类在下；
 *   - `slot`：域类在上、范围类/枚举在下。
 * 有向环（三个关系混着写时会出现）不追求完美：Kahn 排完剩下的放到最后一层，
 * 绝不在这里转圈。
 *
 * `sizes` 可给（`Map` 或普通对象，key → `{w, h}`）—— 页面按卡片的真实尺寸传进来；
 * 不给就按节点种类用默认尺寸。返回的节点带 `x/y`（卡片中心）与 `w/h`。
 */
export function layoutOntologyGraph(graph, options = {}) {
  const nodes = Array.isArray(graph && graph.nodes) ? graph.nodes : [];
  const edges = Array.isArray(graph && graph.edges) ? graph.edges : [];
  const opts = options || {};
  const gapX = finiteOr(opts.gapX, 28);
  const gapY = finiteOr(opts.gapY, 48);
  const blockGap = finiteOr(opts.blockGap, 44);
  const padding = finiteOr(opts.padding, 20);
  const maxWidth = Math.max(320, finiteOr(opts.maxWidth, 1080));
  const sizes = opts.sizes || null;

  const byKey = new Map(nodes.map((node) => [node.key, node]));
  const sizeOf = (key) => {
    const node = byKey.get(key);
    let size = null;
    if (sizes instanceof Map) size = sizes.get(key);
    else if (sizes && typeof sizes === "object") size = sizes[key];
    const fallback = DEFAULT_SIZE[(node && node.kind) || "class"] || DEFAULT_SIZE.class;
    const w = size && Number.isFinite(size.w) && size.w > 0 ? size.w : fallback.w;
    const h = size && Number.isFinite(size.h) && size.h > 0 ? size.h : fallback.h;
    return { w, h };
  };

  const order = new Map(nodes.map((node, index) => [node.key, index]));
  // 互不相交不参与分层/连通分量：它常是一整团两两声明，拿来连组件只会把
  // 本来无关的类粘成一块。
  const structural = edges.filter(
    (edge) => edge && edge.kind !== "disjoint" && byKey.has(edge.from) && byKey.has(edge.to),
  );
  const adjacency = new Map(nodes.map((node) => [node.key, new Set()]));
  for (const edge of structural) {
    adjacency.get(edge.from).add(edge.to);
    adjacency.get(edge.to).add(edge.from);
  }

  const seen = new Set();
  const components = [];
  for (const node of nodes) {
    if (seen.has(node.key)) continue;
    const keys = [];
    const stack = [node.key];
    seen.add(node.key);
    while (stack.length) {
      const key = stack.pop();
      keys.push(key);
      for (const next of adjacency.get(key) || []) {
        if (!seen.has(next)) {
          seen.add(next);
          stack.push(next);
        }
      }
    }
    keys.sort((a, b) => order.get(a) - order.get(b));
    components.push(keys);
  }
  components.sort((a, b) => b.length - a.length || order.get(a[0]) - order.get(b[0]));

  const ctx = { structural, adjacency, sizeOf, gapX, gapY, order };
  const blocks = components.map((keys) => _componentLayout(keys, ctx));

  // 货架式打包：一块放不下就换行。
  let cursorX = 0;
  let cursorY = 0;
  let shelf = 0;
  let totalWidth = 0;
  const placed = new Map();
  for (const block of blocks) {
    if (cursorX > 0 && cursorX + block.width > maxWidth) {
      cursorX = 0;
      cursorY += shelf + blockGap;
      shelf = 0;
    }
    for (const node of block.nodes) {
      placed.set(node.key, {
        key: node.key,
        x: node.x + cursorX + padding,
        y: node.y + cursorY + padding,
        w: node.w,
        h: node.h,
      });
    }
    cursorX += block.width + blockGap;
    shelf = Math.max(shelf, block.height);
    totalWidth = Math.max(totalWidth, cursorX - blockGap);
  }
  const totalHeight = blocks.length ? cursorY + shelf : 0;

  return {
    width: totalWidth + padding * 2,
    height: totalHeight + padding * 2,
    nodes: nodes.map((node) => {
      const spot = placed.get(node.key);
      // 连通分量覆盖每一个节点、每一块都给自己的成员落了位 —— 到这里还缺，是布局自己的
      // bug；静默把卡片堆在原点只会把它藏起来。
      if (!spot) throw new Error(`layoutOntologyGraph: node ${node.key} was not placed`);
      return { ...node, ...spot };
    }),
    edges,
  };
}

/** 一个连通分量：分层 → 层内排顺序 → 逐层摆开（本地坐标，左上角 0,0）。 */
function _componentLayout(keys, ctx) {
  const { structural, adjacency, sizeOf, gapX, gapY, order } = ctx;
  const keySet = new Set(keys);

  const pairs = [];
  const pairSeen = new Set();
  for (const edge of structural) {
    if (!keySet.has(edge.from) || !keySet.has(edge.to)) continue;
    const [above, below] = edge.kind === "slot" ? [edge.from, edge.to] : [edge.to, edge.from];
    const key = `${above}\u0000${below}`;
    if (pairSeen.has(key)) continue;
    pairSeen.add(key);
    pairs.push([above, below]);
  }

  const indegree = new Map(keys.map((key) => [key, 0]));
  const out = new Map(keys.map((key) => [key, []]));
  for (const [above, below] of pairs) {
    out.get(above).push(below);
    indegree.set(below, indegree.get(below) + 1);
  }
  const queue = keys.filter((key) => indegree.get(key) === 0);
  const layer = new Map();
  const placed = new Set();
  while (queue.length) {
    const key = queue.shift();
    placed.add(key);
    for (const next of out.get(key)) {
      layer.set(next, Math.max(layer.get(next) || 0, (layer.get(key) || 0) + 1));
      indegree.set(next, indegree.get(next) - 1);
      if (indegree.get(next) === 0) queue.push(next);
    }
  }
  let maxLayer = 0;
  for (const key of keys) maxLayer = Math.max(maxLayer, layer.get(key) || 0);
  for (const key of keys) {
    if (!placed.has(key)) layer.set(key, maxLayer + 1);
  }
  for (const key of keys) maxLayer = Math.max(maxLayer, layer.get(key) || 0);

  const rows = new Map();
  for (const key of keys) {
    const level = layer.get(key) || 0;
    if (!rows.has(level)) rows.set(level, []);
    rows.get(level).push(key);
  }

  // 层内顺序：先按模型的顺序；有上一层的邻居就按邻居的平均位置排（重减少交叉）。
  const index = new Map();
  const ordered = [];
  for (let level = 0; level <= maxLayer; level += 1) {
    const row = rows.get(level) || [];
    if (level > 0 && row.length > 1) {
      const bary = new Map();
      for (const key of row) {
        let total = 0;
        let count = 0;
        for (const other of adjacency.get(key) || []) {
          if ((layer.get(other) || 0) >= level) continue;
          if (!index.has(other)) continue;
          total += index.get(other);
          count += 1;
        }
        bary.set(key, count ? total / count : Number.POSITIVE_INFINITY);
      }
      row.sort((a, b) => {
        const x = bary.get(a);
        const y = bary.get(b);
        if (x === y) return order.get(a) - order.get(b);
        if (x === Infinity) return 1;
        if (y === Infinity) return -1;
        return x - y || order.get(a) - order.get(b);
      });
    }
    row.forEach((key, position) => index.set(key, position));
    ordered.push(row);
  }

  const widthOfRow = (row) =>
    row.reduce((sum, key, position) => sum + sizeOf(key).w + (position ? gapX : 0), 0);
  const rowWidths = ordered.map(widthOfRow);
  const blockWidth = rowWidths.reduce((max, width) => Math.max(max, width), 0);

  let y = 0;
  const spots = [];
  ordered.forEach((row, level) => {
    if (!row.length) return;
    const height = row.reduce((max, key) => Math.max(max, sizeOf(key).h), 0);
    let x = (blockWidth - rowWidths[level]) / 2;
    for (const key of row) {
      const size = sizeOf(key);
      spots.push({ key, x: x + size.w / 2, y: y + height / 2, w: size.w, h: size.h });
      x += size.w + gapX;
    }
    y += height + gapY;
  });
  const blockHeight = ordered.some((row) => row.length) ? y - gapY : 0;
  return { width: blockWidth, height: blockHeight, nodes: spots };
}

/**
 * 一条连线的画法：两张卡片边框上的落点，加中点（放标签）。
 * 连线方向是从 `from` 的中心指向 `to` 的中心，落点取方向与矩形边框的交点。
 */
export function edgeGeometry(from, to) {
  if (!from || !to) return null;
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const start = _borderPoint(from, dx, dy);
  const end = _borderPoint(to, -dx, -dy);
  return {
    x1: start.x,
    y1: start.y,
    x2: end.x,
    y2: end.y,
    mx: (start.x + end.x) / 2,
    my: (start.y + end.y) / 2,
  };
}

function _borderPoint(node, dx, dy) {
  const hw = (node.w || 0) / 2;
  const hh = (node.h || 0) / 2;
  const ax = Math.abs(dx);
  const ay = Math.abs(dy);
  if (!ax && !ay) return { x: node.x, y: node.y };
  const scale = Math.min(ax ? hw / ax : Infinity, ay ? hh / ay : Infinity);
  if (!Number.isFinite(scale)) return { x: node.x, y: node.y };
  return { x: node.x + dx * scale, y: node.y + dy * scale };
}

function finiteOr(value, fallback) {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}
