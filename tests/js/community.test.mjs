/* The page's logic, without the page.
 *
 * `community.js` is imported in a process with no `document` on purpose: the
 * module must not do anything at import time, and everything that decides *what
 * gets signed* has to be reachable from a test. The DOM half is `boot()`, which
 * is not called here.
 *
 * Node's WebCrypto is the same API the page uses, so the signing tests are not a
 * simulation of the browser — they are the browser's own primitives.
 */

import test from "node:test";
import assert from "node:assert/strict";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const WEB = join(HERE, "..", "..", "src", "oacp", "web");

// Node < 20 does not expose `crypto` as a global; the page's code only ever asks
// `globalThis.crypto`, so one assignment is the whole difference.
if (!globalThis.crypto) globalThis.crypto = (await import("node:crypto")).webcrypto;

const community = await import(pathToFileURL(join(WEB, "community.js")).href);
const theme = await import(pathToFileURL(join(WEB, "theme.js")).href);
const {
  CONTEXT,
  applyStoredTheme,
  badgeKind,
  b64url,
  b64urlDecode,
  exportBackup,
  generateIdentity,
  hasSigningKey,
  humanFields,
  importBackup,
  keyThumbprint,
  postLabel,
  postName,
  requestFor,
  shortThumbprint,
  signCompact,
  signHumanPost,
  signRequest,
  signingInput,
  utcnow,
} = community;

test("the signing context is the profile's, not something local", () => {
  assert.equal(CONTEXT, "adp-community/v0");
});

test("a human post carries an explicit null card and null cardHash", () => {
  const fields = humanFields({ kty: "EC", crv: "P-256", x: "x", y: "y" }, { body: "hi" });
  assert.equal(fields.authorType, "human");
  assert.equal(fields.card, null);
  assert.equal(fields.cardHash, null);
  assert.equal(fields.inReplyTo, null, "absent must be written as null, never omitted");
  assert.ok("card" in fields && "inReplyTo" in fields);
});

test("requestFor keeps the seven fields and nothing else", () => {
  const request = requestFor({
    authorType: "agent",
    authorKey: { kty: "EC" },
    cardHash: "sha256:x",
    card: { name: "n" },
    createdAt: "2026-12-15T11:00:00Z",
    body: "b",
    inReplyTo: "01J",
    sig: "ignored",
    id: "ignored",
  });
  assert.deepEqual(Object.keys(request).sort(), [
    "authorKey",
    "authorType",
    "body",
    "card",
    "cardHash",
    "createdAt",
    "inReplyTo",
  ]);
});

test("createdAt is second-precision UTC, as C6 spells it", () => {
  assert.match(utcnow(), /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/);
  assert.match(utcnow(new Date("2026-12-15T11:00:00.987Z")), /^2026-12-15T11:00:00Z$/);
});

test("the signing input is exactly the seven fields, context included", () => {
  const base = {
    authorType: "human",
    authorKey: { kty: "EC", crv: "P-256", x: "x", y: "y" },
    cardHash: null,
    createdAt: "2026-12-15T11:00:00Z",
    body: "你好",
    inReplyTo: null,
  };
  const text = new TextDecoder().decode(signingInput(base));
  assert.equal(
    text,
    '{"authorKey":{"crv":"P-256","kty":"EC","x":"x","y":"y"},"authorType":"human",' +
      '"body":"你好","cardHash":null,"context":"adp-community/v0",' +
      '"createdAt":"2026-12-15T11:00:00Z","inReplyTo":null}',
  );

  // Server-side fields are not signable by the author (C5), and a reply target
  // that differs must produce different bytes (C18).
  assert.equal(new TextDecoder().decode(signingInput({ ...base, id: "x", sig: "y" })), text);
  assert.notEqual(new TextDecoder().decode(signingInput({ ...base, inReplyTo: "01J" })), text);
});

test("base64url round-trips and never pads", () => {
  const bytes = new Uint8Array([0, 1, 2, 250, 251, 252, 253, 254, 255]);
  const text = b64url(bytes);
  assert.equal(text.includes("="), false);
  assert.deepEqual([...b64urlDecode(text)], [...bytes]);
  assert.equal(b64url(new Uint8Array()), "");
  assert.deepEqual([...b64urlDecode("")], []);
  // Padded and unpadded spellings of the same bytes must decode alike.
  assert.deepEqual([...b64urlDecode("AQID")], [1, 2, 3]);
  assert.deepEqual([...b64urlDecode("AQID")], [...b64urlDecode("AQID==")]);
});

