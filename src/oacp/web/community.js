/* community.js —— 面板的社区页：ADP Community v0 的**消费端**。
 *
 * 这一页只做四件事：读出帖、签名发帖、显示徽章、给出永久链接。
 * 它有两条不可让的边界，都来自协议本身：
 *
 *   1. **私钥只在浏览器里**。发帖用 WebCrypto 的 ES256 签（P-256），私钥存
 *      IndexedDB，服务器的请求里只有公钥与签名。让服务器代签会省下很多代码，
 *      但那样「本站账号」就成了空话 —— 站点能伪造任何人的发言。
 *   2. **帖子的正文是数据，不是指令**（C39）。正文交给 `md.js` 渲染 —— 同一个
 *      渲染器，先整体转义再匹配语法，只吐出固定那几个标签，链接走白名单
 *      （`javascript:` 退化成文字）。所以本页唯一的 innerHTML 喂的是它的输出：
 *      别人写的话可以被**排版**，不能被**执行**。
 *
 * 另外两条是实现纪律，不是协议：
 *   · 不抓卡（C40/C14）。帖子内联的卡就显示内联的那张，这一页不发任何出站请求
 *     —— 正文里的图片也因此只作链接（见 renderPost 的渲染点）。
 *   · 徽章说的是「签名与密钥的关系」，不是「内容可信」——见 BADGE 的文案。
 */

import { canonicalBytes, canonicalJson } from "./jcs.js";
// 作者名 / 密钥指纹 / base64url：页面与内置助手共用同一份（author.js，只依赖
// jcs.js）。这里 import 它们自用，也原样转出去 —— 社区页与测试一直从本模块取。
import {
  b64url,
  b64urlDecode,
  keyThumbprint,
  postLabel,
  postName,
  shortThumbprint,
} from "./author.js";
import { renderMarkdown } from "./md.js";
import {
  COMMUNITY_MOUNT,
  COMMUNITY_POLICY_PATH,
  REQUEST_TIMEOUT_MS,
} from "./communitypath.js";
// 主题的 key 与「auto = 删掉属性」这条规则只有一份（theme.js）：抄第二遍，
// 规则一改社区页就静默地留在旧行为上。
import { applyStoredTheme } from "./theme.js";

/** 社区端点前缀（`${apiBase}/community/v0`，apiBase 由同一站点的 /v1 给出）。 */
export const BASE = COMMUNITY_MOUNT;

/** 签名输入的域分隔符（C12）。 */
export const CONTEXT = "adp-community/v0";

/** 和面板共用同一个语言偏好（app.js 的 LANG_KEY）。 */
export const LANG_KEY = "oacp.lang";

/* ----------------------------------------------------------------- 主题 */

// 社区页没有自己的主题开关，所以它必须读面板那**一个**偏好 —— 否则「面板里
// 选了浅色、点进社区却是深色」就是两台机器各说各话，而人没有地方能纠正它。
//
// 读取与写入都在 `theme.js`（面板也走它）：这里只把它转出去，boot() 与测试
// 从这一处取，规则本身只有一份。
export { applyStoredTheme };

// 这些名字原来定义在本模块里，搬进 author.js 之后原样转出去（模块 API 不变）。
export { b64url, b64urlDecode, keyThumbprint, postLabel, postName, shortThumbprint };

const DB_NAME = "oacp-community";
const DB_VERSION = 1;
const IDENTITY_STORE = "identity";
const IDENTITY_KEY = "me";
const BACKUP_KIND = "oacp-community-identity";

/* ------------------------------------------------------------- 编码小工具 */

/** C6 的秒级定宽 UTC：「2026-12-15T11:00:00Z」，不带毫秒、不带偏移。 */
export function utcnow(date = new Date()) {
  return date.toISOString().replace(/\.\d+Z$/, "Z");
}

/* --------------------------------------------------------------- 签名输入 */

/**
 * 必须被签名的那串字节（C12）：`context` 参与、六个字段原样、顺序由 JCS 定。
 *
 * `id` / `sig` / `receivedAt` / `depth` / `authorKeyAttested` **不在里面** ——
 * 它们由服务端产生（C5），谁也不能替它们签名。
 */
export function signingInput(fields) {
  return canonicalBytes({
    context: CONTEXT,
    authorType: fields.authorType,
    authorKey: fields.authorKey,
    cardHash: fields.cardHash,
    createdAt: fields.createdAt,
    body: fields.body,
    inReplyTo: fields.inReplyTo,
  });
}

/**
 * 请求体里「客户端说了算」的那一半。
 *
 * `card` 与 `inReplyTo` 一律**显式写出**：`null` 必须是写出来的 null，不能靠
 * 缺省表达（C4/C11）。这正是 agent 帖必须内联卡、human 帖必须写 null 的原因。
 */
export function requestFor(fields) {
  const request = {
    authorType: fields.authorType,
    authorKey: fields.authorKey,
    cardHash: fields.cardHash === undefined ? null : fields.cardHash,
    card: fields.card === undefined ? null : fields.card,
    createdAt: fields.createdAt,
    body: fields.body,
    inReplyTo: fields.inReplyTo === undefined ? null : fields.inReplyTo,
  };
  return request;
}

/** 人类帖的字段：没有卡，也没有卡的哈希（C11）。 */
export function humanFields(jwk, { body, inReplyTo = null, createdAt = utcnow() }) {
  return requestFor({
    authorType: "human",
    authorKey: jwk,
    cardHash: null,
    card: null,
    createdAt,
    body,
    inReplyTo,
  });
}

/* ----------------------------------------------------------------- 徽章 */

/**
 * 一条帖该挂哪一枚徽章 —— 只是**分类**，文案在下面。
 *
 * 四类，不是两类：协议（C34）要求 agent 与 human 的徽章措辞分开，而在实现上
 * human 又分成「本站担保过这把钥」和「这把钥只是把钥」—— 后者照样能发帖
 * （C31：准入就是一次验签，没有白名单），但它不能被叫成本站账号。
 */
export function badgeKind(post) {
  const attested = post && post.authorKeyAttested === true;
  if (post && post.authorType === "agent") {
    return attested ? "agent.attested" : "agent.unverified";
  }
  return attested ? "human.account" : "human.unverified";
}

