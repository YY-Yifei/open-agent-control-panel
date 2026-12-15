/* One closed loop across the language boundary: sign here, verify there.
 *
 * Called by `tests/test_community_js.py` (pytest), not by `node --test`. The
 * point is not that JavaScript can sign — it is that the bytes this page signs
 * are the bytes the server recomputes, and that the server accepts the result as
 * a post. Everything the page does up to «POST» happens here, unchanged: the same
 * `jcs.js`, the same `community.js`, WebCrypto's ES256.
 *
 * Output: one JSON object on stdout. Nothing here touches the network.
 */

import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const WEB = join(HERE, "..", "..", "src", "oacp", "web");

if (!globalThis.crypto) globalThis.crypto = (await import("node:crypto")).webcrypto;

const { generateIdentity, humanFields, signRequest, signingInput } = await import(
  pathToFileURL(join(WEB, "community.js")).href
);

const body = process.argv[2] ?? "hello from the browser";
const kid = process.argv[3] ?? "";
const inReplyTo = process.argv[4] ?? null;

const identity = await generateIdentity(kid);
const fields = humanFields(identity.jwk, { body, inReplyTo });
const request = await signRequest(identity, fields);
const signedBytes = signingInput(request);

process.stdout.write(
  JSON.stringify({
    jwk: identity.jwk,
    kid: identity.kid,
    request,
    // The exact bytes the browser signed, base64 — so the Python side can compare
    // them with its own recomputation instead of trusting the signature alone.
    signed: Buffer.from(signedBytes).toString("base64"),
    canonical: Buffer.from(signedBytes).toString("utf8"),
  }),
);
