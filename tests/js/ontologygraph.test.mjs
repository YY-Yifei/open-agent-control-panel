/* 本体图的数据层与布局（ontologygraph.js）—— 可视化页（/ontology）的判据。
 *
 * 这里钉三件事：
 *   1. 谁连谁：继承、槽位（域→范围）、等价（只取类，不把个体当类）、互不相交；
 *      基元范围的槽位留在卡片里，不变成连线；孤儿槽位单列。
 *   2. 谁在上谁在下：父类 / 被引用的类 / 域类 在上，子类 / 定义类 / 范围 在下。
 *   3. 连线落点在卡片边框上，中点给标签。
 */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { axiomWords } from "./axiomkeys.mjs";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "src", "oacp", "web");
const { buildOntologyGraph, edgeGeometry, layoutOntologyGraph, nodeKey } = await import(
  pathToFileURL(join(WEB, "ontologygraph.js")).href
);
const { TEXT, axiomRefs, createGraphSeam } = await import(
  pathToFileURL(join(WEB, "ontologypage.js")).href
);

const MODEL = {
  classes: [
    {
      id: "Declaration",
      label: "能力声明",
      description: "",
      parents: [],
      slots: ["hasTier", "engineName"],
    },
    { id: "Tier", label: "档位", description: "", parents: [], slots: [] },
    { id: "ReadDeclaration", label: "read 档声明", description: "", parents: [], slots: [] },
    { id: "Person", label: "人", description: "", parents: ["Agent"], slots: ["name"] },
    { id: "Agent", label: "智能体", description: "", parents: [], slots: [] },
  ],
  slots: [
    {
      id: "hasTier",
      label: "所属档位",
      range: "Tier",
      domains: ["Declaration"],
      required: true,
      multivalued: false,
    },
    { id: "engineName", label: "引擎名", range: "string", domains: ["Declaration"] },
    { id: "name", label: "名字", range: "string", domains: null },
    { id: "orphan", label: "孤儿槽位", range: "string", domains: [] },
  ],
  enums: [{ id: "Status", label: "状态", description: "", values: ["active", "retired"] }],
  individuals: [
    { id: "read", label: "read 档", classes: ["Tier"], fields: [] },
    { id: "alice", label: "Alice", classes: ["Person"], fields: [] },
  ],
  axioms: {
    equivalences: [
      {
        left: "ReadDeclaration",
        right: {
          op: "intersectionOf",
          of: [
            { op: "class", of: ["Declaration"] },
            { op: "restriction", onProperty: "hasTier", kind: "hasValue", filler: "read" },
          ],
        },
      },
    ],
    disjoints: [
      ["Declaration", "Tier"],
      ["Declaration", "Tier"],
      ["Tier", "Declaration"],
    ],
  },
};

function layoutAt(options = {}) {
  const layout = layoutOntologyGraph(buildOntologyGraph(MODEL), { maxWidth: 4000, ...options });
  return Object.fromEntries(layout.nodes.map((node) => [node.key, node]));
}

function edgeOf(graph, kind, from, to) {
  return graph.edges.find(
    (edge) => edge.kind === kind && edge.from === nodeKey("class", from) && edge.to === nodeKey("class", to),
  );
}

test("buildOntologyGraph: class and enum nodes, with individual counts and values", () => {
  const graph = buildOntologyGraph(MODEL);
  const declaration = graph.nodes.find((node) => node.key === "class:Declaration");
  const tier = graph.nodes.find((node) => node.key === "class:Tier");
  const person = graph.nodes.find((node) => node.key === "class:Person");
  const status = graph.nodes.find((node) => node.key === "enum:Status");
  assert.equal(declaration.label, "能力声明");
  assert.equal(tier.individualCount, 1);
  assert.deepEqual(tier.individuals, ["read"]);
  assert.equal(person.individualCount, 1);
  assert.deepEqual(status.values, ["active", "retired"]);
  // Agent has no slots and no individuals
  const agent = graph.nodes.find((node) => node.key === "class:Agent");
  assert.equal(agent.individualCount, 0);
  assert.deepEqual(agent.attributes, []);
});