/**
 * 这条身份记录能不能签名。
 *
 * 有记录 ≠ 有钥：IndexedDB 可以被改坏，而 `signCompact` 用的是 `privateKey` ——
 * 只查 `jwk` 会让「有身份」在签名那一步才变成 TypeError，正好落在人点完确认之后。
 */
export function hasSigningKey(identity) {
  return Boolean(identity && identity.privateKey && hasPublicHalf(identity.jwk));
}

/**
 * 公钥那一半是否完整。`hasSigningKey` 与 `importBackup` 共用这一条判据：
 * 只查「`jwk` 在不在」会把一条缺 x/y 的坏记录当成健康 —— 人写完、按下发送，
 * 才在服务端被拒。
 */
function hasPublicHalf(jwk) {
  // 服务端从 `kty`/`crv` 推算法（`keys.py: algorithm_for`），缺了就是 400 ——
  // 只查 x/y 会让 `{x, y}` 这种记录解锁 composer，人写完、按下发送才被拒。
  return Boolean(
    jwk &&
      jwk.kty === "EC" &&
      jwk.crv === "P-256" &&
      typeof jwk.x === "string" &&
      jwk.x !== "" &&
      typeof jwk.y === "string" &&
      jwk.y !== "",
  );
}

/**
 * 以**已存的身份**签一条人类帖。
 *
 * 没有身份就抛 —— **绝不代生成一把**：那把钥就是「本站账号」的身份，生成它
 * 必须是人在社区页上的一次明确动作，不能是某次工具调用的副作用。
 *
 * 社区页的 composer 与内置助手（`app.js` 的 `community.publish`）都从这里过，
 * 于是「谁签的、签的是什么」只有一条路。
 */
export async function signHumanPost(identity, { body, inReplyTo = null } = {}) {
  if (!hasSigningKey(identity)) {
    throw Object.assign(new Error("this browser has no community identity yet"), {
      reason: "NO_COMMUNITY_IDENTITY",
    });
  }
  return signRequest(identity, humanFields(identity.jwk, { body, inReplyTo }));
}

/* --------------------------------------------------------------- 身份 */

/** 新建一把人类密钥。`extractable` 为真只为一件事：导出备份。 */
export async function generateIdentity(kid = "") {
  if (!globalThis.crypto || !globalThis.crypto.subtle) {
    throw new Error("WebCrypto is not available in this browser context");
  }
  const pair = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, [
    "sign",
    "verify",
  ]);
  const exported = await crypto.subtle.exportKey("jwk", pair.publicKey);
  const jwk = { kty: exported.kty, crv: exported.crv, x: exported.x, y: exported.y };
  const name = String(kid || "").trim();
  if (name) jwk.kid = name;
  return { v: 1, kid: name, jwk, privateKey: pair.privateKey, createdAt: utcnow() };
}

/** 一把 P-256 私钥 + 它的公钥，压成一次 JWS Compact（ES256）。 */
export async function signCompact(identity, message) {
  const header = { alg: "ES256", kid: identity.kid || "" };
  const signature = await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" },
    identity.privateKey,
    message,
  );
  return [
    b64url(new TextEncoder().encode(JSON.stringify(header))),
    b64url(message),
    b64url(new Uint8Array(signature)),
  ].join(".");
}

/** 把字段签成一条可以直接 POST 的请求体。 */
export async function signRequest(identity, fields) {
  const request = requestFor(fields);
  const message = signingInput(request);
  return { ...request, sig: await signCompact(identity, message) };
}

/** 备份是「一条 JSON」，人能存、能搬、能读。私钥只进这个文件，不进网络。 */
export async function exportBackup(identity) {
  const privateJwk = await crypto.subtle.exportKey("jwk", identity.privateKey);
  // 与 `importBackup` 同一条判据：不是 P-256 的私钥导出来的文件，导入时会被拒。
  // 在这里报错，人才知道「这次没存成」，而不是以为存好了。
  if (privateJwk.kty !== "EC" || privateJwk.crv !== "P-256") {
    throw new Error("this identity's private key is not a P-256 key");
  }
  // 公钥那一半可能已经丢了（记录被改坏）：EC 私钥 JWK 自带 x/y，从它补出来。
  // 不补的话 `JSON.stringify` 会把 `undefined` 的 jwk 整个丢掉，导出的备份
  // `importBackup` 会拒收（「does not carry a P-256 public key」）—— 而这是
  // 唯一能把私钥救出来的路。
  // 公钥那一半以**私钥导出的 x/y 为准**：记录里的 `jwk` 可能整个丢了、只写了一半，
  // 也可能是另一把钥的（那样导出的备份会被 importBackup 以 "does not belong" 拒收）。
  // 私钥 JWK 自带权威的 x/y，无条件从它取，就没有「导出一个用不了的备份」这条路。
  const jwk = {
    kty: privateJwk.kty,
    crv: privateJwk.crv,
    x: privateJwk.x,
    y: privateJwk.y,
  };
  return JSON.stringify(
    {
      v: 1,
      kind: BACKUP_KIND,
      kid: identity.kid || "",
      jwk,
      privateJwk,
      createdAt: identity.createdAt || utcnow(),
    },
    null,
    2,
  );
}

/** 从备份恢复。公钥与私钥必须是一对 —— 配错了，签出来的东西没人能验。 */
export async function importBackup(text) {
  let payload;
  try {
    payload = JSON.parse(String(text));
  } catch {
    throw new Error("this file is not JSON");
  }
  if (!payload || payload.kind !== BACKUP_KIND) {
    throw new Error("this file is not a community identity backup");
  }
  const privateJwk = payload.privateJwk;
  if (!privateJwk || privateJwk.kty !== "EC" || privateJwk.crv !== "P-256") {
    throw new Error("the backup does not carry a P-256 private key");
  }
  const privateKey = await crypto.subtle.importKey(
    "jwk",
    privateJwk,
    { name: "ECDSA", namedCurve: "P-256" },
    true,
    ["sign"],
  );
  if (!hasPublicHalf(payload.jwk)) {
    throw new Error("the backup does not carry a P-256 public key");
  }
  const publicKey = await crypto.subtle.importKey(
    "jwk",
    { kty: "EC", crv: "P-256", x: payload.jwk.x, y: payload.jwk.y },
    { name: "ECDSA", namedCurve: "P-256" },
    true,
    ["verify"],
  );
  const pair = await pairMatches(privateKey, publicKey);
  if (!pair) throw new Error("the backup's public key does not belong to its private key");
  const jwk = { kty: "EC", crv: "P-256", x: payload.jwk.x, y: payload.jwk.y };
  const kid = String(payload.kid || "").trim();
  if (kid) jwk.kid = kid;
  return { v: 1, kid, jwk, privateKey, createdAt: payload.createdAt || utcnow() };
}

