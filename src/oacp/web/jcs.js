/* jcs.js — RFC 8785 canonical JSON, in the browser.
 *
 * There is already one implementation of this in the repo (`oacp/adp/jcs.py`)
 * and now there is a second one, because a human post is signed **in the
 * browser**: the private key never leaves it, so the bytes it signs have to be
 * the bytes the server recomputes. Two implementations of a canonical form is
 * exactly the kind of thing that drifts quietly and fails with
 * `INVALID_SIGNATURE` on someone else's machine, so both sides read the same
 * fixture: `tests/fixtures/jcs_vectors.json` (Python in
 * `tests/test_community_crypto.py`, JavaScript in `tests/js/jcs.test.mjs`).
 *
 * Three rules, and only the third is easy to get wrong:
 *
 *   keys     sorted by UTF-16 code units — `a < b` in JavaScript *is* that
 *            comparison, so the language's own operator does the job;
 *   strings  `JSON.stringify` escapes exactly what RFC 8785 asks (shortcuts for
 *            \b \t \n \f \r, \u00XX for the rest of the C0 range, nothing for
 *            everything else) and never escapes non-ASCII;
 *   numbers  ECMAScript `Number::toString`, which is `String(value)` — this is
 *            the one place the Python side only *approximates*, because it has
 *            to reproduce JavaScript's algorithm in Python.
 */

/**
 * Refuse half a surrogate pair: `"\ud83d"` on its own.
 *
 * ES2019 `JSON.stringify` is *well-formed*: it escapes a lone surrogate instead of
 * failing, so without this the browser would sign bytes that `oacp.adp.jcs` refuses
 * by name — and the user would only learn it from a `400 BAD_BODY` after signing.
 * The whole point of this file is that the two implementations never disagree.
 */
function wellFormed(text) {
  for (let index = 0; index < text.length; index += 1) {
    const unit = text.charCodeAt(index);
    if (unit >= 0xd800 && unit <= 0xdbff) {
      const low = text.charCodeAt(index + 1);
      if (!(low >= 0xdc00 && low <= 0xdfff)) {
        throw new TypeError("JCS: not well-formed Unicode (lone high surrogate)");
      }
      index += 1;
    } else if (unit >= 0xdc00 && unit <= 0xdfff) {
      throw new TypeError("JCS: not well-formed Unicode (lone low surrogate)");
    }
  }
  return text;
}

/** Compare two strings by UTF-16 code unit — JavaScript's own `<` on strings. */
function byCodeUnit(a, b) {
  if (a === b) return 0;
  return a < b ? -1 : 1;
}

function scalar(value) {
  if (value === null) return "null";
  switch (typeof value) {
    case "boolean":
      return value ? "true" : "false";
    case "string":
      return JSON.stringify(wellFormed(value));
    case "number":
      if (!Number.isFinite(value)) {
        throw new TypeError("JCS: NaN and Infinity are not JSON numbers");
      }
      return String(value);
    default:
      throw new TypeError(`JCS: ${typeof value} is not a JSON value`);
  }
}

function canonical(value) {
  if (value === null || typeof value !== "object") return scalar(value);
  // `Array.from`, not `map`: `map` skips holes, and `join` renders them as empty
  // strings, so `[,,1]` would come out as `[,,1]` — not JSON at all. With `Array.from`
  // the hole reaches `canonical` as `undefined` and is refused by name.
  if (Array.isArray(value)) return "[" + Array.from(value, (item) => canonical(item)).join(",") + "]";
  // Only plain objects are JSON objects. Without this, `new Date()`, a `Map`, a
  // `Uint8Array` or a boxed `String` canonicalizes to `{}` — silently, and
  // differently from the Python side, which accepts a `Mapping` and refuses the rest.
  const proto = Object.getPrototypeOf(value);
  if (proto !== Object.prototype && proto !== null) {
    throw new TypeError("JCS: " + Object.prototype.toString.call(value) + " is not a JSON value");
  }
  const keys = Object.keys(value).sort(byCodeUnit);
  for (const key of keys) wellFormed(key);
  return "{" + keys.map((key) => JSON.stringify(key) + ":" + canonical(value[key])).join(",") + "}";
}

/**
 * The RFC 8785 text for `value`.
 *
 * Refuses anything JSON cannot spell rather than stringifying it into something
 * that would silently differ from the other implementation.
 */
export function canonicalJson(value) {
  return canonical(value);
}

/** The same text as UTF-8 bytes — what a signature is actually taken over. */
export function canonicalBytes(value) {
  return new TextEncoder().encode(canonicalJson(value));
}
