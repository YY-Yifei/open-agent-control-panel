/* `ontologyFilter` —— 查看器的搜索框与 `panel_get_agent_ontology` 共用的那一把尺子。
 *
 * 它存在只为一件事：同一个 q，页面与工具必须给出同一个答案。所以这里钉的是
 * 「两边都按什么匹配」：空查询不过滤、大小写不敏感、类能按自己的槽位被搜到、
 * 槽位按 range 也能搜到、枚举按取值也能搜到。
 */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { axiomWords } from "./axiomkeys.mjs";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "src", "oacp", "web");
const { axiomGroups, describeAxiom, describeAxiomEntry, formatAxiom, ontologyAxioms, ontologyFilter } =
  await import(pathToFileURL(join(WEB, "ontology.js")).href);

const MODEL = {
  classes: [
    { id: "Person", label: "Person", description: "A human being", parents: ["Agent"], slots: ["name", "birthDate"] },
    { id: "Agent", label: "Agent", description: "Anything that can act", parents: [], slots: ["name"] },
  ],
  slots: [
    { id: "name", label: "Display name", description: "What people call it", range: "string" },
    { id: "birthDate", label: "Birth date", description: "", range: "date" },
    { id: "unused", label: "Orphan", description: "Nobody references it", range: "string" },
  ],
  enums: [{ id: "Status", label: "Status", description: "", values: ["active", "retired"] }],
  individuals: [
    {
      id: "p:alice",
      label: "Alice Smith",
      classes: ["Person"],
      fields: [
        { slot: "name", values: ["Alice"] },
        { slot: "birthDate", values: ["1990-01-01"] },
      ],
    },
    { id: "p:bob", label: "", classes: ["Agent"], fields: [{ slot: "name", values: ["Bob"] }] },
  ],
};

test("an empty or whitespace query keeps everything", () => {
  for (const query of ["", "   ", null, undefined]) {
    const out = ontologyFilter(MODEL, query);
    assert.equal(out.classes.length, 2);
    assert.equal(out.slots.length, 3);
    assert.equal(out.enums.length, 1);
    assert.equal(out.individuals.length, 2);
    assert.equal(out.needle, "");
  }
});

test("matching ignores case and looks at id, label and description", () => {
  assert.deepEqual(ontologyFilter(MODEL, "PERSON").classes.map((item) => item.id), ["Person"]);
  assert.deepEqual(ontologyFilter(MODEL, "human being").classes.map((item) => item.id), ["Person"]);
  assert.deepEqual(ontologyFilter(MODEL, "orphan").slots.map((item) => item.id), ["unused"]);
});

test("a class is found through its own slots, by id and by label", () => {
  assert.deepEqual(ontologyFilter(MODEL, "birthdate").classes.map((item) => item.id), ["Person"]);
  // Both classes reference that slot: the answer keeps the model's own order.
  assert.deepEqual(ontologyFilter(MODEL, "display name").classes.map((item) => item.id), ["Person", "Agent"]);
  // A slot nobody references is still searchable on its own.
  assert.deepEqual(ontologyFilter(MODEL, "unused").slots.map((item) => item.id), ["unused"]);
});

test("a slot is found by its range", () => {
  assert.deepEqual(ontologyFilter(MODEL, "date").slots.map((item) => item.id), ["birthDate"]);
});

test("an enum is found by one of its values", () => {
  assert.deepEqual(ontologyFilter(MODEL, "retired").enums.map((item) => item.id), ["Status"]);
});

test("an individual is found by its id, class, field name or field value", () => {
  assert.deepEqual(ontologyFilter(MODEL, "ALICE").individuals.map((item) => item.id), ["p:alice"]);
  // By its own id — no other term of that individual contains "p:alice".
  assert.deepEqual(ontologyFilter(MODEL, "p:alice").individuals.map((item) => item.id), ["p:alice"]);
  // By its own label (OWL individuals carry one; JSON-LD ones may not).
  assert.deepEqual(ontologyFilter(MODEL, "alice smith").individuals.map((item) => item.id), ["p:alice"]);
  // By a class the individual belongs to.
  assert.deepEqual(ontologyFilter(MODEL, "agent").individuals.map((item) => item.id), ["p:bob"]);
  // By a field name and by a field value.
  assert.deepEqual(ontologyFilter(MODEL, "birthdate").individuals.map((item) => item.id), ["p:alice"]);
  assert.deepEqual(ontologyFilter(MODEL, "1990").individuals.map((item) => item.id), ["p:alice"]);
  // And by a slot's label, exactly like the class that uses that slot.
  assert.deepEqual(
    ontologyFilter(MODEL, "display name").individuals.map((item) => item.id),
    ["p:alice", "p:bob"],
  );
});