test("buildOntologyGraph: a slot whose range is a class becomes a labelled edge; a primitive stays on the card", () => {
  const graph = buildOntologyGraph(MODEL);
  const slotEdge = edgeOf(graph, "slot", "Declaration", "Tier");
  assert.ok(slotEdge, "Declaration --hasTier--> Tier 应该是一条 slot 连线");
  assert.deepEqual(slotEdge.labels, ["所属档位"]);

  const declaration = graph.nodes.find((node) => node.key === "class:Declaration");
  // hasTier 变成连线了，不再写进卡片的 attributes；engineName 是基元类型，留在卡片里。
  assert.deepEqual(
    declaration.attributes.map((attr) => attr.id),
    ["engineName"],
  );
  assert.equal(declaration.attributes[0].range, "string");
  // 槽位列表本身还在（详情面板要看全部）
  assert.deepEqual(declaration.slots, ["hasTier", "engineName"]);
  // 范围是基元类型的槽位不会产生连线
  assert.equal(
    graph.edges.some((edge) => edge.kind === "slot" && edge.labels.includes("引擎名")),
    false,
  );
});

test("buildOntologyGraph: a LinkML slot only named by a class (no domains) still lands on that class", () => {
  const graph = buildOntologyGraph({
    classes: [
      { id: "Limits", label: "Limits", parents: [], slots: ["max_iterations", "wander"] },
      { id: "Other", label: "Other", parents: [], slots: [] },
    ],
    slots: [
      { id: "max_iterations", label: "max_iterations", range: "integer", domains: null },
      { id: "wander", label: "wander", range: "", domains: null },
    ],
  });
  const limits = graph.nodes.find((node) => node.key === "class:Limits");
  assert.deepEqual(
    limits.attributes.map((attr) => attr.id),
    ["max_iterations", "wander"],
  );
  const other = graph.nodes.find((node) => node.key === "class:Other");
  assert.deepEqual(other.attributes, []);
});

test("buildOntologyGraph: subclass edges point child → parent", () => {
  const graph = buildOntologyGraph(MODEL);
  const edge = graph.edges.find((item) => item.kind === "subclass");
  assert.ok(edge);
  assert.equal(edge.from, "class:Person");
  assert.equal(edge.to, "class:Agent");
});

test("buildOntologyGraph: equivalence collects classes only — an individual filler is not a class edge", () => {
  const graph = buildOntologyGraph(MODEL);
  const eq = edgeOf(graph, "equivalence", "ReadDeclaration", "Declaration");
  assert.ok(eq, "ReadDeclaration 应该等价连到 Declaration");
  // 表达式里的 hasValue 取的是个体 `read`：它不能被当成类连出去
  assert.equal(
    graph.edges.some((edge) => edge.kind === "equivalence" && edge.to === "class:read"),
    false,
  );
  assert.equal(
    graph.edges.some((edge) => edge.kind === "equivalence" && edge.from === "class:ReadDeclaration" && edge.to !== "class:Declaration"),
    false,
  );
});

test("buildOntologyGraph: disjoint is symmetric — a repeated pair and its reverse collapse into one edge", () => {
  const graph = buildOntologyGraph(MODEL);
  const disjoints = graph.edges.filter((edge) => edge.kind === "disjoint");
  // MODEL 里 Declaration—Tier 写了两遍，又有反着写的 Tier—Declaration：同一对，只画一条。
  assert.equal(disjoints.length, 1);
  assert.equal(disjoints[0].from, "class:Declaration");
  assert.equal(disjoints[0].to, "class:Tier");
});

