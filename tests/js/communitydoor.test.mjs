/* 一扇门：只有 policy 回答 200 才开。
 *
 * 这不是关于 UI 的，是关于「人写下的东西不能被静默吞掉」：关掉社区的部署里，
 * 链接如果照常打开，人会在编辑器里把正文写完，按下发送那一刻才撞上 404。
 *
 * 三种情形在这里必须分得清，因为后果不同：
 *   · 200  —— 开；
 *   · 404  —— 部署明说没有社区：门关着是正确结论，**不告警**；
 *   · 其余（5xx / 401 / 204 / 网络错 / 挂住的 socket）—— 故障：门仍关着
 *     （fail closed），但必须 console.warn，否则探针一坏，每个有社区的部署里
 *     门都静默消失、现场无迹可查。
 *
 * 最后两条是关于「唯一的 DOM 写入」与「不许缓存」——都是这个页面里最容易
 * 静默出错的地方，所以都用假 doc / 假 fetch 钉住。
 */

import test from "node:test";
import assert from "node:assert/strict";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const WEB = join(HERE, "..", "..", "src", "oacp", "web");

const door = await import(pathToFileURL(join(WEB, "communitydoor.js")).href);

/** A fetch that answers with one status and remembers what it was asked. */
function answering(status, seen = []) {
  const fetchImpl = async (url, init) => {
    seen.push({ url, init });
    return { status, ok: status >= 200 && status < 300 };
  };
  fetchImpl.seen = seen;
  return fetchImpl;
}

/** Run `body` with `console.warn` captured, so a trace can be asserted. */
async function captureWarnings(body) {
  const said = [];
  const original = console.warn;
  console.warn = (...args) => said.push(args);
  try {
    const verdict = await body();
    return { verdict, said };
  } finally {
    console.warn = original;
  }
}

/** A document stub holding exactly one element, so the DOM write can be checked. */
function docWith(attributes = {}) {
  const element = { ...attributes };
  return {
    element,
    getElementById(id) {
      return id === "community" ? element : null;
    },
  };
}

test("the profile's 200 is the one answer that opens it", async () => {
  const { verdict, said } = await captureWarnings(() => door.communityDoorOpens(answering(200)));
  assert.equal(verdict, true);
  assert.deepEqual(said, [], "开的时候不该吵");
});

test("404 is an answer, not a fault: the door shuts quietly", async () => {
  const { verdict, said } = await captureWarnings(() => door.communityDoorOpens(answering(404)));
  assert.equal(verdict, false);
  assert.deepEqual(said, [], "「这个部署没有社区」是结论，不是告警");
});

test("a 500 in front of the profile shuts the door and says so", async () => {
  const { verdict, said } = await captureWarnings(() => door.communityDoorOpens(answering(500)));
  assert.equal(verdict, false);
  assert.equal(said.length, 1, "5xx 是故障，不是「没有社区」，必须留痕");
  assert.equal(said[0][0], "community door probe failed");
  assert.match(said[0][1], /500/);
});

test("204 is not 200 — no content is no declaration, and it is a fault", async () => {
  const { verdict, said } = await captureWarnings(() => door.communityDoorOpens(answering(204)));
  assert.equal(verdict, false);
  assert.equal(said.length, 1, "非 404 的非 200 都要留痕");
});

test("a 401 from an auth front is a fault, not an absent community", async () => {
  const { verdict, said } = await captureWarnings(() => door.communityDoorOpens(answering(401)));
  assert.equal(verdict, false);
  assert.equal(said.length, 1);
  assert.match(said[0][1], /401/);
});

test("a network failure is a shut door that leaves a trace", async () => {
  const boom = async () => {
    throw new TypeError("failed to fetch");
  };
  const { verdict, said } = await captureWarnings(() => door.communityDoorOpens(boom));
  assert.equal(verdict, false);
  assert.equal(said.length, 1);
  assert.equal(said[0][0], "community door probe failed");
});

test("a null response is shut and traced — it is not a 200", async () => {
  const { verdict, said } = await captureWarnings(() => door.communityDoorOpens(async () => null));
  assert.equal(verdict, false);
  assert.equal(said.length, 1);
  assert.match(said[0][1], /no response/);
});

test("a fetch that cannot even be called costs no exception", async () => {
  const { verdict, said } = await captureWarnings(() => door.communityDoorOpens(undefined));
  assert.equal(verdict, false);
  assert.equal(said.length, 1);
});

