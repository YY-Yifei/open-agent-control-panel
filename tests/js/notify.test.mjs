/* 「任务完成提醒」的纯规则，在 node 里直接钉。
 *
 * 这个文件守三件事：
 *   1. 偏好读回**宽松**、写入**严格** —— 坏存储不该让人打开页面就看见一个
 *      错位的设置；而名字/类型写坏的写入必须报错，不许「什么都没发生、
 *      却回一个成功」（layout.js 的 `sidebar`/`side` 吃过这个亏）。
 *   2. 一次完成该不该提醒，只由 `completionPlan` 回答 —— 页面里那条轮询
 *      路径太贵，判据不能只活在它里面。
 *   3. 音效排得出来、音量真的生效、没有 AudioContext 时安静地说「没有」。
 */

import test from "node:test";
import assert from "node:assert/strict";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "src", "oacp", "web");
const {
  NOTIFY_KEY,
  SOUND_NAMES,
  VOLUME,
  completionPlan,
  createNotifyStore,
  defaults,
  finishedTurn,
  noteSchedule,
  parseNotify,
  playSound,
  primeSound,
  serializeNotify,
} = await import(pathToFileURL(join(WEB, "notify.js")).href);

function memoryStorage() {
  const data = new Map();
  return {
    getItem: (key) => (data.has(key) ? data.get(key) : null),
    setItem: (key, value) => data.set(key, String(value)),
  };
}

test("the defaults are the promised ones: reminders on, sound on, desktop off", () => {
  assert.deepEqual(defaults(), {
    enabled: true,
    sound: true,
    tone: "chime",
    volume: VOLUME.default,
    backgroundOnly: false,
    desktop: false,
  });
  assert.ok(SOUND_NAMES.includes(defaults().tone));
});

test("a bad stored value falls back one field at a time", () => {
  // 一个字段坏了不该把整份偏好一起扔掉：声音关掉是人的选择，别因为音色读不懂
  // 就把它重新打开。
  const parsed = parseNotify(
    JSON.stringify({ v: 1, enabled: false, sound: "no", tone: "ding", volume: 140 }),
  );
  assert.equal(parsed.enabled, false, "a valid choice survives a broken neighbour");
  assert.equal(parsed.sound, true, "a string is not a boolean choice");
  assert.equal(parsed.tone, "chime", "an unknown tone falls back to the default");
  assert.equal(parsed.volume, 100, "a volume above the range is clamped");
});

test("nothing stored, bad JSON, an array, or another version all read as defaults", () => {
  for (const raw of [null, undefined, "", "{", "[]", JSON.stringify({ v: 2, enabled: false })]) {
    assert.deepEqual(parseNotify(raw), defaults(), String(raw));
  }
});

test("a blank stored volume is a broken value, not a silent zero", () => {
  // Number("") 是 0：放过去的话，一份读坏的存储会把人悄悄变静音。
  assert.equal(parseNotify(JSON.stringify({ v: 1, volume: "" })).volume, VOLUME.default);
  assert.equal(parseNotify(JSON.stringify({ v: 1, volume: "   " })).volume, VOLUME.default);
});

test("serialize writes a version and only effective values", () => {
  const stored = JSON.parse(serializeNotify({ enabled: false, volume: 999, tone: "bell" }));
  assert.equal(stored.v, 1);
  assert.equal(stored.enabled, false);
  assert.equal(stored.volume, 100);
  assert.equal(stored.tone, "bell");
});

test("apply refuses a field name it does not know", () => {
  const store = createNotifyStore({ storage: memoryStorage() });
  assert.throws(() => store.apply({ mute: true }), /unknown notify field: mute/);
  assert.deepEqual(store.state, { ...defaults(), adjusted: [] }, "a refused write changes nothing");
});

test("apply refuses 'false' where a boolean belongs", () => {
  const store = createNotifyStore({ storage: memoryStorage() });
  // Boolean("false") 是 true：放过去的话，一次读坏的调用会**打开**提醒，
  // 而调用方以为自己关掉了。
  assert.throws(() => store.apply({ enabled: "false" }), /enabled must be a boolean/);
  assert.equal(store.state.enabled, true);
});

test("apply refuses an explicit undefined instead of calling it a no-op", () => {
  const store = createNotifyStore({ storage: memoryStorage() });
  // 字段名写对了、值却是 undefined：静默跳过会回一个「成功」，而什么都没发生。
  assert.throws(() => store.apply({ sound: undefined }), /sound must be a boolean/);
  assert.throws(() => store.apply({ volume: undefined }), /volume must be a finite number/);
});

test("apply refuses an unknown tone, and reports a volume it had to clamp", () => {
  const store = createNotifyStore({ storage: memoryStorage() });
  assert.throws(() => store.apply({ tone: "ding" }), /unknown notify tone: ding/);
  const state = store.apply({ volume: 140 });
  assert.equal(state.volume, 100);
  assert.deepEqual(state.adjusted, ["volume 140 → 100"], "a clamped value is reported, never hidden");
});