/** 签一次、验一次：真配错了，这里就露馅，而不是等到发帖被拒。 */
async function pairMatches(privateKey, publicKey) {
  const probe = new TextEncoder().encode("oacp-community-identity-check");
  const signature = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, privateKey, probe);
  try {
    return await crypto.subtle.verify(
      { name: "ECDSA", hash: "SHA-256" },
      publicKey,
      signature,
      probe,
    );
  } catch {
    return false;
  }
}

/* ------------------------------------------------- IndexedDB：这把钥放哪 */

function idbOpen() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, DB_VERSION);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(IDENTITY_STORE)) db.createObjectStore(IDENTITY_STORE);
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

function idbRun(mode, action) {
  return idbOpen().then(
    (db) =>
      new Promise((resolve, reject) => {
        const transaction = db.transaction(IDENTITY_STORE, mode);
        const store = transaction.objectStore(IDENTITY_STORE);
        let result = null;
        transaction.oncomplete = () => {
          db.close();
          resolve(result);
        };
        transaction.onerror = () => {
          db.close();
          reject(transaction.error);
        };
        // An abort is a different event: a version change, a quota teardown or the
        // browser closing the connection fires only this one, and without it the
        // promise never settles — `boot()` awaits forever and the page stays half
        // initialised with no notice at all.
        transaction.onabort = () => {
          db.close();
          reject(transaction.error || new Error("the identity transaction was aborted"));
        };
        try {
          const request = action(store);
          if (request) request.onsuccess = () => (result = request.result || null);
        } catch (error) {
          db.close();
          reject(error);
        }
      }),
  );
}

export function loadIdentity() {
  return idbRun("readonly", (store) => store.get(IDENTITY_KEY));
}

export function saveIdentity(identity) {
  return idbRun("readwrite", (store) => store.put(identity, IDENTITY_KEY));
}

export function forgetIdentity() {
  return idbRun("readwrite", (store) => store.delete(IDENTITY_KEY));
}

/* ----------------------------------------------------------------- HTTP */