test("a hung probe gives up at its own deadline instead of hanging forever", async () => {
  // 永远不 resolve，但尊重 signal：这正是「socket 挂住」那一支，
  // 也是没有超时就会让 promise 永远 pending 的那一支。
  let aborts = 0;
  const hung = (url, init) =>
    new Promise((_resolve, reject) => {
      init.signal.addEventListener("abort", () => {
        aborts += 1;
        reject(new DOMException("The operation was aborted.", "AbortError"));
      });
    });
  const started = Date.now();
  const { verdict, said } = await captureWarnings(() =>
    door.communityDoorOpens(hung, { timeoutMs: 20 }),
  );
  assert.equal(verdict, false);
  assert.equal(said.length, 1, "超时也是故障，要留痕");
  assert.equal(aborts, 1, "必须是超时打断了它 —— 否则这条测试证明不了任何事");
  assert.ok(Date.now() - started < 2_000, "它必须靠自己的期限结束，而不是等 socket");
});

test("the request carries a deadline and refuses to be answered from a cache", async () => {
  const fetchImpl = answering(200);
  await door.communityDoorOpens(fetchImpl);
  const { init } = fetchImpl.seen[0];
  assert.ok(init.signal instanceof AbortSignal, "请求必须可以被打断");
  assert.equal(init.cache, "no-store", "门问的是现在，答案不能来自缓存");
});

test("it asks the address C2 hangs existence on, and nothing else", async () => {
  const fetchImpl = answering(200);
  await door.communityDoorOpens(fetchImpl);
  assert.equal(door.COMMUNITY_POLICY, "/v1/community/v0/policy");
  assert.equal(fetchImpl.seen.length, 1);
  assert.equal(fetchImpl.seen[0].url, "/v1/community/v0/policy");
  assert.equal(fetchImpl.seen[0].init.headers.accept, "application/json");
  // 探针只能读：若哪天它变成 POST，每个部署都会回 405/404，门在所有地方关上，
  // 而上面这些断言仍然全绿 —— 正是本模块要防止的那种「静默消失」。
  assert.equal(fetchImpl.seen[0].init.method ?? "GET", "GET", "the probe must only read");
  assert.equal(fetchImpl.seen[0].init.body, undefined, "a probe carries no body");
});

test("the door's deadline is its own, shorter than a data request", async () => {
  // 门是个 UI 判断：它没有 pending 态、不重试，超时就是「侧栏没有入口」。
  // 借数据请求的 15s 给它，一次瞬时故障就会让入口整场消失。
  const shared = await import(pathToFileURL(join(WEB, "communitypath.js")).href);
  assert.equal(shared.PROBE_TIMEOUT_MS, 3_000);
  assert.equal(shared.REQUEST_TIMEOUT_MS, 15_000);
  assert.ok(
    shared.PROBE_TIMEOUT_MS < shared.REQUEST_TIMEOUT_MS,
    "门的期限必须比人正在等的请求更短",
  );
});

test("the mount point is read from one place, so the door cannot drift", async () => {
  const shared = await import(pathToFileURL(join(WEB, "communitypath.js")).href);
  const community = await import(pathToFileURL(join(WEB, "community.js")).href);
  assert.equal(door.COMMUNITY_POLICY, `${shared.COMMUNITY_MOUNT}/policy`);
  assert.equal(community.BASE, shared.COMMUNITY_MOUNT);
});

/* ---------------------------------------------------- 唯一的那次 DOM 写入 */

test("revealDoor shows the link the probe opened", () => {
  const doc = docWith({ hidden: true });
  assert.equal(door.revealDoor(doc, true), true);
  assert.equal(doc.element.hidden, false);
});

test("revealDoor keeps it hidden when the profile is absent", () => {
  const doc = docWith({ hidden: false });
  assert.equal(door.revealDoor(doc, false), true);
  assert.equal(doc.element.hidden, true);
});

test("revealDoor says so when the element is missing, instead of throwing", async () => {
  // id 写错（#community → #commmunity）的症状正是「链接永不出现」，
  // 与「这个部署没有社区」长得一模一样：所以它必须既返回 false，也留痕。
  const doc = { getElementById: () => null };
  const { verdict, said } = await captureWarnings(async () => door.revealDoor(doc, true));
  assert.equal(verdict, false);
  assert.equal(said.length, 1, "id 写错也是故障，不能静默");
  assert.match(said[0][1], /no #community element/);
});

test("revealDoor survives a page with no document at all", async () => {
  const { verdict, said } = await captureWarnings(async () => {
    assert.equal(door.revealDoor(null, true), false);
    assert.equal(door.revealDoor({}, true), false);
    return true;
  });
  assert.equal(verdict, true);
  assert.equal(said.length, 2, "两次都要留痕");
});