test("an individual is found by its class's label, not only by the class id", () => {
  const model = {
    classes: [{ id: "Person", label: "Human being", description: "", parents: [], slots: [] }],
    slots: [],
    enums: [],
    individuals: [{ id: "p:alice", label: "", classes: ["Person"], fields: [] }],
  };
  assert.deepEqual(ontologyFilter(model, "human being").individuals.map((item) => item.id), ["p:alice"]);
  assert.deepEqual(ontologyFilter(model, "person").individuals.map((item) => item.id), ["p:alice"]);
});

test("no match is an empty answer, not the whole model", () => {
  const out = ontologyFilter(MODEL, "zzz");
  assert.equal(out.needle, "zzz");
  assert.deepEqual(out.classes, []);
  assert.deepEqual(out.slots, []);
  assert.deepEqual(out.enums, []);
  assert.deepEqual(out.individuals, []);
});

test("a model with missing arrays filters to empty instead of throwing", () => {
  const out = ontologyFilter({}, "x");
  assert.deepEqual(out, { needle: "x", classes: [], slots: [], enums: [], individuals: [], axioms: [] });
  assert.deepEqual(ontologyFilter(null, ""), {
    needle: "",
    classes: [],
    slots: [],
    enums: [],
    individuals: [],
    axioms: [],
  });
});

test("an empty query keeps every axiom; the axiom list is flattened with a category", () => {
  const model = {
    axioms: {
      restrictions: [{ onClass: "Person", onProperty: "name", kind: "minCardinality", value: 1, filler: "" }],
      equivalences: [{ left: "Human", right: { op: "intersectionOf", of: [{ op: "class", of: ["Person"] }, { op: "class", of: ["Agent"] }] } }],
      disjoints: [["Person", "Robot"]],
      classExpressions: [{ id: "Parent", op: "unionOf", of: [{ op: "class", of: ["Mother"] }] }],
      propertyAxioms: {
        subPropertyOf: [["knows", "relatedTo"]],
        inverseOf: [["hasParent", "hasChild"]],
        characteristics: [{ property: "knows", kind: "transitive" }],
        chains: [{ property: "hasGrandparent", chain: ["hasParent", "hasParent"] }],
      },
      individualAxioms: { sameAs: [["a", "b"]], differentFrom: [["a", "c"]] },
      imports: [{ iri: "https://example.org/base", status: "ok", detail: "" }],
    },
  };
  const items = ontologyAxioms(model);
  assert.equal(items.filter((item) => item.category === "restriction").length, 1);
  assert.equal(items.filter((item) => item.category === "equivalence").length, 1);
  assert.equal(items.filter((item) => item.category === "disjoint").length, 1);
  assert.equal(items.filter((item) => item.category === "classExpression").length, 1);
  assert.equal(items.filter((item) => item.category === "property").length, 4);
  assert.equal(items.filter((item) => item.category === "individual").length, 2);
  assert.equal(items.filter((item) => item.category === "import").length, 1);
  assert.equal(ontologyAxioms({}).length, 0);
  assert.equal(ontologyAxioms(null).length, 0);
});

