import test from "node:test";
import assert from "node:assert/strict";

import { BEAT, OWNER_KEY, TTL, createTabLock, electLeader } from "../../src/oacp/web/agent/tablock.js";

const NOW = 1_000_000;

function fakeStorage() {
  const memory = new Map();
  const storage = {
    writes: 0,
    reads: 0,
    memory,
    getItem: (key) => {
      storage.reads += 1;
      return memory.has(key) ? memory.get(key) : null;
    },
    setItem: (key, value) => {
      storage.writes += 1;
      memory.set(key, String(value));
    },
    removeItem: (key) => memory.delete(key),
  };
  return storage;
}

/** 一个能投递消息的 BroadcastChannel 替身：真频道在测试里不建（会拖住进程）。 */
function fakeChannelHub() {
  const byName = new Map();
  class FakeBroadcastChannel {
    constructor(name) {
      this.name = name;
      this.onmessage = null;
      if (!byName.has(name)) byName.set(name, new Set());
      byName.get(name).add(this);
    }
    postMessage(data) {
      for (const other of byName.get(this.name) || []) {
        if (other !== this) other.onmessage?.({ data });
      }
    }
    close() {
      byName.get(this.name)?.delete(this);
    }
  }
  return {
    FakeBroadcastChannel,
    deliver: (name, data) => {
      for (const channel of byName.get(name) || []) channel.onmessage?.({ data });
    },
  };
}

/** A tab lock wired to a fake store, a manual clock and no BroadcastChannel. */
function harness(
  t,
  { storage = fakeStorage(), onChange, ownerKey, channelName, startAt, timers = true, channel = null } = {},
) {
  if (timers) t.mock.timers.enable({ apis: ["setInterval"] });
  // A real channel would keep this test process alive after the run.
  const RealChannel = globalThis.BroadcastChannel;
  if (channel) globalThis.BroadcastChannel = channel;
  else delete globalThis.BroadcastChannel;
  t.after(() => {
    if (channel) delete globalThis.BroadcastChannel;
    if (RealChannel) globalThis.BroadcastChannel = RealChannel;
  });
  const clock = { now: startAt ?? NOW };
  const flips = [];
  const lock = createTabLock({
    storage,
    now: () => clock.now,
    onChange: onChange || ((leader) => flips.push(leader)),
    ...(ownerKey ? { ownerKey } : {}),
    ...(channelName ? { channelName } : {}),
  });
  return { lock, clock, flips, storage };
}

test("no holder: take the lock", () => {
  assert.equal(electLeader({ tabId: "a", startedAt: 1 }, null, NOW), true);
});

test("a fresh holder keeps it", () => {
  const beat = { tabId: "a", startedAt: 1, ts: NOW - 500 };
  assert.equal(electLeader({ tabId: "b", startedAt: 2 }, beat, NOW), false);
});

test("a stale holder is replaced, even by a later tab", () => {
  const beat = { tabId: "a", startedAt: 1, ts: NOW - TTL - 1 };
  assert.equal(electLeader({ tabId: "b", startedAt: 2 }, beat, NOW), true);
});

test("two tabs at the same instant agree on the same winner", () => {
  const earlier = { tabId: "a", startedAt: 5, ts: NOW };
  const later = { tabId: "b", startedAt: 6, ts: NOW };
  // The earlier tab keeps it, and the later one yields — both computed from the
  // same heartbeat, so neither can conclude "I win".
  assert.equal(electLeader(earlier, later, NOW), true);
  assert.equal(electLeader(later, earlier, NOW), false);
});

test("the same start time is broken by tabId, deterministically", () => {
  const a = { tabId: "aaa", startedAt: 5, ts: NOW };
  const b = { tabId: "bbb", startedAt: 5, ts: NOW };
  assert.equal(electLeader(a, b, NOW), true);
  assert.equal(electLeader(b, a, NOW), false);
});

test("a heartbeat with no timestamp is treated as dead", () => {
  assert.equal(electLeader({ tabId: "b", startedAt: 2 }, { tabId: "a", startedAt: 1 }, NOW), true);
});

test("a heartbeat from the future is dead too, not fresh forever", () => {
  // Clock rollback after a crashed holder, or a skewed write.
  const beat = { tabId: "a", startedAt: 1, ts: NOW + 60_000 };
  assert.equal(electLeader({ tabId: "b", startedAt: 2 }, beat, NOW), true);
});

test("a page restored from bfcache re-arms the beat with resume()", (t) => {
  const { lock, clock, flips, storage } = harness(t);

  assert.equal(lock.start(), true);
  assert.ok(storage.memory.has(OWNER_KEY), "the holder publishes a beat");

  // `pagehide` while the page is parked: the lock and the beat both go, because
  // the page may never come back.
  lock.release();
  assert.equal(lock.isLeader, false);
  assert.ok(!storage.memory.has(OWNER_KEY));

  // Restored: same page, listeners and channel intact — only the interval is gone.
  lock.resume();
  assert.equal(lock.isLeader, true, "resume() re-claims the lock");
  assert.deepEqual(flips, [true, false, true]);

  clock.now += BEAT;
  storage.writes = 0;
  t.mock.timers.tick(BEAT);
  assert.equal(storage.writes, 1, "exactly one heartbeat, not two");
  assert.equal(JSON.parse(storage.memory.get(OWNER_KEY)).ts, clock.now, "the beat is fresh again");

  // Idempotence: a second pageshow must not stack another interval.
  lock.resume();
  clock.now += BEAT;
  storage.writes = 0;
  t.mock.timers.tick(BEAT);
  assert.equal(storage.writes, 1, "resume() does not double the heartbeat");
});

