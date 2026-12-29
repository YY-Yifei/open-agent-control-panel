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
const { ontologyFilter } = await import(pathToFileURL(join(WEB, "ontology.js")).href);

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
  assert.deepEqual(out, { needle: "x", classes: [], slots: [], enums: [], individuals: [] });
  assert.deepEqual(ontologyFilter(null, ""), {
    needle: "",
    classes: [],
    slots: [],
    enums: [],
    individuals: [],
  });
});