test("formatAxiom reads a restriction, an equivalence and a disjointness the same way the panel does", () => {
  assert.equal(
    formatAxiom({ category: "restriction", onClass: "Person", onProperty: "name", kind: "minCardinality", value: 1 }),
    "restriction Person.name minCardinality 1",
  );
  assert.equal(
    formatAxiom({ category: "restriction", onProperty: "name", kind: "maxCardinality", value: 1 }),
    "restriction name maxCardinality 1",
  );
  assert.equal(
    formatAxiom({ category: "equivalence", left: "Human", right: { op: "class", of: ["Person"] } }),
    "equivalence Human == Person",
  );
  assert.equal(formatAxiom({ category: "disjoint", value: ["Person", "Robot"] }), "disjoint Person, Robot");
  assert.equal(
    formatAxiom({ category: "property", axiom: "subPropertyOf", value: ["knows", "relatedTo"] }),
    "property subPropertyOf knows, relatedTo",
  );
  assert.equal(
    formatAxiom({ category: "import", iri: "https://example.org/base", status: "ok", detail: "" }),
    "import https://example.org/base ok",
  );
  // An entry no category claims still renders something a reader can see.
  assert.match(formatAxiom({ category: "mystery", x: 1 }), /mystery/);
});

test("an axiom is found through the text the panel shows for it", () => {
  const model = {
    axioms: {
      restrictions: [{ onClass: "Person", onProperty: "birthDate", kind: "maxCardinality", value: 1 }],
      disjoints: [["Person", "Robot"]],
    },
  };
  assert.deepEqual(
    ontologyFilter(model, "birthdate").axioms.map(formatAxiom),
    ["restriction Person.birthDate maxCardinality 1"],
  );
  assert.equal(ontologyFilter(model, "robot").axioms.length, 1);
  assert.deepEqual(ontologyFilter(model, "zzz").axioms, []);
  // A model without an axiom section answers an empty list, not undefined.
  assert.deepEqual(ontologyFilter({ classes: [] }, "x").axioms, []);
});


/* ---------------------------------------------------------------- 公理的人读骨架 */

//: 测试用的翻译函数。真正的词表在 app.js 的 DICT 里 —— 这里只钉「哪个变量填进哪一格」。
const WORDS = {
  "ontology.axiom.raw": "（{raw}）",
  "ontology.axiom.owner": "{owner} 的 {clause}",
  "ontology.axiom.cardinality": "恰好有 {n} 个{filler}",
  "ontology.axiom.someValuesFrom": "至少要指向一个 {filler}",
  "ontology.axiom.allValuesFrom": "只能取 {filler}",
  "ontology.axiom.hasValue": "取值为 {value}",
  "ontology.axiom.subPropertyOf": "{sub} 是 {sup} 的子属性",
  "ontology.axiom.inverseOf": "{a} 与 {b} 互为逆属性",
  "ontology.axiom.chains": "{property} 由属性链推出：{chain}",
  "ontology.axiom.sameAs": "{a} 与 {b} 是同一个个体",
  "ontology.axiom.char.transitive": "传递属性",
  "ontology.axiom.expr.unionOf": "{owner} 是以下各项的并集：{list}",
  "ontology.axiom.expr.intersectionOf": "{owner} 是以下各项的交集：{list}",
  "ontology.axiom.expr.complementOf": "{owner} 是 {list} 的补集",
  "ontology.axiom.expr.oneOf": "{owner} 只能取以下个体之一：{list}",
  "ontology.axiom.expr.disjointUnionOf": "{owner} 是以下各项的互斥并集：{list}",
  "ontology.axiom.equivalent": "{left} 等价于 {right}",
  "ontology.axiom.and": "{a} 且 {b}",
  "ontology.axiom.or": "{a} 或 {b}",
  "ontology.axiom.disjointPair": "{a} 与 {b} 互不相交",
  "ontology.axiom.disjointGroup": "互不相交：{list}（两两之间）",
  "ontology.axiom.listSep": "、",
  "ontology.axiom.characteristic": "{property} 是{kind}",
  "ontology.axiom.char.functional": "函数属性（每个主体至多一个值）",
  "ontology.axiom.differentFrom": "{a} 与 {b} 是不同个体",
  "ontology.axiom.import": "导入 {iri}：{status}",
  "ontology.axiom.import.ok": "已跟随",
};
const t = (key, vars) => {
  const template = WORDS[key] ?? key;
  if (!vars) return template;
  return template.replace(/\{(\w+)\}/g, (whole, name) =>
    Object.prototype.hasOwnProperty.call(vars, name) ? String(vars[name]) : whole,
  );
};