test("axiomRefs: reads referenced ids off values only — a class named like a key or a keyword claims nothing", () => {
  const restriction = {
    category: "restriction",
    onClass: "Declaration",
    onProperty: "hasTier",
    kind: "someValuesFrom",
    filler: "Tier",
  };
  assert.deepEqual([...axiomRefs(restriction)].sort(), ["Declaration", "Tier", "hasTier"]);
  // 类别名 / OWL 关键词不当成被引用的 id
  for (const word of ["restriction", "someValuesFrom"]) {
    assert.equal(axiomRefs(restriction).has(word), false);
  }
  // 键名（属性名）也不参与：`value` 是键，不是被引用的 id
  const cardinality = { category: "restriction", onProperty: "hasTier", value: "1" };
  assert.equal(axiomRefs(cardinality).has("value"), false);
  assert.equal(axiomRefs(cardinality).has("1"), true);
  // 类表达式里的类名照样递归收集
  const equivalence = {
    category: "equivalence",
    left: "ReadDeclaration",
    right: { op: "class", of: ["Declaration"] },
  };
  assert.deepEqual([...axiomRefs(equivalence)].sort(), ["Declaration", "ReadDeclaration"]);
  assert.equal(axiomRefs(equivalence).has("class"), false);
  assert.equal(axiomRefs(null).size, 0);
});

test("buildOntologyGraph: a slot whose range is an enum becomes a slot edge to the enum node", () => {
  const graph = buildOntologyGraph({
    classes: [{ id: "Declaration", label: "能力声明", parents: [], slots: ["hasStatus"] }],
    slots: [{ id: "hasStatus", label: "状态", range: "Status", domains: ["Declaration"] }],
    enums: [{ id: "Status", label: "状态", values: ["active", "retired"] }],
  });
  const edge = graph.edges.find((item) => item.kind === "slot");
  assert.ok(edge, "Declaration --hasStatus--> Status 应该是一条 slot 连线");
  assert.equal(edge.from, "class:Declaration");
  assert.equal(edge.to, "enum:Status");
  const declaration = graph.nodes.find((node) => node.key === "class:Declaration");
  assert.deepEqual(declaration.attributes, []);
});

test("buildOntologyGraph: a slot whose range is its own class stays on the card instead of vanishing", () => {
  // 域 == 范围（Person knows Person）不会成为连线（addEdge 跳过自指边），
  // 但它也不该因此从卡片上消失 —— 只能写进卡片，否则图上根本没有它。
  const graph = buildOntologyGraph({
    classes: [{ id: "Person", label: "人", parents: [], slots: ["knows"] }],
    slots: [{ id: "knows", label: "认识", range: "Person", domains: ["Person"] }],
  });
  const person = graph.nodes.find((node) => node.key === "class:Person");
  assert.deepEqual(person.attributes.map((attr) => attr.id), ["knows"]);
  assert.equal(graph.edges.filter((edge) => edge.kind === "slot").length, 0);
});

test("buildOntologyGraph: a slot no class references is reported as an orphan", () => {
  const graph = buildOntologyGraph(MODEL);
  assert.deepEqual(
    graph.orphanSlots.map((slot) => slot.id),
    ["orphan"],
  );
});

test("buildOntologyGraph: tolerates an empty or half-built model", () => {
  for (const model of [null, undefined, {}, { classes: "nope" }]) {
    const graph = buildOntologyGraph(model);
    assert.deepEqual(graph.nodes, []);
    assert.deepEqual(graph.edges, []);
    assert.deepEqual(graph.orphanSlots, []);
  }
});

test("layoutOntologyGraph: a parent class sits above its child", () => {
  const at = layoutAt();
  assert.ok(at["class:Agent"].y < at["class:Person"].y, "父类 Agent 应该在子类 Person 上面");
});

test("layoutOntologyGraph: a slot's domain is above its range; the defining class is below the class it references", () => {
  const at = layoutAt();
  assert.ok(at["class:Declaration"].y < at["class:Tier"].y, "域类 Declaration 应该在范围 Tier 上面");
  assert.ok(
    at["class:Declaration"].y < at["class:ReadDeclaration"].y,
    "被引用的 Declaration 应该在定义类 ReadDeclaration 上面",
  );
});