test("a fractional volume is reported against the raw ask, not its rounded twin", () => {
  const store = createNotifyStore({ storage: memoryStorage() });
  // 100.4 被夹到 100、50.5 被取整到 51：都改了值，都该说。
  assert.deepEqual(store.apply({ volume: 100.4 }).adjusted, ["volume 100.4 → 100"]);
  assert.deepEqual(store.apply({ volume: 50.5 }).adjusted, ["volume 50.5 → 51"]);
  assert.deepEqual(store.apply({ volume: 60 }).adjusted, []);
});

test("a later unrelated apply does not re-report an old clamp", () => {
  const store = createNotifyStore({ storage: memoryStorage() });
  store.apply({ volume: 140 });
  // 生效值已经回写：夹过一次就说一次。否则之后每一次 get / set 都会重报
  // 「140 → 100」，而那次调用什么都没夹 —— 模型会照着这句话对用户重复。
  assert.deepEqual(store.apply({ enabled: false }).adjusted, []);
  assert.equal(store.state.volume, 100);
});

test("apply writes the effective values under the versioned key", () => {
  const storage = memoryStorage();
  const store = createNotifyStore({ storage });
  store.apply({ enabled: false, sound: false, tone: "blip", volume: 25, backgroundOnly: true });
  const stored = JSON.parse(storage.getItem(NOTIFY_KEY));
  assert.deepEqual(stored, {
    v: 1,
    enabled: false,
    sound: false,
    tone: "blip",
    volume: 25,
    backgroundOnly: true,
    desktop: false,
  });
});

test("a new store reads back what the last one wrote", () => {
  const storage = memoryStorage();
  createNotifyStore({ storage }).apply({ sound: false, tone: "bell" });
  const again = createNotifyStore({ storage });
  assert.equal(again.state.sound, false);
  assert.equal(again.state.tone, "bell");
});

test("reset restores every knob and tells the subscribers", () => {
  const storage = memoryStorage();
  const store = createNotifyStore({ storage });
  store.apply({ enabled: false, volume: 10 });
  const seen = [];
  const off = store.subscribe((state) => seen.push(state));
  store.reset();
  assert.deepEqual(store.state, { ...defaults(), adjusted: [] });
  assert.equal(seen.length, 1);
  assert.equal(seen[0].enabled, true);
  off();
  store.apply({ enabled: false });
  assert.equal(seen.length, 1, "unsubscribe takes effect");
  assert.equal(store.state.enabled, false);
});

test("a storage that throws does not take the preferences with it", () => {
  const hostile = {
    getItem() {
      throw new Error("private mode");
    },
    setItem() {
      throw new Error("quota");
    },
  };
  const store = createNotifyStore({ storage: hostile });
  assert.deepEqual(store.state, { ...defaults(), adjusted: [] });
  const state = store.apply({ sound: false });
  assert.equal(state.sound, false, "the choice still holds for this page view");
});

test("a completion plan answers off / watching / denied permission", () => {
  const base = defaults();
  assert.deepEqual(completionPlan({ ...base, enabled: false }), {
    notify: false,
    sound: false,
    desktop: false,
    reason: "disabled",
  });
  // 选了「只在后台提醒」，而页面就在眼前：一句提示都不该有。
  assert.deepEqual(completionPlan({ ...base, backgroundOnly: true }, { hidden: false }), {
    notify: false,
    sound: false,
    desktop: false,
    reason: "visible",
  });
  // 页面在后台：有声、有系统通知（已授权时）。
  assert.deepEqual(
    completionPlan({ ...base, backgroundOnly: true, desktop: true }, { hidden: true, permission: "granted" }),
    { notify: true, sound: true, desktop: true, reason: "ok" },
  );
  // 没授权就不假装发了系统通知 —— 完成的那一刻没有用户手势，浏览器只会拒绝。
  assert.equal(
    completionPlan({ ...base, desktop: true }, { permission: "default" }).desktop,
    false,
  );
  // 音效关掉，或音量拖到 0：都不该响。
  assert.equal(completionPlan({ ...base, sound: false }).sound, false);
  assert.equal(completionPlan({ ...base, volume: 0 }).sound, false);
  assert.equal(completionPlan({ ...base }).sound, true);
});

test("only working→done on the same conversation is a completion", () => {
  assert.equal(finishedTurn({ id: "s1", state: "working" }, { id: "s1", state: "done" }), true);
  assert.equal(finishedTurn({ id: "s1", state: "working" }, { id: "s1", state: "failed" }), false);
  assert.equal(finishedTurn({ id: "s1", state: "working" }, { id: "s1", state: "canceled" }), false);
  assert.equal(finishedTurn({ id: "s1", state: "done" }, { id: "s1", state: "done" }), false);
  assert.equal(finishedTurn({ id: "s1", state: "working" }, { id: "s2", state: "done" }), false);
  assert.equal(finishedTurn(null, { id: "s1", state: "done" }), false);
  assert.equal(finishedTurn({ id: "s1", state: "working" }, null), false);
});