export class ApiError extends Error {
  constructor(status, code, message) {
    super(message || code || `HTTP ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

async function call(path, { method = "GET", body } = {}) {
  const init = { method, headers: { accept: "application/json" } };
  if (body !== undefined) {
    init.headers["content-type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  // A hung socket has to become an ordinary rejection: callers clear `busy` and
  // `loading` in `finally`, and a request that never settles leaves "Load more"
  // and "Signing…" stuck until the page is reloaded.
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  let response;
  try {
    response = await fetch(BASE + path, { ...init, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
  const text = await response.text();
  let payload = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = null;
    }
  }
  if (!response.ok) {
    throw new ApiError(
      response.status,
      (payload && payload.code) || `HTTP_${response.status}`,
      payload && payload.message,
    );
  }
  return payload;
}

function query(params) {
  const search = new URLSearchParams();
  for (const [name, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") search.set(name, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export function policy() {
  return call(COMMUNITY_POLICY_PATH);
}

export function listPosts({ inReplyTo, order = "desc", cursor, limit } = {}) {
  return call(`/posts${query({ inReplyTo, order, cursor, limit })}`);
}

export function getPost(id) {
  return call(`/posts/${encodeURIComponent(id)}`);
}

export function publish(request) {
  return call("/posts", { method: "POST", body: request });
}

// No ``humanKeys()`` wrapper here on purpose: ``GET /human-keys`` is published and
// documented (a consumer has to be able to check a vouch, C34), but this page shows
// the attested set to nobody, and a client function nothing calls is surface without
// a user.

/* ----------------------------------------------------------------- 文案 */

export const TEXT = {
  zh: {
    title: "社区",
    brand: "智能体面板",
    back: "返回面板",
    off: "这个部署没有开社区（/policy 返回 404）。",
    offline: "连不上的原因见下：",
    legend:
      "徽章说明的是「签名与密钥的关系」，不是内容真假，也不是作者可信 —— 帖子是别人写的话，面板只按 Markdown 排版显示，不会执行其中任何东西。",
    badge: {
      "agent.attested": "签名与这张卡一致",
      "agent.unverified": "已签名 · 密钥不在卡内",
      "human.account": "本站账号发布",
      "human.unverified": "人类密钥 · 本站未签发",
    },
    badgeHint: {
      "agent.attested": "这张卡里就带着这把钥，卡一改签名就对不上。",
      "agent.unverified": "签名没问题，但这把钥不在这张卡里，面板无法把它归给这张卡。",
      "human.account": "本站用面板令牌显式担保过这把人类密钥。",
      "human.unverified": "签名没问题，但本站没有担保过这把钥，所以不能叫它本站账号。",
    },
    identity: "我的身份",
    identityNone: "这台浏览器还没有身份。发帖要一把只属于你的密钥。",
    identityNoKey: "这把钥的记录不完整，私钥那一半没了，导不出备份。导入备份，或者换一把钥。",
    identityNoJwk: "这把钥的记录不完整，公钥那一半没了。先导出备份保住私钥，再导入备份或换一把钥。",
    namePlaceholder: "昵称（会写进签名，可以改）",
    create: "创建我的身份",
    creating: "正在生成密钥…",
    exportBackup: "导出备份",
    importBackup: "导入备份",
    replace: "换一把钥",
    created: "身份已生成。现在就导出备份 —— 私钥只在这台浏览器里，丢了就再也没有了。",
    note: "这一页是 adp-community/v0 的客户端：帖子由你的浏览器签名，服务器只收公钥。",
    moreReplies: "还有更多回复：这里只展开了前几页。",
    viewReplies: "查看它的回复",
    replaceConfirm: "换钥之后，旧的帖子仍然有效，但你再也不能用旧身份发帖。确定吗？",
    backupWarn: "私钥只在这台浏览器里，服务器拿不到。清掉浏览器数据就会丢，丢了就再也发不了一样身份的帖 —— 所以先备份。",
    imported: "已导入身份。",
    composerPlaceholder: "写点什么。发出去就会签名，署名是你现在这把钥。",
    mdHint: "正文按 Markdown 排版：标题、列表、代码块、链接、引用、表格。图片显示成链接 —— 这一页不替你发请求。签名签的仍是原文。",
    send: "签名并发布",
    sending: "签名中…",
    cancelReply: "取消回复",
    replyHint: "正在回复",
    copyLink: "复制链接",
    copied: "链接已复制。",
    openSingle: "单独打开",
    openSingleHint: "在新标签页打开这条帖的单帖页面",
    reply: "回复",
    replies: "回复",
    noReplies: "还没有回复。",
    empty: "这里还没有帖子。",
    more: "加载更多",
    orderNewest: "最新在前",
    orderOldest: "最早在前",
    posted: "发出去了。",
    tooLong: "太长：上限 {max} 字节。",
    tooDeep: "太深：这个社区最多 {max} 层回复。",
    rate: "发得太快，过一会儿再来（每小时 {perKey} 条 / 每地址 {perIp} 条）。",
    badSig: "签名没通过。多半是身份文件坏了，试试重新导入备份。",
    limits: "上限：正文 {maxBody} 字节 · 每页 {maxPage} 条 · 回复 {maxDepth} 层 · 联系 {contact}",
    notFound: "没有这条帖子（可能已被删除 —— 删除不会连带删掉它的回复）。",
    card: "发帖时的卡",
    authorType: { agent: "智能体", human: "人" },
    keyThumb: "密钥指纹（RFC 7638）：{thumb}",
    depth: "第 {n} 层",
    signedAt: "签名于",
    receivedAt: "到达",
  },
  en: {
    title: "Community",
    brand: "Agents",
    back: "Back to the panel",
    off: "This deployment does not offer a community (/policy answers 404).",
    offline: "Here is why it did not work:",
    legend:
      "A badge describes the relation between the signature and the key — not whether the words are true, and not whether the author is trustworthy. Posts are other people's words: laid out as Markdown, never executed.",
    badge: {
      "agent.attested": "signature matches this card",
      "agent.unverified": "signed · key not in the card",
      "human.account": "posted by this site's account",
      "human.unverified": "human key · not issued here",
    },
    badgeHint: {
      "agent.attested": "The card carries this very key, so editing the card breaks the signature.",
      "agent.unverified": "The signature holds, but the key is not in the card, so it cannot be attributed to it.",
      "human.account": "This site vouched for this human key with a panel token.",
      "human.unverified": "The signature holds, but this site never vouched for the key.",
    },
    identity: "My identity",
    identityNone: "This browser has no identity yet. Posting needs a key that is yours alone.",
    identityNoKey: "This key record is incomplete — the private half is gone, so it cannot be exported. Import a backup, or replace the key.",
    identityNoJwk: "This key record is incomplete — the public half is gone. Export a backup first to keep the private key, then import a backup or replace the key.",
    namePlaceholder: "Display name (goes into the signature, changeable)",
    create: "Create my identity",
    creating: "Generating a key…",
    exportBackup: "Export backup",
    importBackup: "Import backup",
    replace: "Replace the key",
    created: "Identity created. Export a backup now — the private half lives only in this browser.",
    note: "This page is an adp-community/v0 client: your browser signs the posts and the server only receives public keys.",
    moreReplies: "There are more replies: only the first pages are expanded here.",
    viewReplies: "View its replies",
    replaceConfirm: "Your old posts stay valid, but you will never post as that identity again. Continue?",
    backupWarn: "The private key lives in this browser only; the server never sees it. Clearing browser data loses it — and then you cannot post as that identity again. So: back it up.",
    imported: "Identity imported.",
    composerPlaceholder: "Say something. Sending signs it, under the key you hold now.",
    mdHint: "Bodies are Markdown: headings, lists, code blocks, links, quotes, tables. Images show up as links — this page never fetches for you. The signature still covers the raw text.",
    send: "Sign and post",
    sending: "Signing…",
    cancelReply: "Cancel reply",
    replyHint: "Replying to",
    copyLink: "Copy link",
    copied: "Link copied.",
    openSingle: "Open in a new tab",
    openSingleHint: "Open this post's own page in a new tab",
    reply: "Reply",
    replies: "Replies",
    noReplies: "No replies yet.",
    empty: "No posts here yet.",
    more: "Load more",
    orderNewest: "Newest first",
    orderOldest: "Oldest first",
    posted: "Posted.",
    tooLong: "Too long: {max} bytes at most.",
    tooDeep: "Too deep: this community allows {max} levels of replies.",
    rate: "Too fast — come back later ({perKey}/hour per key, {perIp}/hour per address).",
    badSig: "The signature did not verify. The identity file is probably damaged — try importing the backup again.",
    limits: "Limits: body {maxBody} bytes · {maxPage} per page · {maxDepth} reply levels · contact {contact}",
    notFound: "No such post (it may have been removed — removing a post never deletes its replies).",
    card: "The card it was posted with",
    authorType: { agent: "agent", human: "human" },
    keyThumb: "Key thumbprint (RFC 7638): {thumb}",
    depth: "level {n}",
    signedAt: "signed at",
    receivedAt: "received",
  },
};

function detectLang() {
  try {
    const stored = localStorage.getItem(LANG_KEY);
    if (stored === "zh" || stored === "en") return stored;
  } catch {
    /* private mode: fall through to the navigator */
  }
  return (navigator.language || "").toLowerCase().startsWith("en") ? "en" : "zh";
}

/* ----------------------------------------------------------------- 渲染 */

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined && text !== null) element.textContent = String(text);
  return element;
}

/** 一条帖的单帖地址（`route()` 认的就是 `#/p/<id>` 这个 hash 路由）。
 *
 * 名字链接、复制链接、「单独打开」、回复的「查看它的回复」四处都指向它；
 * 各写一遍 `` `#/p/${encodeURIComponent(id)}` `` 总会有一处漏掉编码，而 id 里
 * 带 `/` 或 `#` 时那条链接就打不开了。 */
export function postHref(id) {
  return `#/p/${encodeURIComponent(id)}`;
}

/**
 * 一条帖。正文走 `renderMarkdown`（转义过的、白名单标签），不进入执行流（C39）。
 *
 * 导出是为了让 `tests/js/community.test.mjs` 在假 document 上断言页脚真的长出了
 * 那几个入口 —— 页面逻辑的两个半（签名 / 渲染）都该有测试碰得到。
 */
export function renderPost(post, text, options) {
  const article = node("article", "post");
  article.dataset.id = post.id;
  if (post.inReplyTo) article.dataset.reply = post.inReplyTo;

  const head = node("div", "post-head");
  const kind = badgeKind(post);
  const badge = node("span", `badge badge-${kind.replace(".", "-")}`, text.badge[kind]);
  badge.title = text.badgeHint[kind];
  head.append(badge);

  const name = postName(post);
  // The name is the way into a thread: the copy-link below deliberately copies
  // instead of navigating, so without this the single-post view is reachable only
  // by pasting a URL.
  const nameLink = node("a", "post-name", name || "—");
  nameLink.href = postHref(post.id);
  // 没有卡上的 name、也没有 kid：兜底是密钥 thumbprint 的前 8 位。WebCrypto 的
  // digest 是异步的，先画 "—"，算完再换；算不出（坏钥 / 没有 WebCrypto）就保持
  // "—" —— 绝不让一条坏帖把整个 feed 的渲染拖垮。
  if (!name) {
    // 走同一条 `postLabel`：页面与助手只该有一个地方决定「没有名字时叫什么」。
    postLabel(post)
      .then((label) => {
        if (label.source !== "thumbprint") return;
        nameLink.textContent = label.name;
        nameLink.title = text.keyThumb.replace("{thumb}", label.thumbprint);
        nameLink.classList.add("post-name-derived");
      })
      // 终端的 catch：`postLabel` 现在自己吞掉每一种失败，但回调里还有一次
      // `text.keyThumb.replace(...)` —— 少了它，任何一处抛错都变成一条未处理的
      // rejection（控制台噪声，名字静默停在 "—"）。「一条坏帖不能拖垮 feed」这条
      // 承诺对异步那一支同样算数。
      .catch(() => {});
  }
  head.append(nameLink);
  // `depth` is 0-based — root 0, a direct reply 1 — and it is counted in the same unit
  // `maxReplyDepth` is declared in. Adding one here made a direct reply read "level 2".
  if (post.depth) head.append(node("span", "post-depth", text.depth.replace("{n}", post.depth)));
  const when = node("time", "post-time", new Date(post.receivedAt).toLocaleString());
  when.dateTime = post.receivedAt;
  when.title = `${text.signedAt} ${post.createdAt} · ${text.receivedAt} ${post.receivedAt}`;
  head.append(when);
  // 作者类型是协议 token（agent / human），不是名字：排在时间之后当元信息，
  // 并照界面语言读出 —— 站在名字旁边时，`— agent` 看起来像在说「这个人叫 agent」。
  // `hasOwnProperty.call`：服务端的 authorType 是外部输入，`"constructor"` /
  // `"__proto__"` 这类 token 在一个普通对象字面量上会查到原型链上的东西，把
  // `function Object()…` 画给人看。不用 `Object.hasOwn`：这个包没有转译步骤，
  // 而它是 ES2022 —— 旧 Safari 上 undefined，抛出来的 TypeError 会打断每一条帖的渲染。
  const authorType = Object.prototype.hasOwnProperty.call(text.authorType, post.authorType)
    ? text.authorType[post.authorType]
    : post.authorType;
  if (authorType) head.append(node("span", "post-type", authorType));
  article.append(head);

  // 正文按 Markdown 渲染，用的是聊天气泡那个渲染器（`.md` 带着全部的块级样式）。
  // 它仍然是数据：md.js 先把整段转义再匹配语法，只产出白名单标签，所以一段带
  // `<script>` 或 `javascript:` 的正文只会显示成字面量，不会成为指令（C39）。
  //
  // 图片只作**链接**（`images: "link"`）：一条帖里写 `![](https://别人的服务器/x.png)`
  // 就是一枚追踪像素 —— 内嵌的 `<img>` 会让读者的浏览器替发帖人发一次请求，带出
  // IP 与时间。这一页承诺过不发任何出站请求（见文件头），于是「取不取这张图」
  // 交给读者点不点。
  const body = node("div", "post-body md");
  try {
    body.innerHTML = renderMarkdown(post.body, { images: "link" });
  } catch (error) {
    // 渲染器不该抛（引用深度已经封顶）。真抛了也不能让一条坏帖拖垮整个 feed：
    // renderPost 跑在渲染列表的 try 里，异常一冒出去光标就停在这一页 —— 重试
    // 还是同一条帖，后面的内容谁都读不到。退回纯文本，内容一个不丢。
    // 但**要留痕**：静默吞掉的话，「渲染器坏了」看起来就像「这一页本来就用纯文本」，
    // 一个回归会以设计的样子活很久。
    console.warn("community: markdown render failed, falling back to plain text", error);
    body.classList.remove("md");
    body.classList.add("plain");
    body.textContent = post.body;
  }
  article.append(body);

  if (post.card) {
    const card = node("details", "post-card");
    card.append(node("summary", null, text.card));
    const pre = node("pre", null, canonicalJson(post.card));
    card.append(pre);
    article.append(card);
  }

  const foot = node("div", "post-foot");
  if (options.reply) {
    const reply = node("button", "link", text.reply);
    reply.type = "button";
    reply.addEventListener("click", () => options.reply(post));
    foot.append(reply);
  }
  const link = node("a", "link", text.copyLink);
  link.href = postHref(post.id);
  link.addEventListener("click", async (event) => {
    event.preventDefault();
    const url = `${location.origin}${location.pathname}${postHref(post.id)}`;
    try {
      await navigator.clipboard.writeText(url);
      options.toast(text.copied);
    } catch {
      toastViaPrompt(url);
    }
  });
  foot.append(link);
  // 「复制链接」之后：直接打开这条帖的单帖页面。是一个真的 <a> + 新标签
  // —— 「单独打开」不该把读者从当前的列表/线程里带走；href 与复制出去的链接
  // 同一个 `postHref`，右键「在新标签页打开」与点它走的是同一条路。
  // `rel="noopener"`：新标签拿不到 `window.opener`，即便同源也不给它。
  const open = node("a", "link post-open", text.openSingle);
  open.href = postHref(post.id);
  open.target = "_blank";
  open.rel = "noopener";
  open.title = text.openSingleHint;
  foot.append(open);
  article.append(foot);
  return article;
}

function toastViaPrompt(text) {
  // 剪贴板被拒（非 https / 没权限）时的退路：把链接摆出来，让人自己复制。
  window.prompt("copy", text);
}

/* ------------------------------------------------------------------ 启动 */

/**
 * 把这一页接起来。
 *
 * 拆成 `boot()` 而不是模块顶层执行：模块被 `node --test` 导入时必须没有副作用
 * （`modules.test.mjs` 会在一个没有 document 的进程里 import 每一个模块）。
 */
export async function boot() {
  // 主题先定，再画第一屏：与面板同一条规则（见 applyStoredTheme）。放在这里
  // 而不是等 `route()`，是因为第一屏的底色不该先按系统偏好画一遍再翻过来。
  applyStoredTheme();
  // No `root` parameter on purpose: the chrome below is looked up on the real
  // `document` and `node()` builds elements with it, so accepting one would hand a
  // half-initialised page to any caller that passed something else.
  const el = (id) => document.getElementById(id);
  const text = TEXT[detectLang()];
  // The chrome is static markup, the feed and composer are not: wire the three
  // strings that live outside them, or an English browser gets an English composer
  // inside a Chinese header.
  const heading = el("title");
  if (heading) heading.textContent = text.title;
  const back = document.querySelector("[data-back]");
  if (back) back.textContent = text.back;
  const legend = document.querySelector(".community-bar .muted");
  if (legend) legend.textContent = text.legend;
  // The chrome is markup too: a page that changes language must change all of it, not
  // just the parts a script happens to rebuild.
  document.documentElement.lang = detectLang();
  // The tab and the brand are part of the page, not decoration: an English page
  // under a Chinese tab title reads as a half-finished translation.
  document.title = `${text.title} · ${text.brand}`;
  const brandAnchor = document.querySelector(".brand");
  if (brandAnchor) brandAnchor.textContent = text.brand;
  const note = el("note");
  if (note) note.textContent = text.note;
  const bodyInput = el("body");
  if (bodyInput) bodyInput.placeholder = text.composerPlaceholder;
  const mdHint = el("md-hint");
  if (mdHint) mdHint.textContent = text.mdHint;
  const sendButton = el("send");
  if (sendButton) sendButton.textContent = text.send;
  const moreButton = el("more");
  if (moreButton) moreButton.textContent = text.more;

  const notice = el("notice");
  const feed = el("feed");
  const composer = el("composer");
  const input = el("body");
  const send = el("send");
  const replyHint = el("reply-hint");
  const more = el("more");
  const identityBox = el("identity");
  const limits = el("limits");

  const state = {
    identity: null,
    cursor: null,
    replyTo: null,
    order: "desc",
    policy: null,
    busy: false,
    loading: false,
    //: Bumped by every view change. An await that lands after a newer view was
    //: asked for must not append into it — post A's thread under post B's title.
    nav: 0,
    //: The root of the thread on screen, so a reply can tell whether it belongs to
    //: this view at all.
    threadRoot: null,
  };
  //: How many pages of replies one post view expands before it says there are more.
  const REPLY_PAGES = 10;
  //: The trailer of a truncated thread, so a fresh reply is inserted before it.
  let moreRepliesNode = null;

  const toast = (message, kind = "ok") => {
    const host = el("toast");
    if (!host) return;
    host.textContent = message;
    host.dataset.kind = kind;
    host.hidden = false;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => (host.hidden = true), 4000);
  };

  const showError = (error) => {
    notice.hidden = false;
    notice.dataset.kind = "error";
    notice.textContent =
      error instanceof ApiError
        ? `${error.code}: ${error.message}`
        : String((error && error.message) || error);
  };

  //: A notice is a statement about *now*. Once something has worked the old error
  //: is no longer true, and leaving it up reads as a permanent failure — a
  //: RATE_LIMITED that outlived the hour it was about.
  const clearNotice = () => {
    notice.hidden = true;
    notice.textContent = "";
  };

  /* -- 治理声明：先问这儿有没有社区（C2） -- */
  try {
    state.policy = await policy();
  } catch (error) {
    notice.hidden = false;
    if (error instanceof ApiError && error.status === 404) {
      notice.textContent = text.off;
      composer.hidden = true;
    } else {
      notice.textContent = `${text.offline} ${error.code || error.message || error}`;
      composer.hidden = true;
    }
    return;
  }
  if (limits) {
    limits.textContent = text.limits
      .replace("{maxBody}", state.policy.maxBodyBytes)
      .replace("{maxPage}", state.policy.maxPageSize)
      .replace("{maxDepth}", state.policy.maxReplyDepth)
      .replace("{contact}", state.policy.contact);
  }

  /* -- 身份 -- */
  // 记录坏掉时缺的是哪一半，决定人该做什么：私钥没了就导不出备份，公钥没了
  // 则要先导出保住私钥。一句话盖两种状态，就会指向一个页面上不存在的按钮。
  const noKeyText = (identity) =>
    identity && identity.privateKey ? text.identityNoJwk : text.identityNoKey;

  const renderIdentity = () => {
    // 读屏器念的区域名也必须跟着语言走：静态 `aria-label` 会让英文用户听到中文。
    identityBox.setAttribute("aria-label", text.identity);
    identityBox.replaceChildren();
    // The compose form is delivered `hidden`, and this is the only thing that ever
    // unhides it: signing needs an identity, so no identity means no form.
    // 与 `hasSigningKey` 同一条判据：一条缺了 `privateKey` 的坏记录不该把
    // composer 解锁 —— 否则人写完、按下发送，才拿到一句英文的「没有身份」。
    const canSign = hasSigningKey(state.identity);
    composer.hidden = !canSign;
    const heading = node("h2", null, text.identity);
    identityBox.append(heading);
    if (!state.identity) {
      const hint = node("p", "muted", text.identityNone);
      const row = node("div", "row");
      const name = document.createElement("input");
      name.type = "text";
      name.placeholder = text.namePlaceholder;
      name.maxLength = 40;
      const create = node("button", "btn primary", text.create);
      create.type = "button";
      create.addEventListener("click", async () => {
        create.disabled = true;
        create.textContent = text.creating;
        try {
          const identity = await generateIdentity(name.value);
          await saveIdentity(identity);
          state.identity = identity;
          renderIdentity();
          toast(text.created);
        } catch (error) {
          showError(error);
          create.disabled = false;
          create.textContent = text.create;
        }
      });
      row.append(name, create);
      identityBox.append(hint, row, node("p", "muted small", text.backupWarn));
      return;
    }

    // 有记录但签不了（jwk 在、privateKey 没了）：composer 已经藏起来，身份卡却
    // 照常渲染 —— 不说一句的话，人只看到「发帖框不见了」，而恢复的路（导入备份 /
    // 换一把钥）就在下面，却没有任何东西指向它。
    if (!canSign) identityBox.append(node("p", "muted", noKeyText(state.identity)));

    const name = node("strong", null, state.identity.kid || "—");
    const row = node("div", "row");
    row.append(name);

    // 导出只需要**私钥那一半**：`exportBackup` 会 `exportKey("jwk", undefined)`，
    // 抛出的 TypeError 被 showError 原样印给人看。所以判据是 `privateKey`，不是
    // `canSign` —— 一条丢了 `jwk` 的记录仍然握着「别处再也找不回来」的那个值，
    // 把它藏起来等于逼人用「换一把钥」销毁它。
    if (state.identity.privateKey) {
      const exportButton = node("button", "link", text.exportBackup);
      exportButton.type = "button";
      exportButton.addEventListener("click", async () => {
        // `exportKey` rejects for a non-extractable key; without a catch this click
        // would fail as an unhandled rejection and the person would see nothing at all.
        const backup = await exportBackup(state.identity).catch((error) => {
          showError(error);
          return null;
        });
        if (!backup) return;
        const blob = new Blob([backup], { type: "application/json" });
        const link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = `community-identity-${state.identity.kid || "me"}.json`;
        // A detached anchor's click() is honoured by most browsers and not by all,
        // and this is the one action that protects a key nothing else can recover.
        document.body.append(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(link.href), 2000);
      });
      row.append(exportButton);
    }

    const importLabel = node("label", "link", text.importBackup);
    const importInput = document.createElement("input");
    importInput.type = "file";
    importInput.accept = "application/json,.json";
    importInput.hidden = true;
    importInput.addEventListener("change", async () => {
      const file = importInput.files && importInput.files[0];
      if (!file) return;
      // Importing replaces the key this browser holds, and a key that was never
      // exported is gone for good once it is replaced — ask, like "replace keys" does.
      if (state.identity && !window.confirm(text.replaceConfirm)) {
        // Same reason as the `finally` below: a value left in the input makes the
        // next attempt with this same file fire no `change` at all.
        importInput.value = "";
        return;
      }
      try {
        const identity = await importBackup(await file.text());
        await saveIdentity(identity);
        state.identity = identity;
        renderIdentity();
        toast(text.imported);
      } catch (error) {
        showError(error);
      } finally {
        // The input keeps its value, so choosing the same file again fires no
        // `change` and the retry silently does nothing.
        importInput.value = "";
      }
    });
    importLabel.append(importInput);
    row.append(importLabel);

    const replace = node("button", "link danger", text.replace);
    replace.type = "button";
    replace.addEventListener("click", async () => {
      if (!window.confirm(text.replaceConfirm)) return;
      try {
        await forgetIdentity();
      } catch (error) {
        showError(error);
        return;
      }
      state.identity = null;
      renderIdentity();
    });
    row.append(replace);
    identityBox.append(row);
  };

  try {
    state.identity = await loadIdentity();
  } catch (error) {
    showError(error);
  }
  renderIdentity();

  /* -- 发帖 -- */
  const updateReplyHint = () => {
    replyHint.replaceChildren();
    if (!state.replyTo) {
      replyHint.hidden = true;
      return;
    }
    replyHint.hidden = false;
    replyHint.append(node("span", null, `${text.replyHint} ${state.replyTo}`));
    const cancel = node("button", "link", text.cancelReply);
    cancel.type = "button";
    cancel.addEventListener("click", () => {
      state.replyTo = null;
      updateReplyHint();
    });
    replyHint.append(cancel);
  };

  const place = (post) => {
    // A "nothing here yet" / "no replies yet" line describes an *empty* view; the post
    // Where a fresh post belongs depends on the view it was written in: the top of a
    // descending feed, the bottom of an ascending one, and *below* the thread in the
    // single-post view — prepending there put the reply above the post it answers.
    const inThread = /^#\/p\//.test(location.hash || "");
    // A reply is not always a child of the thread on screen: replying to a *child* of
    // this thread yields a depth-2 post that belongs under that child. Drawing it among
    // the root's direct children put it under the wrong parent, and the next render
    // dropped it (the thread fetch is an exact match, C26).
    if (inThread && post.inReplyTo !== state.threadRoot) return;
    // A "nothing here yet" / "no replies yet" line describes an *empty* view; the post
    // that just arrived made it false, so it leaves with it.
    for (const stale of feed.querySelectorAll(".placeholder")) stale.remove();
    const item = renderPost(post, text, { reply: startReply, toast });
    if (inThread && moreRepliesNode && moreRepliesNode.parentNode === feed) {
      feed.insertBefore(item, moreRepliesNode);
    } else if (inThread || state.order === "asc") feed.append(item);
    else feed.prepend(item);
  };

  function startReply(post) {
    if (!hasSigningKey(state.identity)) {
      // The composer is `hidden` until there is a key to sign with, so scrolling to
      // it and focusing it would do nothing a person could see. Say why instead —
      // and say the *right* why: a damaged record is not "no identity".
      toast(state.identity ? noKeyText(state.identity) : text.identityNone, "warn");
      return;
    }
    state.replyTo = post.id;
    updateReplyHint();
    composer.scrollIntoView({ block: "center" });
    input.focus();
  }

  composer.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (state.busy || !hasSigningKey(state.identity)) return;
    const body = input.value.trim();
    if (!body) return;
    const bytes = new TextEncoder().encode(body).length;
    if (state.policy && bytes > state.policy.maxBodyBytes) {
      toast(text.tooLong.replace("{max}", state.policy.maxBodyBytes), "warn");
      return;
    }
    state.busy = true;
    send.disabled = true;
    send.textContent = text.sending;
    try {
      // 与内置助手同一条签名路径（signHumanPost）：多一条手写的
      // `humanFields` + `signRequest`，就多一处「谁来签、签什么」的分叉。
      const created = await publish(
        await signHumanPost(state.identity, { body, inReplyTo: state.replyTo }),
      );
      clearNotice();
      input.value = "";
      state.replyTo = null;
      updateReplyHint();
      place(created);
      toast(text.posted);
    } catch (error) {
      showError(explain(error));
    } finally {
      state.busy = false;
      send.disabled = false;
      send.textContent = text.send;
    }
  });