const AXIOM_MODEL = {
  classes: [
    { id: "Declaration", label: "声明", description: "", parents: [], slots: ["hasTier"] },
    { id: "Tier", label: "档位", description: "", parents: [], slots: [] },
    { id: "Policy", label: "策略", description: "", parents: [], slots: [] },
  ],
  slots: [
    { id: "hasTier", label: "所属档位", description: "声明落在哪一档", range: "Tier" },
    { id: "exposes", label: "暴露", description: "", range: "Tier" },
  ],
  enums: [],
  individuals: [],
  axioms: {
    restrictions: [
      { onClass: "Declaration", onProperty: "hasTier", kind: "cardinality", value: 1, filler: null },
    ],
    disjoints: [["Declaration", "Tier"], ["Declaration", "Policy"], ["Tier", "Policy"]],
    propertyAxioms: { characteristics: [{ property: "hasTier", kind: "functional" }] },
    individualAxioms: { differentFrom: [["read", "act"]] },
    imports: [{ iri: "https://example.org/base", status: "ok", detail: "" }],
  },
};

const lookupsOf = (model) => ({
  classById: new Map((model.classes || []).map((item) => [item.id, item])),
  slotById: new Map((model.slots || []).map((item) => [item.id, item])),
  individualById: new Map((model.individuals || []).map((item) => [item.id, item])),
});

test("describeAxiom reads a restriction as a sentence, keeping the label, the id and the OWL word", () => {
  const [restriction] = ontologyAxioms(AXIOM_MODEL).filter((item) => item.category === "restriction");
  assert.equal(
    describeAxiom(restriction, lookupsOf(AXIOM_MODEL), t),
    "声明 (Declaration) 的 所属档位 (hasTier) 恰好有 1 个（cardinality 1）",
  );
});

test("describeAxiom reads an equivalence through its class expression", () => {
  const equivalence = {
    category: "equivalence",
    left: "Human",
    right: {
      op: "intersectionOf",
      of: [
        { op: "class", of: ["Person"] },
        { op: "class", of: ["Agent"] },
      ],
    },
  };
  assert.equal(describeAxiom(equivalence, lookupsOf({}), t), "Human 等价于 Person 且 Agent（equivalence）");
});

test("describeAxiom reads a property characteristic and an individual axiom", () => {
  const items = ontologyAxioms(AXIOM_MODEL);
  const characteristic = items.find((item) => item.category === "property");
  assert.equal(
    describeAxiom(characteristic, lookupsOf(AXIOM_MODEL), t),
    "所属档位 (hasTier) 是函数属性（每个主体至多一个值）（functional）",
  );
  const different = items.find((item) => item.category === "individual");
  assert.equal(describeAxiom(different, lookupsOf(AXIOM_MODEL), t), "read 与 act 是不同个体（differentFrom）");
});

test("describeAxiom falls back to formatAxiom for an axiom it does not know", () => {
  const mystery = { category: "mystery", x: 1 };
  assert.equal(describeAxiom(mystery, lookupsOf({}), t), formatAxiom(mystery));
  assert.equal(
    describeAxiom({ category: "import", iri: "https://example.org/base", status: "ok", detail: "" }, lookupsOf({}), t),
    "导入 https://example.org/base：已跟随",
  );
});

test("an axiom is found by the label of a class or slot it references", () => {
  // 页面上写的是「所属档位」，公理里写的是 hasTier：搜标签也该找得到（与后端同一把尺子）。
  // 两条公理引用 hasTier（约束 + 函数属性）：两条都该被找到。
  const bySlotLabel = ontologyFilter(AXIOM_MODEL, "所属档位").axioms;
  assert.deepEqual(bySlotLabel.map((item) => item.category).sort(), ["property", "restriction"]);
  // id 照样搜得到，并且是同一批（标签只是多一条命中路径，不是另一套判据）。
  assert.equal(ontologyFilter(AXIOM_MODEL, "hasTier").axioms.length, bySlotLabel.length);
  // 类的标签也能命中引用了它的公理：Policy 只出现在两对 disjoint 里。
  const byClassLabel = ontologyFilter(AXIOM_MODEL, "策略").axioms;
  assert.equal(byClassLabel.length, 2);
  assert.ok(byClassLabel.every((item) => item.category === "disjoint"));
  // 描述也算（槽位的 description 也经同一个 label 表解析）。
  assert.ok(
    ontologyFilter(AXIOM_MODEL, "声明落在哪一档").axioms.some((item) => item.category === "restriction"),
  );
});