test("layoutOntologyGraph: deterministic, finite, inside the canvas, no overlapping cards", () => {
  const graph = buildOntologyGraph(MODEL);
  const a = layoutOntologyGraph(graph, { maxWidth: 1200 });
  const b = layoutOntologyGraph(graph, { maxWidth: 1200 });
  assert.deepEqual(a, b, "同样的输入两次布局必须一模一样");
  assert.ok(a.width > 0 && a.height > 0);
  for (const node of a.nodes) {
    assert.ok(Number.isFinite(node.x) && Number.isFinite(node.y));
    assert.ok(node.x - node.w / 2 >= 0 && node.x + node.w / 2 <= a.width + 0.001);
    assert.ok(node.y - node.h / 2 >= 0 && node.y + node.h / 2 <= a.height + 0.001);
  }
  for (let i = 0; i < a.nodes.length; i += 1) {
    for (let j = i + 1; j < a.nodes.length; j += 1) {
      const p = a.nodes[i];
      const q = a.nodes[j];
      const apartX = Math.abs(p.x - q.x) >= (p.w + q.w) / 2 - 0.001;
      const apartY = Math.abs(p.y - q.y) >= (p.h + q.h) / 2 - 0.001;
      assert.ok(apartX || apartY, `卡片重叠: ${p.key} 与 ${q.key}`);
    }
  }
});

test("layoutOntologyGraph: measured sizes are used instead of the defaults", () => {
  const graph = buildOntologyGraph(MODEL);
  const sizes = new Map([["class:Declaration", { w: 260, h: 90 }]]);
  const layout = layoutOntologyGraph(graph, { sizes, maxWidth: 4000 });
  const declaration = layout.nodes.find((node) => node.key === "class:Declaration");
  assert.equal(declaration.w, 260);
  assert.equal(declaration.h, 90);
  const other = layout.nodes.find((node) => node.key === "class:Tier");
  assert.notEqual(other.w, 260);
});

test("layoutOntologyGraph: a big first component wraps the next block onto a new shelf", () => {
  const graph = buildOntologyGraph(MODEL);
  const narrow = layoutOntologyGraph(graph, { maxWidth: 560 });
  const wide = layoutOntologyGraph(graph, { maxWidth: 4000 });
  assert.ok(narrow.height > wide.height, "窄画布应该更高（有换行）");
  assert.ok(narrow.width <= wide.width);
});

test("edgeGeometry: anchors sit on the border of both cards and the midpoint is between them", () => {
  const from = { x: 0, y: 0, w: 100, h: 40 };
  const to = { x: 200, y: 0, w: 100, h: 40 };
  const geo = edgeGeometry(from, to);
  assert.equal(geo.x1, 50);
  assert.equal(geo.y1, 0);
  assert.equal(geo.x2, 150);
  assert.equal(geo.y2, 0);
  assert.equal(geo.mx, 100);
  assert.equal(geo.my, 0);

  const below = { x: 0, y: 200, w: 100, h: 40 };
  const down = edgeGeometry(from, below);
  assert.equal(down.x1, 0);
  assert.equal(down.y1, 20);
  assert.equal(down.x2, 0);
  assert.equal(down.y2, 180);
  assert.equal(edgeGeometry(null, to), null);
});

test("the two page dictionaries (zh/en) have exactly the same keys", () => {
  assert.deepEqual(Object.keys(TEXT.zh).sort(), Object.keys(TEXT.en).sort());
});

test("every word describeAxiom asks for is defined in both page dictionaries", () => {
  const keys = axiomWords(WEB);
  assert.deepEqual(
    [...keys].filter((key) => !(key in TEXT.zh)),
    [],
  );
  assert.deepEqual(
    [...keys].filter((key) => !(key in TEXT.en)),
    [],
  );
});