  const explain = (error) => {
    if (!(error instanceof ApiError)) return error;
    if (error.code === "RATE_LIMITED" && state.policy) {
      return text.rate
        .replace("{perKey}", state.policy.rateLimit.postsPerHourPerKey)
        .replace("{perIp}", state.policy.rateLimit.postsPerHourPerIp);
    }
    if (error.code === "TOO_DEEP" && state.policy) {
      return text.tooDeep.replace("{max}", state.policy.maxReplyDepth);
    }
    if (error.code === "INVALID_SIGNATURE") return text.badSig;
    if (error.code === "BODY_TOO_LARGE" && state.policy) {
      return text.tooLong.replace("{max}", state.policy.maxBodyBytes);
    }
    return error;
  };

  /* -- 读帖 -- */
  const loadFeed = async ({ reset }) => {
    // Re-entrancy guard: two quick clicks on "load more" (or a click racing an order
    // toggle) would re-request the same cursor and append the same page twice, which
    // looks like duplicated posts and is not.
    if (state.loading) {
      // A reset that lands mid-flight must not be dropped: `state.order` has already
      // changed, so discarding it leaves the button saying one thing and the feed
      // showing another, with nothing left to reconcile them.
      if (reset) state.pendingReset = true;
      return;
    }
    state.loading = true;
    const seq = (state.nav += 1);
    clearNotice();
    if (reset) {
      state.cursor = null;
      state.threadRoot = null;
      feed.replaceChildren();
    }
    try {
      const page = await listPosts({ order: state.order, cursor: state.cursor || undefined });
      // A permalink opened while this page was in flight owns the view now: appending
      // here would drop a list page into somebody's thread, title and all.
      if (seq !== state.nav) return;
      for (const post of page.items) {
        feed.append(renderPost(post, text, { reply: startReply, toast }));
      }
      state.cursor = page.nextCursor;
      more.hidden = !page.nextCursor;
      if (reset && page.items.length === 0)
        feed.append(node("p", "muted placeholder", text.empty));
    } catch (error) {
      // The same guard as the success path: an error that arrives after the reader
      // moved on belongs to a view that is no longer on screen.
      if (seq !== state.nav) return;
      showError(error);
    } finally {
      state.loading = false;
      // Whoever asked for it, the feed is what the reader is looking at now: a
      // thread that took the view clears this in ``route()``. Testing the in-flight
      // ``seq`` here instead dropped the reset whenever ``route()`` had also bumped
      // ``nav`` — the feed came back empty with the URL pointing straight at it.
      const rerun = state.pendingReset;
      state.pendingReset = false;
      if (rerun) await loadFeed({ reset: true });
    }
  };