const pair = (a, b) => ({ category: "disjoint", value: [a, b] });

test("a pairwise-disjoint clique collapses into one line", () => {
  const items = ontologyAxioms(AXIOM_MODEL).filter((item) => item.category === "disjoint");
  const groups = axiomGroups(items);
  const disjoint = groups.find((group) => group.category === "disjoint");
  assert.equal(disjoint.entries.length, 1);
  assert.deepEqual(disjoint.entries[0].members, ["Declaration", "Policy", "Tier"]);
  assert.equal(disjoint.entries[0].items.length, 3);
  assert.equal(
    describeAxiomEntry(disjoint.entries[0], lookupsOf(AXIOM_MODEL), t),
    "互不相交：声明 (Declaration)、策略 (Policy)、档位 (Tier)（两两之间）",
  );
});

test("a chain of disjointness is not a clique and stays one line per pair", () => {
  // A—B—C 连通，但 A 与 C 并不互斥：按连通性合并就是说谎。
  const entries = axiomGroups([pair("A", "B"), pair("B", "C")]).find(
    (group) => group.category === "disjoint",
  ).entries;
  assert.equal(entries.length, 2);
  assert.deepEqual(
    entries.map((entry) => entry.members),
    [
      ["A", "B"],
      ["B", "C"],
    ],
  );
});

test("a clique that loses one edge to a filter falls back to pairs", () => {
  // 搜索把三对滤掉一对时，剩下的不再是完全图。
  const filtered = ontologyFilter(AXIOM_MODEL, "Tier").axioms.filter((item) => item.category === "disjoint");
  const entries = axiomGroups(filtered).find((group) => group.category === "disjoint").entries;
  assert.ok(entries.every((entry) => entry.members.length <= 2));
  assert.equal(entries.length, 2);
  assert.deepEqual(
    entries.map((entry) => entry.members),
    [
      ["Declaration", "Tier"],
      ["Policy", "Tier"],
    ],
  );
});

test("a pairwise disjoint outside a clique is read as a sentence", () => {
  const sentence = describeAxiom(pair("A", "B"), lookupsOf({}), t);
  assert.equal(sentence, "A 与 B 互不相交（disjoint）");
  // 单独一对走 describeAxiomEntry 也是同一句（members 只有两个，没有合组）。
  const entries = axiomGroups([pair("A", "B")]).find((group) => group.category === "disjoint")
    .entries;
  assert.equal(entries.length, 1);
  assert.equal(describeAxiomEntry(entries[0], lookupsOf({}), t), sentence);
});

test("a self-loop disjointness is kept as one line instead of vanishing", () => {
  // owl:disjointWith 指向自己：没法与别人成对，但也不能吞掉（后端仍会列出这一条）。
  const loop = pair("A", "A");
  const entries = axiomGroups([loop, pair("A", "B")]).find(
    (group) => group.category === "disjoint",
  ).entries;
  assert.equal(entries.length, 2);
  const selfLoop = entries.find((entry) => entry.items.includes(loop));
  assert.ok(selfLoop, "the self-loop entry is kept");
  // 钉住人看到的那一行（不靠 members 的内部约定认它）。
  assert.equal(describeAxiomEntry(selfLoop, lookupsOf({}), t), "A 与 A 互不相交（disjoint）");
  assert.deepEqual(entries.find((entry) => entry !== selfLoop).members, ["A", "B"]);
});