test("the schedule is silent at 0 and louder at 100", () => {
  assert.deepEqual(noteSchedule("chime", 0), []);
  const low = noteSchedule("chime", 10);
  const high = noteSchedule("chime", 100);
  assert.equal(low.length, high.length);
  assert.ok(low.length >= 2);
  assert.ok(high[0].gain > low[0].gain);
  // 音量只改响度，不改音高与时序：同一个音色在 10 和 100 上是同两声。
  assert.deepEqual(
    high.map((note) => [note.frequency, note.at]),
    low.map((note) => [note.frequency, note.at]),
  );
});

test("an unknown tone plays the default instead of nothing", () => {
  assert.deepEqual(noteSchedule("ding", 50), noteSchedule("chime", 50));
});

function fakeAudio({ state = "running", currentTime = 10 } = {}) {
  const calls = [];
  const destination = { name: "destination" };
  const context = {
    state,
    currentTime,
    destination,
    resume() {
      calls.push({ kind: "resume" });
      return Promise.resolve();
    },
    createOscillator() {
      return {
        type: "sine",
        frequency: {
          setValueAtTime(frequency, at) {
            calls.push({ kind: "frequency", frequency, at });
          },
        },
        connect(node) {
          calls.push({ kind: "osc.connect", node });
        },
        start(at) {
          calls.push({ kind: "start", at });
        },
        stop(at) {
          calls.push({ kind: "stop", at });
        },
      };
    },
    createGain() {
      return {
        gain: {
          setValueAtTime(value, at) {
            calls.push({ kind: "set", value, at });
          },
          exponentialRampToValueAtTime(value, at) {
            calls.push({ kind: "ramp", value, at });
          },
        },
        connect(node) {
          calls.push({ kind: "gain.connect", node });
        },
      };
    },
  };
  return { context, calls, destination };
}

test("playSound lays every note out on the context it was given", () => {
  const { context, calls, destination } = fakeAudio({ currentTime: 10 });
  assert.equal(playSound("chime", 100, { context }), true);

  const starts = calls.filter((call) => call.kind === "start").map((call) => call.at);
  // 两音符：10 + 0.02 与 10 + 0.02 + 0.1 —— 0.02 是「现在之后一点点」的
  // 统一偏移，避免第一颗音落在已经过去的时间点。
  assert.deepEqual(starts, [10.02, 10.12]);
  assert.equal(calls.filter((call) => call.kind === "frequency").length, 2);
  // 收尾 = 起点 + 时长 + 30ms 余量（10.02+0.18+0.03 / 10.12+0.45+0.03）。
  // 保留三位小数再比：浮点加法的尾巴不是这条测试要说的事。
  assert.deepEqual(
    calls.filter((call) => call.kind === "stop").map((call) => Number(call.at.toFixed(3))),
    [10.23, 10.6],
  );
  // 包络：每个音符先到 0.0001（指数 ramp 不能落 0），再上、再下。
  const ramps = calls.filter((call) => call.kind === "ramp");
  assert.equal(ramps.length, 4);
  assert.ok(ramps[0].value > 0.0001);
  assert.equal(ramps[1].value, 0.0001);
  assert.equal(calls.filter((call) => call.kind === "gain.connect").length, 2);
  assert.ok(calls.filter((call) => call.kind === "gain.connect").every((call) => call.node === destination));
});

test("volume 0 schedules nothing at all", () => {
  const { context, calls } = fakeAudio();
  assert.equal(playSound("chime", 0, { context }), false);
  assert.deepEqual(calls, []);
});

test("a context that cannot build nodes answers false instead of throwing", () => {
  const context = {
    state: "running",
    currentTime: 0,
    destination: {},
    createOscillator() {
      throw new Error("device gone");
    },
  };
  assert.equal(playSound("chime", 60, { context }), false);
});

test("no AudioContext in this runtime is 'no sound', not an exception", () => {
  assert.equal(typeof globalThis.AudioContext, "undefined", "this guard is for node");
  assert.equal(playSound("chime", 60), false);
});

test("primeSound resumes a suspended context", () => {
  const { context, calls } = fakeAudio({ state: "suspended" });
  const Ctor = function Audio() {
    return context;
  };
  assert.equal(primeSound({ AudioContextImpl: Ctor }), true);
  assert.deepEqual(calls, [{ kind: "resume" }]);
});

test("an injected constructor is used instead of the cache, and is not cached", () => {
  // 先把模块级缓存填上：不种缓存的话，注入路径怎么走这条测试都会绿。
  const { context } = fakeAudio({ state: "running" });
  const Real = function Audio() {
    return context;
  };
  globalThis.AudioContext = Real;
  try {
    assert.equal(primeSound(), true, "the module now holds a cached context");
    const Broken = function Audio() {
      throw new Error("blocked before a user gesture");
    };
    assert.equal(primeSound({ AudioContextImpl: Broken }), false, "注入的实现必须被调用");
    // 注入不进缓存：坏实现失败之后，页面原来那份上下文还在。
    assert.equal(primeSound(), true, "the failure did not evict the page's own context");
  } finally {
    delete globalThis.AudioContext;
  }
});