test("every og.* key the page asks for is defined in both page dictionaries", () => {
  // 页面自己的词（og.*）不归 axiomWords 管：t() 缺键只会把键名印出来，不报错。
  const page = readFileSync(join(WEB, "ontologypage.js"), "utf-8");
  const keys = new Set();
  for (const match of page.matchAll(/\bt\(\s*"(og\.[\w.]+)"/g)) keys.add(match[1]);
  // 模板拼出来的两种键：连线图例（EDGE_KINDS）与公理类别（AXIOM_CATEGORIES + other）
  for (const kind of ["subclass", "slot", "equivalence", "disjoint"]) keys.add(`og.legend.${kind}`);
  for (const category of [
    "restriction",
    "equivalence",
    "disjoint",
    "classExpression",
    "property",
    "individual",
    "import",
    "other",
  ]) {
    keys.add(`ontology.axiom.category.${category}`);
  }
  for (const lang of ["zh", "en"]) {
    const missing = [...keys].filter((key) => !(key in TEXT[lang])).map((key) => `${key}@${lang}`);
    assert.deepEqual(missing, []);
  }
});


test("createGraphSeam: select / search / edges go through the page callbacks", () => {
  // 图接缝的判据层（不碰 DOM）—— 替身不会和真实实现分叉，所以这里直接测真的那份。
  const calls = [];
  const view = {
    selected: "",
    query: "",
    hiddenKinds: new Set(["disjoint"]),
    nodes: [
      { key: "class:Human", kind: "class", id: "Human", label: "Human" },
      { key: "enum:Status", kind: "enum", id: "Status", label: "Status" },
    ],
    edges: [{}, {}],
  };
  const seam = createGraphSeam({
    view,
    selectNode: (key) => {
      calls.push(["select", key]);
      view.selected = key;
    },
    scrollToCard: (key) => calls.push(["scroll", key]),
    writeSearch: (text) => calls.push(["search", text]),
    syncToggle: (kind, visible) => calls.push(["toggle", kind, visible]),
    highlight: () => calls.push(["highlight"]),
  });

  assert.deepEqual(seam.state(), {
    nodes: 2,
    edges: 2,
    selected: null,
    query: "",
    hiddenKinds: ["disjoint"],
    visibleKinds: ["subclass", "slot", "equivalence"],
  });

  assert.deepEqual(seam.select("class", "Human"), { kind: "class", id: "Human", label: "Human" });
  assert.deepEqual(calls, [["select", "class:Human"], ["scroll", "class:Human"]]);
  assert.deepEqual(seam.state().selected, { kind: "class", id: "Human", label: "Human" });
  assert.throws(() => seam.select("class", "Ghost"), /no class named Ghost in this graph/);

  calls.length = 0;
  assert.equal(seam.search("hum"), "hum");
  assert.equal(seam.state().query, "hum");
  assert.deepEqual(calls, [["search", "hum"], ["highlight"]]);

  calls.length = 0;
  const shown = seam.edges("disjoint", true);
  assert.deepEqual(shown.hiddenKinds, []);
  assert.ok(shown.visibleKinds.includes("disjoint"));
  assert.deepEqual(calls, [["toggle", "disjoint", true], ["highlight"]]);

  // 另一条分支：把一类连线藏起来（graph_edges 的默认动作），勾选框收到的是 false。
  calls.length = 0;
  const hidden = seam.edges("slot", false);
  assert.ok(hidden.hiddenKinds.includes("slot"));
  assert.ok(!hidden.visibleKinds.includes("slot"));
  assert.deepEqual(calls, [["toggle", "slot", false], ["highlight"]]);

  // 清空搜索框也走同一条路。
  calls.length = 0;
  assert.equal(seam.search(""), "");
  assert.equal(seam.state().query, "");
  assert.deepEqual(calls, [["search", ""], ["highlight"]]);
  assert.throws(() => seam.edges("bogus", true), /unknown edge kind: bogus/);
});