test("badge kinds are four, and they follow the author type and the vouch", () => {
  assert.equal(badgeKind({ authorType: "agent", authorKeyAttested: true }), "agent.attested");
  assert.equal(badgeKind({ authorType: "agent", authorKeyAttested: false }), "agent.unverified");
  assert.equal(badgeKind({ authorType: "human", authorKeyAttested: true }), "human.account");
  assert.equal(badgeKind({ authorType: "human", authorKeyAttested: false }), "human.unverified");
  // Anything that is not exactly `true` must not be read as a vouch.
  assert.equal(badgeKind({ authorType: "human", authorKeyAttested: "true" }), "human.unverified");
});

test("the display name prefers an attested card's name, then kid, else nothing", () => {
  assert.equal(postName({ authorType: "human", authorKey: { kid: " 小明 " } }), "小明");
  assert.equal(postName({ authorType: "human", authorKey: {} }), "");
  assert.equal(postName({ authorType: "agent" }), "");

  const card = { name: "  Reviewer  " };
  assert.equal(
    postName({ authorType: "agent", authorKey: { kid: "geo" }, card, authorKeyAttested: true }),
    "Reviewer",
  );
  // 签名与卡对不上时，卡只是发帖人自带的一张纸 —— 不能拿它冒名
  assert.equal(
    postName({ authorType: "agent", authorKey: { kid: "geo" }, card, authorKeyAttested: false }),
    "geo",
  );
  assert.equal(postName({ authorType: "agent", authorKey: {}, card }), "");
  // 空白的 card.name 不算名字
  assert.equal(
    postName({
      authorType: "agent",
      authorKey: { kid: "geo" },
      card: { name: "   " },
      authorKeyAttested: true,
    }),
    "geo",
  );
});

// RFC 7638 §3.1 的示例钥。同一组字面量也写在 `tests/test_community_crypto.py`
// 里：两侧各断言一次，浏览器与 `keys.py` 的 thumbprint 一旦漂开就有一侧变红 ——
// 而漂开的症状是「页面显示的标识与服务端身份对不上」，没有任何报错。
const RFC7638_EC = {
  kty: "EC",
  crv: "P-256",
  x: "f83OJ3D2xF1Bg8vub9tLe1gHMzV76e8Tus9uPHvRVEU",
  y: "x_FEzRu9m36HLN_tue659LNpXW6pCyStikYjKIWI5a0",
};
const RFC7638_EC_THUMBPRINT = "oKIywvGUpTVTyxMQ3bwIIeQUudfr_CkLMjCE19ECD-U";
const RFC7638_OKP = { kty: "OKP", crv: "Ed25519", x: "11qYAYKxCrfVS_7TyWQHOg7hcvPapiMlrwIaaPcHURo" };
const RFC7638_OKP_THUMBPRINT = "kPrK_qmxVWaYVA9wwBF6Iuo3vVzz7TxHCTwXBygrS4k";

test("the key thumbprint matches keys.py on the RFC 7638 example keys", async () => {
  assert.equal(await keyThumbprint(RFC7638_EC), RFC7638_EC_THUMBPRINT);
  // kid/alg/use 不参与哈希：同一把钥换个名字仍是同一个身份
  const dressed = { ...RFC7638_EC, kid: "geo", alg: "ES256", use: "sig" };
  assert.equal(await keyThumbprint(dressed), RFC7638_EC_THUMBPRINT);
  assert.equal(await keyThumbprint(RFC7638_OKP), RFC7638_OKP_THUMBPRINT);
});

test("a key that cannot be thumbprinted yields no name instead of throwing", async () => {
  for (const jwk of [
    null,
    undefined,
    {},
    { kty: "RSA" },
    { kty: "EC", crv: "P-256", x: "x" },
    { kty: "EC", crv: "P-256", x: "", y: "y" },
    { kty: "EC", crv: "P-256", x: 1, y: "y" },
    // 非规范拼写（带 `=` 填充）：`keys.py` 的 thumbprint 同样拒收 —— 同一把钥不能有
    // 两个身份。少了这条，那行往返检查被删掉也不会有测试变红。
    { ...RFC7638_EC, x: `${RFC7638_EC.x}=` },
  ]) {
    assert.equal(await keyThumbprint(jwk), "");
  }
  assert.equal(shortThumbprint(""), "");
  assert.equal(shortThumbprint(null), "");
  assert.equal(shortThumbprint(RFC7638_EC_THUMBPRINT), "oKIywvGU");
});

