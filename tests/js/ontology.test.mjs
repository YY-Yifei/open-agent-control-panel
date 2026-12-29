/* `ontologyFilter` —— 查看器的搜索框与 `panel_get_agent_ontology` 共用的那一把尺子。
 *
 * 它存在只为一件事：同一个 q，页面与工具必须给出同一个答案。所以这里钉的是
 * 「两边都按什么匹配」：空查询不过滤、大小写不敏感、类能按自己的槽位被搜到、
 * 槽位按 range 也能搜到、枚举按取值也能搜到。
 */

import test from "node:test";
import assert from "node:assert/strict";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "src", "oacp", "web");
const { formatAxiom, ontologyAxioms, ontologyFilter } = await import(
  pathToFileURL(join(WEB, "ontology.js")).href,
);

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