test("a someValuesFrom restriction is read as 'at least one filler'", () => {
  // 具名类的 filler 是裸字符串（parse.py 的 _filler_name）—— 名字照样要解析出 label。
  const named = {
    category: "restriction",
    onClass: "Declaration",
    onProperty: "exposes",
    kind: "someValuesFrom",
    value: null,
    filler: "Tier",
  };
  assert.equal(
    describeAxiom(named, lookupsOf(AXIOM_MODEL), t),
    "声明 (Declaration) 的 暴露 (exposes) 至少要指向一个 档位 (Tier)（someValuesFrom Tier）",
  );
  // bnode filler 是嵌套表达式（unionOf 之类的）：走 describeExpression 的递归。
  const nested = { ...named, filler: { op: "unionOf", of: ["Tier", { op: "class", of: ["Policy"] }] } };
  assert.equal(
    describeAxiom(nested, lookupsOf(AXIOM_MODEL), t),
    "声明 (Declaration) 的 暴露 (exposes) 至少要指向一个 档位 (Tier) 或 策略 (Policy)"
      + "（someValuesFrom unionOf(Tier, Policy)）",
  );
});

test("allValuesFrom and hasValue restrictions read their filler through the same lookup", () => {
  const lookups = lookupsOf(AXIOM_MODEL);
  const only = {
    category: "restriction",
    onClass: "Declaration",
    onProperty: "exposes",
    kind: "allValuesFrom",
    value: null,
    filler: "Tier",
  };
  assert.equal(
    describeAxiom(only, lookups, t),
    "声明 (Declaration) 的 暴露 (exposes) 只能取 档位 (Tier)（allValuesFrom Tier）",
  );
  // hasValue 的取值可以是字面量（查不到就原样写出来）。
  const value = {
    category: "restriction",
    onClass: "Declaration",
    onProperty: "hasTier",
    kind: "hasValue",
    value: null,
    filler: "read",
  };
  assert.equal(
    describeAxiom(value, lookups, t),
    "声明 (Declaration) 的 所属档位 (hasTier) 取值为 read（hasValue read）",
  );
});

test("a class expression is read through its template, and its members resolve to labels", () => {
  const lookups = lookupsOf(AXIOM_MODEL);
  const intersection = {
    category: "classExpression",
    id: "Declaration",
    op: "intersectionOf",
    of: [{ op: "class", of: ["Policy"] }, { op: "class", of: ["Tier"] }],
  };
  assert.equal(
    describeAxiom(intersection, lookups, t),
    "声明 (Declaration) 是以下各项的交集：策略 (Policy)、档位 (Tier)（intersectionOf）",
  );
  // disjointUnionOf 的 of 是成员名（字符串，parse.py:973）—— 同样解析出 label。
  const disjointUnion = {
    category: "classExpression",
    id: "Declaration",
    op: "disjointUnionOf",
    of: ["Policy", "Tier"],
  };
  assert.equal(
    describeAxiom(disjointUnion, lookups, t),
    "声明 (Declaration) 是以下各项的互斥并集：策略 (Policy)、档位 (Tier)（disjointUnionOf）",
  );
  // 认不得的 op：退回通用写法（不印出键名，也不吞掉这一条）。
  const unknown = { category: "classExpression", id: "Declaration", op: "mysteryOp", of: ["Tier"] };
  assert.equal(
    describeAxiom(unknown, lookups, t),
    "声明 (Declaration) mysteryOp(档位 (Tier))（mysteryOp）",
  );
});

test("a class expression member that is an individual resolves through the individual table", () => {
  // oneOf 的成员是个体：{op:"class"} 里的 id 在类表里查不到，要去个体表里找 label。
  const lookups = lookupsOf({
    classes: AXIOM_MODEL.classes,
    slots: [],
    individuals: [{ id: "read", label: "只读档", classes: ["Tier"], fields: [] }],
  });
  const expression = {
    category: "classExpression",
    id: "Declaration",
    op: "oneOf",
    of: [{ op: "class", of: ["read"] }],
  };
  assert.equal(
    describeAxiom(expression, lookups, t),
    "声明 (Declaration) 只能取以下个体之一：只读档 (read)（oneOf）",
  );
});

