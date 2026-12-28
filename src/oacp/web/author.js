/* author.js — 谁写的这条帖：作者名与密钥指纹，页面与助手共用同一份规则。
 *
 * 两个使用方：社区页（community.js）把它画在帖头上，内置助手（agent/catalog.js）
 * 把它写进工具结果。规则如果各写一遍，就会出现「页面上叫 A、助手里说叫 B」——
 * 所以它住在一个不依赖社区页任何东西的小模块里（只 import jcs.js）：助手抽屉
 * 不该为了一个名字把整页社区模块（md.js / theme.js / communitypath.js）都拉进来。
 */

import { canonicalBytes } from "./jcs.js";

/* ------------------------------------------------------------- 编码小工具 */

/** base64url，不带填充（JWS 的写法）。 */
export function b64url(bytes) {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** base64url 解码，缺的填充自己补。 */
export function b64urlDecode(text) {
  const base64 = String(text).replace(/-/g, "+").replace(/_/g, "/").replace(/=+$/, "");
  const padded = base64 + "=".repeat((4 - (base64.length % 4)) % 4);
  const binary = atob(padded);
  return Uint8Array.from(binary, (char) => char.charCodeAt(0));
}

/* ----------------------------------------------------------------- 作者名 */

/**
 * 作者展示名（同步那半）：内联卡上的 `name`（**只在签名与卡一致时**）→ `kid`。
 * 两样都没有就返回空串 —— 兜底是密钥 thumbprint 的前 8 位，见 `postLabel`。
 *
 * 为什么不无条件读 `card.name`：卡是发帖人自己内联的（C10）。只有
 * `authorKeyAttested === true`（签名与卡里那把钥对得上）时，这张卡才真的属于
 * 这把钥；否则任何一把钥都能内联一张写着别人名字的卡来冒名。
 */
export function postName(post) {
  return postNameFrom(post).name;
}

function postNameFrom(post) {
  const card = post && post.card;
  if (post && post.authorKeyAttested === true && card && typeof card.name === "string") {
    const name = card.name.trim();
    if (name) return { name, source: "card" };
  }
  const kid = post && post.authorKey ? post.authorKey.kid : "";
  const name = typeof kid === "string" ? kid.trim() : "";
  return { name, source: name ? "kid" : "" };
}

/** RFC 7638 的必需成员（与 `oacp/community/keys.py: THUMBPRINT_MEMBERS` 同表）。 */
const THUMBPRINT_MEMBERS = {
  EC: ["crv", "kty", "x", "y"],
  OKP: ["crv", "kty", "x"],
};

/**
 * 密钥的 RFC 7638 SHA-256 thumbprint，base64url 不带填充 —— 与
 * `keys.py: thumbprint` 同一算法（只哈希必需成员、JCS 定序）。
 *
 * 算不出来（kty 不在表里 / 必需成员缺失或不是非空字符串 / 拼写不合法 /
 * 没有 WebCrypto）一律回空串：这是**展示层**的兜底，不该因为一条坏帖把整个
 * feed 拖垮。
 */
export async function keyThumbprint(jwk) {
  try {
    // `hasOwnProperty.call`（不是 `Object.hasOwn`）：这个包没有转译步骤，
    // `Object.hasOwn` 是 ES2022，旧 Safari 上它是 undefined —— 一个 TypeError，
    // 而这里被 catch 吞掉后的表现是「短码永远不出现」，没有任何报错。
    // `kty` 来自帖子的载荷（外部输入），`"constructor"` / `"toString"` 这类值
    // 会在普通对象字面量上查到原型链上的函数，所以要 own-property 检查。
    const kty = jwk && typeof jwk.kty === "string" ? jwk.kty : "";
    const members = Object.prototype.hasOwnProperty.call(THUMBPRINT_MEMBERS, kty)
      ? THUMBPRINT_MEMBERS[kty]
      : null;
    if (!members) return "";
    const material = {};
    for (const name of members) {
      const value = jwk[name];
      if (typeof value !== "string" || value === "") return "";
      // 与 `keys.py: thumbprint` 同一条拒绝：thumbprint 是「拼写」的哈希，同一把钥
      // 两种拼法（带 `=` 填充、非零尾位）就是两个身份。往返不一致就别给它算一个
      // 服务端不会算出来的短码。
      if ((name === "x" || name === "y") && b64url(b64urlDecode(value)) !== value) return "";
      material[name] = value;
    }
    if (!globalThis.crypto || !globalThis.crypto.subtle) return "";
    const digest = await crypto.subtle.digest("SHA-256", canonicalBytes(material));
    return b64url(new Uint8Array(digest));
  } catch {
    return "";
  }
}

/** thumbprint 的展示短码：前 8 个 base64url 字符（48 bit）—— 够分开一屏里的作者。 */
export function shortThumbprint(thumbprint) {
  return typeof thumbprint === "string" ? thumbprint.slice(0, 8) : "";
}

/**
 * 一条帖的展示名，页面与内置助手共用同一条规则：
 *   `card.name`（只在签名与卡一致时）→ `kid` → 密钥 thumbprint 的前 8 位。
 * `source` 说清名字是哪来的（`card` / `kid` / `thumbprint` / `""`）；
 * `thumbprint` 只在兜底那一支里非空 —— 页面的 `title` 要用它的全量。
 */
export async function postLabel(post) {
  const claimed = postNameFrom(post);
  if (claimed.name) return { name: claimed.name, source: claimed.source, thumbprint: "" };
  const thumbprint = await keyThumbprint(post && post.authorKey);
  if (!thumbprint) return { name: "", source: "", thumbprint: "" };
  return { name: shortThumbprint(thumbprint), source: "thumbprint", thumbprint };
}