test("resume() before start() does nothing", (t) => {
  const { lock, storage } = harness(t);
  lock.resume();
  t.mock.timers.tick(BEAT);
  assert.equal(storage.writes, 0, "no beat, no lock, and nothing registered to drive it");
  assert.equal(lock.isLeader, false);
});

test("start() twice does not stack a second heartbeat", (t) => {
  const { lock, clock, storage } = harness(t);
  assert.equal(lock.start(), true);
  assert.equal(lock.start(), true, "the second call reports the same answer");
  clock.now += BEAT;
  storage.writes = 0;
  t.mock.timers.tick(BEAT);
  assert.equal(storage.writes, 1, "one interval, one beat");
});

test("two locks with different ownerKey do not contend with each other", (t) => {
  // 面板页与本体图页的助手各自一把锁：同一个浏览器里两把锁必须能同时当 leader，
  // 否则两页互相抢锁、后开的那页永远拿不到。ownerKey 就是这条分界线。
  const storage = fakeStorage();
  const pageOwner = "oacp.ontology.agent.owner.a_1";
  const panel = harness(t, { storage });
  const page = harness(t, {
    storage,
    ownerKey: pageOwner,
    channelName: "oacp.ontology.agent",
    timers: false,
  });

  assert.equal(panel.lock.start(), true);
  assert.equal(page.lock.start(), true, "a different ownerKey is a different lock");
  assert.deepEqual(panel.flips, [true]);
  assert.deepEqual(page.flips, [true]);
  assert.ok(storage.memory.has(OWNER_KEY), "the panel lock keeps its own beat");
  assert.ok(storage.memory.has(pageOwner), "the ontology lock publishes under its own key");

  // 释放其中一把不该动到另一把的心跳。
  page.lock.release();
  assert.equal(page.lock.isLeader, false);
  assert.equal(panel.lock.isLeader, true, "the panel lock is untouched");
  assert.ok(!storage.memory.has(pageOwner));
  assert.ok(storage.memory.has(OWNER_KEY), "the panel lock's beat survives");

  // 心跳照常：面板锁只写自己那一把。
  panel.clock.now += BEAT;
  storage.writes = 0;
  t.mock.timers.tick(BEAT);
  assert.equal(storage.writes, 1, "only the surviving lock beats");
});

test("two locks sharing one ownerKey still elect exactly one leader", (t) => {
  // 镜像：分 key 不能顺手把「一页一个连接」放松掉 —— 同一个 ownerKey 的两把锁
  // （同一页的两个标签页）必须仍只有一个 leader。
  const storage = fakeStorage();
  const ownerKey = "oacp.ontology.agent.owner.a_1";
  const first = harness(t, { storage, ownerKey, channelName: "oacp.ontology.agent" });
  first.lock.start();
  // 后开的那一页晚了一毫秒：同一把 ownerKey 下，先到的那个保住锁。
  const second = harness(t, {
    storage,
    ownerKey,
    channelName: "oacp.ontology.agent",
    startAt: NOW + 1,
    timers: false,
  });
  second.lock.start();
  assert.equal(first.lock.isLeader, true, "the earlier tab keeps the lock");
  assert.equal(second.lock.isLeader, false, "the later tab yields");
});

test("a release on a shared channel only wakes the lock with the same ownerKey", (t) => {
  // 本体图页按 agentId 分锁，但频道名是共用的：别人的 release 不该叫醒这边。
  const hub = fakeChannelHub();
  const storage = fakeStorage();
  const { lock } = harness(t, {
    storage,
    ownerKey: "oacp.ontology.agent.owner.a",
    channelName: "oacp.ontology.agent",
    channel: hub.FakeBroadcastChannel,
  });
  assert.equal(lock.start(), true);

  const reads = storage.reads;
  hub.deliver("oacp.ontology.agent", { type: "release", ownerKey: "oacp.ontology.agent.owner.b" });
  assert.equal(storage.reads, reads, "a foreign ownerKey's release is ignored");
  assert.equal(lock.isLeader, true);

  hub.deliver("oacp.ontology.agent", { type: "release", ownerKey: "oacp.ontology.agent.owner.a" });
  assert.ok(storage.reads > reads, "a matching ownerKey's release wakes the lock");
});

test("no storage at all: every tab proceeds alone", (t) => {
  // Nothing can coordinate (private mode, or no `localStorage` at all); the
  // fallback is documented, so pin it: leader immediately, announced once, no beat.
  const flips = [];
  const { lock } = harness(t, { storage: null, onChange: (leader) => flips.push(leader) });
  assert.equal(lock.start(), true);
  assert.equal(lock.isLeader, true);
  assert.deepEqual(flips, [true], "the socket opens without ever coordinating");
  // The beat has nowhere to go, so evaluation must stay quiet and still be right.
  t.mock.timers.tick(BEAT);
  assert.equal(lock.isLeader, true);
  assert.deepEqual(flips, [true], "no repeated announcements");
});