test("property and individual axioms past the first branch keep their sentence", () => {
  const lookups = lookupsOf(AXIOM_MODEL);
  assert.equal(
    describeAxiom({ category: "property", axiom: "subPropertyOf", value: ["hasTier", "exposes"] }, lookups, t),
    "所属档位 (hasTier) 是 暴露 (exposes) 的子属性（subPropertyOf）",
  );
  assert.equal(
    describeAxiom({ category: "property", axiom: "inverseOf", value: ["hasTier", "exposes"] }, lookups, t),
    "所属档位 (hasTier) 与 暴露 (exposes) 互为逆属性（inverseOf）",
  );
  assert.equal(
    describeAxiom(
      { category: "property", axiom: "chains", value: { property: "hasTier", chain: ["exposes", "hasTier"] } },
      lookups,
      t,
    ),
    "所属档位 (hasTier) 由属性链推出：暴露 (exposes) + 所属档位 (hasTier)（property chains）",
  );
  // 不止 functional 一种特征：其它 kind 也从词表里取词。
  assert.equal(
    describeAxiom(
      { category: "property", axiom: "characteristics", value: { property: "hasTier", kind: "transitive" } },
      lookups,
      t,
    ),
    "所属档位 (hasTier) 是传递属性（transitive）",
  );
  assert.equal(
    describeAxiom({ category: "individual", axiom: "sameAs", value: ["read", "act"] }, lookups, t),
    "read 与 act 是同一个个体（sameAs）",
  );
});

test("the axiom search text is rebuilt when the label tables change", () => {
  // 同一份 axioms 对象、换了一张类表：缓存若只看 axioms，就会把上一次的空结果当答案。
  const axioms = { disjoints: [["Declaration", "Tier"]] };
  const bare = { classes: [], slots: [], enums: [], individuals: [], axioms };
  assert.equal(ontologyFilter(bare, "声明").axioms.length, 0);
  const labeled = {
    classes: [{ id: "Declaration", label: "声明", description: "", parents: [], slots: [] }],
    slots: [],
    enums: [],
    individuals: [],
    axioms,
  };
  assert.equal(ontologyFilter(labeled, "声明").axioms.length, 1);
});

test("every word ontology.js asks for is defined in both DICTs of app.js", () => {
  // 词表只有 app.js 的 DICT 一份；少一个键，页面不会报错，只会把人话印成键名。
  const keys = axiomWords(WEB);
  const app = readFileSync(join(WEB, "app.js"), "utf-8");
  // 中文 / 英文两张词表各写一遍：拆开分别查 —— 同一张表里写两遍不算数
  const match = /\n {2}en: \{\r?\n/.exec(app);
  assert.ok(match, "app.js 的 DICT 里应该能分出 zh / en 两张表");
  const boundary = match.index;
  // zh 从 zh: { 起算（文件头部的注释/代码里不该混进来）
  const zhStart = /\n {2}zh: \{\r?\n/.exec(app);
  assert.ok(zhStart, "app.js 的 DICT 里应该有 zh: {");
  // en 表要到 DICT 的收尾 `};` 为止：后面全是代码（t("…") 也会撞上同名键）。
  const end = app.indexOf("\n};", boundary);
  assert.ok(end > boundary, "app.js 的 DICT 应该以 }; 收尾");
  const dicts = [
    ["zh", app.slice(zhStart.index, boundary)],
    ["en", app.slice(boundary, end)],
  ];
  const missing = [];
  for (const [lang, dict] of dicts) {
    for (const key of keys) {
      if (!dict.includes(`"${key}"`)) missing.push(`${key}@${lang}`);
    }
  }
  assert.deepEqual(missing, []);
});

test("axioms are grouped by category in a fixed order, and an unknown one is still shown", () => {
  const groups = axiomGroups([...ontologyAxioms(AXIOM_MODEL), { category: "mystery", x: 1 }]);
  assert.deepEqual(
    groups.map((group) => group.category),
    ["restriction", "disjoint", "property", "individual", "import", ""],
  );
  assert.equal(groups[groups.length - 1].entries.length, 1);
  assert.deepEqual(axiomGroups([]), []);
  assert.deepEqual(axiomGroups(null), []);
});