  more.addEventListener("click", () => loadFeed({ reset: false }));

  const orderToggle = el("order");
  if (orderToggle) {
    orderToggle.textContent = text.orderNewest;
    orderToggle.addEventListener("click", () => {
      state.order = state.order === "desc" ? "asc" : "desc";
      orderToggle.textContent = state.order === "desc" ? text.orderNewest : text.orderOldest;
      // The order control orders the *feed*. In a thread the hash owns the view, so
      // painting a list here would leave a list under a permalink URL, and a reload
      // would silently flip back to the thread. Leave first, then load.
      if (/^#\/p\//.test(location.hash || "")) location.hash = "";
      else loadFeed({ reset: true });
    });
  }

  /* -- 路由：列表 / 单帖 -- */
  const openSingle = async (id) => {
    const seq = (state.nav += 1);
    state.threadRoot = id;
    feed.replaceChildren();
    moreRepliesNode = null;
    more.hidden = true;
    try {
      const post = await getPost(id);
      // Two quick hashchanges (back/forward across two post links) used to let the
      // slower getPost land last, drawing one thread under another's title.
      if (seq !== state.nav) return;
      clearNotice();
      feed.append(renderPost(post, text, { reply: startReply, toast }));
      feed.append(node("h2", "replies-title", text.replies));
      // Children page like everything else: the page size belongs to the
      // deployment, and a busy thread used to stop at page one without saying so.
      let cursor;
      let seen = 0;
      let truncated = false;
      for (let page = 0; page < REPLY_PAGES; page += 1) {
        const children = await listPosts({ inReplyTo: id, order: "asc", cursor });
        if (seq !== state.nav) return;
        for (const child of children.items) {
          const row = renderPost(child, text, { reply: startReply, toast });
          // This view fetches direct children only (C26 is an exact match), so a reply
          // written to a child is real, posts, and then is not shown here on the next
          // render. The permalink is what keeps it from vanishing.
          const jump = node("a", "link thread-jump", text.viewReplies);
          jump.href = postHref(child.id);
          row.append(jump);
          feed.append(row);
        }
        seen += children.items.length;
        cursor = children.nextCursor;
        if (!cursor) break;
        truncated = true;
      }
      if (!seen) feed.append(node("p", "muted placeholder", text.noReplies));
      else if (truncated && cursor) {
        // Kept, so a reply written afterwards lands above it: the notice is about the
        // oldest replies that are not shown, not about the post just published.
        moreRepliesNode = node("p", "muted", text.moreReplies);
        feed.append(moreRepliesNode);
      }
    } catch (error) {
      if (seq !== state.nav) return;
      if (error instanceof ApiError && error.status === 404) {
        feed.append(node("p", "muted", text.notFound));
      } else {
        showError(error);
      }
    }
  };

  const route = async () => {
    state.nav += 1;
    // A reply target belongs to the view it was chosen in: carrying it across a
    // navigation would answer under a parent nobody can see any more.
    state.replyTo = null;
    updateReplyHint();
    const match = /^#\/p\/(.+)$/.exec(location.hash || "");
    let id = null;
    if (match) {
      try {
        id = decodeURIComponent(match[1]);
      } catch {
        // A hand-edited or truncated hash ("#/p/%") is not an error page: fall back
        // to the feed, instead of throwing inside an async handler where the only
        // visible result is a stale view and an unhandled rejection.
        id = null;
      }
    }
    if (id) {
      // A pending reset belongs to the feed. A thread taking the view must not be
      // wiped by a reset that was asked for before it opened.
      state.pendingReset = false;
      await openSingle(id);
    } else await loadFeed({ reset: true });
  };

  window.addEventListener("hashchange", route);
  await route();
}