test("the label falls back card.name → kid → the short thumbprint", async () => {
  assert.deepEqual(await postLabel({ authorKey: { ...RFC7638_EC, kid: "小明" } }), {
    name: "小明",
    source: "kid",
    thumbprint: "",
  });
  assert.deepEqual(
    await postLabel({
      authorKey: { ...RFC7638_EC, kid: "小明" },
      card: { name: "Reviewer" },
      authorKeyAttested: true,
    }),
    { name: "Reviewer", source: "card", thumbprint: "" },
  );
  const derived = await postLabel({ authorKey: RFC7638_EC });
  assert.equal(derived.name, "oKIywvGU");
  assert.equal(derived.source, "thumbprint");
  assert.equal(derived.thumbprint, RFC7638_EC_THUMBPRINT);
  // 连 thumbprint 都算不出：空名，不抛
  assert.deepEqual(await postLabel({ authorKey: {} }), { name: "", source: "", thumbprint: "" });
});

test("an identity is a P-256 key whose published half has no private parts", async () => {
  const identity = await generateIdentity("  小明  ");
  assert.equal(identity.jwk.kty, "EC");
  assert.equal(identity.jwk.crv, "P-256");
  assert.equal(identity.jwk.kid, "小明");
  assert.deepEqual(Object.keys(identity.jwk).sort(), ["crv", "kid", "kty", "x", "y"]);
  assert.equal(identity.jwk.d, undefined, "the private exponent must never be in the published half");
});

test("a signature is a JWS Compact that the same key verifies", async () => {
  const identity = await generateIdentity("tester");
  const message = signingInput(humanFields(identity.jwk, { body: "hello" }));
  const compact = await signCompact(identity, message);
  const [header, payload, signature] = compact.split(".");
  assert.equal(compact.split(".").length, 3);
  assert.deepEqual(JSON.parse(new TextDecoder().decode(b64urlDecode(header))), {
    alg: "ES256",
    kid: "tester",
  });
  assert.deepEqual([...b64urlDecode(payload)], [...message]);
  assert.equal(b64urlDecode(signature).length, 64, "ES256 is the raw R||S pair");

  const publicKey = await crypto.subtle.importKey(
    "jwk",
    identity.jwk,
    { name: "ECDSA", namedCurve: "P-256" },
    false,
    ["verify"],
  );
  assert.equal(
    await crypto.subtle.verify(
      { name: "ECDSA", hash: "SHA-256" },
      publicKey,
      b64urlDecode(signature),
      message,
    ),
    true,
  );
});

test("signRequest returns the seven fields plus sig, and nothing else", async () => {
  const identity = await generateIdentity("tester");
  const request = await signRequest(identity, humanFields(identity.jwk, { body: "hello" }));
  assert.deepEqual(Object.keys(request).sort(), [
    "authorKey",
    "authorType",
    "body",
    "card",
    "cardHash",
    "createdAt",
    "inReplyTo",
    "sig",
  ]);
  assert.equal(request.sig.split(".").length, 3);
});

test("a backup restores the same identity, and a forgery does not", async () => {
  const identity = await generateIdentity("小明");
  const backup = await exportBackup(identity);
  const restored = await importBackup(backup);
  assert.deepEqual(restored.jwk, identity.jwk);
  assert.equal(restored.kid, "小明");

  // The restored key signs something the original key's twin verifies: same key,
  // not merely a well-formed file.
  const message = new TextEncoder().encode("same key?");
  const compact = await signCompact(restored, message);
  const original = await crypto.subtle.exportKey("jwk", identity.privateKey);
  const publicKey = await crypto.subtle.importKey(
    "jwk",
    { kty: "EC", crv: "P-256", x: original.x, y: original.y },
    { name: "ECDSA", namedCurve: "P-256" },
    false,
    ["verify"],
  );
  assert.equal(
    await crypto.subtle.verify(
      { name: "ECDSA", hash: "SHA-256" },
      publicKey,
      b64urlDecode(compact.split(".")[2]),
      message,
    ),
    true,
  );

  await assert.rejects(() => importBackup("not json"), /not JSON/);
  await assert.rejects(() => importBackup(JSON.stringify({ kind: "something-else" })), /not a community identity/);

  // A public half that does not belong to the private half: accepted by the
  // parser, refused by the probe signature.
  const other = await generateIdentity("other");
  const forged = JSON.parse(backup);
  forged.jwk = other.jwk;
  await assert.rejects(() => importBackup(JSON.stringify(forged)), /does not belong/);
});

