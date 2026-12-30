/* 公理人读骨架用到的词（`ontology.axiom.*`）：两个测试共用一份。
 *
 * 这把尺子从 `ontology.js` 里所有 `"ontology.axiom…"` 字面量扫出来，再加模板拼出来的那些。
 * 抄两遍的坏处是：`ontology.js` 多要一个词，一边的守卫绿、另一边的守卫还在睡。
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

export function axiomWords(webDir) {
  const source = readFileSync(join(webDir, "ontology.js"), "utf-8");
  const keys = new Set();
  // 所有 `"ontology.axiom.…"` 字面量都算数（不只是 t("…") 直接写的）：
  // 先存进变量的键（`const key = … ? "ontology.axiom.sameAs" : …`）也要能扫到。
  for (const match of source.matchAll(/"(ontology\.axiom\.[\w.]+)"/g)) keys.add(match[1]);
  // 模板拼出来的键（源码里只有前缀，字面量拼不出来）：把 ontology.js 能拼出的取值列全。
  for (const kind of ["minCardinality", "maxCardinality", "cardinality"]) {
    keys.add(`ontology.axiom.${kind}`);
  }
  for (const op of ["unionOf", "intersectionOf", "complementOf", "oneOf", "disjointUnionOf"]) {
    keys.add(`ontology.axiom.expr.${op}`);
  }
  for (const kind of [
    "functional",
    "inverseFunctional",
    "transitive",
    "symmetric",
    "asymmetric",
    "reflexive",
    "irreflexive",
  ]) {
    keys.add(`ontology.axiom.char.${kind}`);
  }
  for (const status of ["ok", "error", "unfollowed"]) keys.add(`ontology.axiom.import.${status}`);
  return keys;
}