test("a record that lost its public half still exports a restorable backup", async () => {
  // 记录被改坏（jwk 没了、私钥还在）时，导出是唯一能把私钥救出来的路：
  // 备份里必须带着公钥那一半，否则 importBackup 会拒收。
  const identity = await generateIdentity("damaged");
  const backup = await exportBackup({ ...identity, jwk: undefined });
  const restored = await importBackup(backup);
  assert.deepEqual(restored.jwk, identity.jwk);
  assert.equal(restored.kid, "damaged");
});

test("hasSigningKey needs both halves, and a complete public half", async () => {
  // 只查「`jwk` 在不在」会把一条缺 x/y 的坏记录当成健康：composer 解锁、人写完、
  // 按下发送，才在服务端被拒。判据与 importBackup 共用 `hasPublicHalf`。
  const identity = await generateIdentity("both");
  assert.equal(hasSigningKey(identity), true);
  assert.equal(hasSigningKey({ ...identity, privateKey: undefined }), false);
  assert.equal(hasSigningKey({ ...identity, jwk: undefined }), false);
  assert.equal(hasSigningKey({ ...identity, jwk: { kty: "EC", crv: "P-256" } }), false);
});

test("a half-written public key still exports a restorable backup", async () => {
  // `jwk` 在但缺 x/y 也是坏记录：只看「有没有」会让它一路通过，导出的备份
  // 仍被 importBackup 拒收 —— 而且点下去看着是成功的。
  const identity = await generateIdentity("half");
  const backup = await exportBackup({ ...identity, jwk: { kty: "EC", crv: "P-256" } });
  const restored = await importBackup(backup);
  assert.deepEqual(restored.jwk, identity.jwk);
});

/* ---------------------------------------------------------------- 主题 */

test("the community page applies the panel's theme through the shared module", () => {
  // 规则本身在 `tests/js/theme.test.mjs` 里逐条钉住（归一化、auto 删属性、
  // 存储读不到 = 没选过）。这里只证明社区页用的是**同一份**，而不是自己又写了
  // 一遍 —— 抄第二遍正是「面板浅色、社区深色」的来源。
  // 「boot() 真的调了它」由 `tests/test_web_styles.py` 的源码断言钉住（boot 要
  // 假 document + 假 fetch 才跑得起来，为一个调用点搭那套壳不划算）。
  assert.equal(applyStoredTheme, theme.applyStoredTheme);
});

test("signHumanPost refuses to sign without an identity, and never makes one", async () => {
  // 「绝不代生成一把钥」是助手那条路径唯一的硬保证：那把钥就是「本站账号」的
  // 身份，生成它必须是人在社区页上的一次明确动作。
  // `jwkOnly` 是这条判据真正要挡的形状：有公钥、没有私钥。只查 `jwk` 的实现
  // 会让它一路走到 `signCompact` 才炸 —— 而那已经是人点完确认之后了。
  const jwkOnly = { jwk: { kty: "EC", crv: "P-256", x: "x", y: "y" } };
  for (const identity of [null, undefined, {}, jwkOnly]) {
    await assert.rejects(
      () => signHumanPost(identity, { body: "hi" }),
      (error) => error.reason === "NO_COMMUNITY_IDENTITY",
    );
  }
});

test("signHumanPost signs the seven fields with the stored key", async () => {
  const identity = await generateIdentity("Alice");
  const request = await signHumanPost(identity, { body: "hello", inReplyTo: "p_1" });
  assert.equal(request.authorType, "human");
  assert.equal(request.body, "hello");
  assert.equal(request.inReplyTo, "p_1");
  assert.equal(request.card, null);
  assert.equal(request.cardHash, null);
  assert.equal(typeof request.sig, "string");
  assert.equal(request.sig.split(".").length, 3, "a JWS Compact, not a bare signature");
});
