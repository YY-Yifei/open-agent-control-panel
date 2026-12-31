import test from "node:test";
import assert from "node:assert/strict";

import {
  createCatalog,
  validateArguments,
  POLICY_TIERS,
  MAX_RESULT_CHARS,
} from "../../src/oacp/web/agent/catalog.js";
import { EDGE_KINDS } from "../../src/oacp/web/ontologygraph.js";
import { createGraphSeam } from "../../src/oacp/web/ontologypage.js";

// Node < 20 does not expose `crypto` as a global; `postLabel` → `keyThumbprint`
// asks `globalThis.crypto` (the same shim as `community.test.mjs`).
if (!globalThis.crypto) globalThis.crypto = (await import("node:crypto")).webcrypto;

const NAME = /^[a-z][a-z0-9_]{0,63}$/;

function fakeHost(overrides = {}) {
  const calls = [];
  const api = async (path, init) => {
    calls.push({ path, init });
    if (overrides.api) return overrides.api(path, init);
    return { items: [], counts: { agents: 0, sessions: 0, tasks: 0 } };
  };
  const ui = {
    setTheme: (theme) => calls.push({ setTheme: theme }),
    setLang: (lang) => calls.push({ setLang: lang }),
    toast: (text) => calls.push({ toast: text }),
    draft: (text) => calls.push({ draft: text }),
    modal: ({ title }) => calls.push({ modal: title }),
    notify: async () => calls.push({ notify: true }),
    open: async ({ kind, id }) => {
      calls.push({ open: `${kind}:${id}` });
      return id;
    },
    download: async (id) => {
      calls.push({ download: id });
      return `file-${id}.png`;
    },
    attach: async (id) => {
      calls.push({ attach: id });
      return `file-${id}.png`;
    },
    preview: async (id) => {
      calls.push({ preview: id });
      return `file-${id}.txt`;
    },
    clientInfo: () => ({ viewport: "800x600" }),
    // 布局接缝。默认返回一个「什么都正常」的快照；`overrides.layout` 可以换成
    // 一个夹过值的版本，`null` 表示这个宿主根本没有布局（其它宿主确实没有）。
    layout: (patch) => {
      calls.push({ layout: patch });
      if (overrides.layout === null) return null;
      if (overrides.layout) return overrides.layout(patch);
      return {
        side: 268,
        drawer: 400,
        reading: "comfortable",
        readingWidth: 760,
        docked: true,
        adjusted: [],
        wanted: { side: 268, drawer: 400, reading: "comfortable", docked: true },
      };
    },
    // 完成提醒接缝。默认一份「都开着、系统通知还没授权」的快照；
    // overrides.notifySettings 可以换成「被浏览器拦下」的那一种。
    notifySettings: async (patch) => {
      calls.push({ notifySettings: patch });
      if (overrides.notifySettings) return overrides.notifySettings(patch);
      return notifySnapshot();
    },
    confirm: async ({ title, sub }) => {
      calls.push({ confirm: title, sub });
      return overrides.approve;
    },
    // 社区接缝。默认「这个部署有社区、正文上限 16384」；`overrides.community`
    // 换成 `null` 表示这一页没有社区（别的宿主确实没有）。
    community:
      overrides.community === null
        ? null
        : overrides.community || {
            policy: async () => {
              calls.push({ community: "policy" });
              return {
                maxBodyBytes: 16384,
                maxPageSize: 50,
                maxReplyDepth: 8,
                rateLimit: { postsPerHourPerKey: 10, postsPerHourPerIp: 60 },
                contact: "ops@example.com",
              };
            },
            posts: async (query) => {
              calls.push({ community: "posts", query });
              return { items: [], nextCursor: null };
            },
            post: async (id) => {
              calls.push({ community: "post", id });
              return samplePost({ id });
            },
            identity: async () => {
              calls.push({ community: "identity" });
              return { kid: "Alice" };
            },
            publish: async (request) => {
              calls.push({ community: "publish", request });
              return { id: "p_new", inReplyTo: request.inReplyTo };
            },
          },
  };
  return { api, ui, calls };
}

/** 一条帖，字段与服务端 `envelope.list_view` 一致（多一个 card 就是 single_view）。 */
function samplePost(overrides = {}) {
  return {
    id: "p_1",
    authorType: "human",
    authorKey: { kty: "EC", crv: "P-256", x: "x", y: "y", kid: "Alice" },
    cardHash: null,
    createdAt: "2026-12-22T10:00:00Z",
    body: "hello **world**",
    inReplyTo: null,
    sig: "sig",
    receivedAt: "2026-12-22T10:00:01Z",
    depth: 0,
    authorKeyAttested: true,
    ...overrides,
  };
}

/** 一份「都开着、系统通知还没授权」的宿主快照；每条测试只覆写它关心的字段。 */
function notifySnapshot(overrides = {}) {
  return {
    enabled: true,
    sound: true,
    tone: "chime",
    volume: 60,
    backgroundOnly: false,
    desktop: false,
    permission: "default",
    desktopBlocked: "",
    adjusted: [],
    ...overrides,
  };
}

test("every declaration is a legal name with an object schema, and none repeat", () => {
  const { api, ui } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "delegate" });
  assert.equal(catalog.declarations.length, 37);
  const names = catalog.declarations.map((item) => item.name);
  assert.equal(new Set(names).size, names.length, "duplicate function name");
  for (const declaration of catalog.declarations) {
    assert.match(declaration.name, NAME);
    assert.equal(declaration.parameters.type, "object", declaration.name);
    assert.ok(Number.isInteger(declaration.timeoutMs) && declaration.timeoutMs >= 1, declaration.name);
    assert.ok(declaration.description.length > 0, declaration.name);
  }
});

test("the policy decides what is even declared", () => {
  const { api, ui } = fakeHost();
  const sizes = {};
  for (const policy of ["read", "act", "all", "delegate"]) {
    sizes[policy] = createCatalog({ api, ui, policy }).declarations.length;
  }
  assert.deepEqual(sizes, { read: 29, act: 34, all: 36, delegate: 37 });
  // Inspection is `read` by construction, not by policy: the server opens the
  // file with mode=ro + query_only, so a write fails inside SQLite.
  const read = createCatalog({ api, ui, policy: "read" }).names;
  assert.ok(read.includes("panel_db_schema"));
  assert.ok(read.includes("panel_db_query"));
  // The delegate capability is the one that can make one agent drive another.
  const all = createCatalog({ api, ui, policy: "all" }).names;
  assert.ok(!all.includes("panel_send_message"));
  assert.ok(POLICY_TIERS.read.length === 1);
});

test("ui_layout reports what the page actually did, including what it clamped", async () => {
  const { api, ui } = fakeHost({
    layout: () => ({
      side: 480,
      drawer: 340,
      reading: "wide",
      readingWidth: 1100,
      docked: false,
      adjusted: ["drawer 400px → 340px", "docked → overlay (the window is too narrow to dock)"],
      wanted: { side: 480, drawer: 400, reading: "wide", docked: true },
    }),
  });
  const catalog = createCatalog({ api, ui, policy: "read" });

  // 布局是 read 档：`--agent-policy read` 下也要拿得到（它不动数据）。
  assert.ok(catalog.names.includes("ui_layout"));

  const result = await catalog.execute({ name: "ui_layout", arguments: {}, deadlineMs: 5000 });
  assert.equal(result.status, "ok");
  const text = result.parts[0].text;
  assert.match(text, /reading=wide/);
  assert.match(text, /sidebar=480px/);
  assert.match(text, /overlay/);
  // 夹过的值必须说出来：模型要 400 拿到 340，若回它「drawer=400」，
  // 它下一句话就是错的。
  assert.match(text, /adjusted: drawer 400px → 340px/);
});

test("ui_layout: out-of-range widths and unknown presets never reach the body", async () => {
  const { api, ui, calls } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read" });
  // schema 的 min/max 就是 layout.js 的边界（不是第二份数字），所以这里同时
  // 在钉「两边是同一个来源」：模型不可能请求一个控制器收不到的宽度。
  for (const args of [{ drawer: 700 }, { drawer: 300 }, { sidebar: 100 }, { sidebar: 481 }, { reading: "narrow" }]) {
    const result = await catalog.execute({ name: "ui_layout", arguments: args, deadlineMs: 5000 });
    assert.equal(result.reason, "ARGUMENTS_INVALID", JSON.stringify(args));
  }
  assert.equal(calls.find((item) => item.layout), undefined, "被拒的调用不该碰过布局");
});

test("ui_layout says a 'full' column fills the area instead of 'nullpx'", async () => {
  const { api, ui } = fakeHost({
    layout: () => ({
      side: 268,
      drawer: 400,
      reading: "full",
      readingWidth: null,
      docked: true,
      adjusted: [],
      wanted: { side: 268, drawer: 400, reading: "full", docked: true },
    }),
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({ name: "ui_layout", arguments: {}, deadlineMs: 5000 });
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /fills the main area/);
  // `nullpx` 就是这条分支曾经会吐出来的东西。
  assert.doesNotMatch(result.parts[0].text, /nullpx/);
});

test("ui_layout refuses reset-with-fields and set-without-fields", async () => {
  const { api, ui, calls } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read" });

  // 复位是「全部还原」，带字段一定是模型理解错了：静默丢掉字段等于告诉它
  // 「复位 + reading=wide」两件事都做了。
  const withFields = await catalog.execute({
    name: "ui_layout",
    arguments: { action: "reset", reading: "wide" },
    deadlineMs: 5000,
  });
  assert.equal(withFields.status, "error");
  assert.match(withFields.parts[0].text, /reset ignores the other fields/);

  // set 但一个字段都没给：别的宿主只会回现状，不会抛 —— 所以判在这里。
  const empty = await catalog.execute({ name: "ui_layout", arguments: { action: "set" }, deadlineMs: 5000 });
  assert.equal(empty.status, "error");
  assert.match(empty.parts[0].text, /needs at least one of/);

  assert.equal(calls.find((item) => item.layout), undefined, "两次拒绝都不该碰过布局");
});

test("ui_layout: fields without an action mean set, not a silent no-op", async () => {
  const { api, ui, calls } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "ui_layout",
    arguments: { reading: "wide" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  const call = calls.find((item) => item.layout);
  assert.equal(call.layout.action, "set", "只带字段就该当成 set，否则模型什么也改不了");
  assert.equal(call.layout.reading, "wide");
});

test("ui_layout refuses to look like it honoured a field it was told to ignore", async () => {
  const { api, ui, calls } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "ui_layout",
    arguments: { action: "get", reading: "wide" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "error");
  assert.match(result.parts[0].text, /action=get only reads/);
  assert.equal(calls.find((item) => item.layout), undefined, "报错了就不该已经动过布局");
});

test("ui_layout says the page has no layout instead of failing with a TypeError", async () => {
  const { api, ui } = fakeHost({ layout: null });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({ name: "ui_layout", arguments: {}, deadlineMs: 5000 });
  assert.equal(result.status, "error");
  // 「这个页面没有布局」必须是**说人话**的文案。`reason` 在有错误文案时一律是
  // EXECUTION_FAILED（这个目录的统一约定），所以判据在文案上：不能是
  // TypeError 那句 `ui.layout is not a function`。
  assert.match(result.parts[0].text, /this page has no layout to read/);
  assert.doesNotMatch(result.parts[0].text, /is not a function/);
});

test("ui_notify_settings reads the completion reminder as it really is", async () => {
  const { api, ui, calls } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read" });
  // read 档也要有它：只改这台浏览器里的偏好，不动任何数据（与 ui_layout 同理）。
  assert.ok(catalog.names.includes("ui_notify_settings"));

  const result = await catalog.execute({ name: "ui_notify_settings", arguments: {}, deadlineMs: 5000 });
  assert.equal(result.status, "ok");
  // 不带字段就是**读**：假宿主不管收到什么 action 都回同一份快照，不钉住这一条
  // 的话，run 把 get 写成 set 也照样绿。
  assert.equal(calls.find((call) => call.notifySettings)?.notifySettings.action, "get");
  const text = result.parts[0].text;
  assert.match(text, /enabled=true/);
  assert.match(text, /sound=true tone=chime volume=60/);
  assert.match(text, /backgroundOnly=false/);
  // 没授权时说清「还差人去点一下」，而不是丢一个 desktop=false 让人猜。
  assert.match(text, /desktop=false \(system notification: not granted yet/);
});

test("ui_notify_settings: fields without an action mean set, not a silent no-op", async () => {
  const { api, ui, calls } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "ui_notify_settings",
    arguments: { sound: false, tone: "bell", volume: 30 },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  const notify = calls.filter((call) => call.notifySettings).at(-1);
  assert.ok(notify, "the tool should reach the notify seam");
  const sent = notify.notifySettings;
  assert.equal(sent.action, "set");
  assert.equal(sent.sound, false);
  assert.equal(sent.tone, "bell");
  assert.equal(sent.volume, 30);
  // 「不传」是**键不存在**，不是键存在而值为 undefined：控制器把显式
  // undefined 当成写坏（notify.js 的 apply 有测试钉住），替模型补一串
  // undefined 会把一次合法的部分修改变成一个错误的来源。
  assert.equal("enabled" in sent, false, "未提及的字段不传，别替用户改它");
  assert.equal("backgroundOnly" in sent, false);
  assert.equal("desktop" in sent, false);

  // 总开关也必须真的被转发：只钉住 sound/tone/volume 的话，一次把 enabled
  // 丢掉的重构照样绿，而「关掉提醒」正是最常被用的那个开关。
  const toggled = await catalog.execute({
    name: "ui_notify_settings",
    arguments: { enabled: false, backgroundOnly: true },
    deadlineMs: 5000,
  });
  assert.equal(toggled.status, "ok");
  const toggledCall = calls.filter((call) => call.notifySettings).at(-1);
  assert.ok(toggledCall, "the tool should reach the notify seam");
  assert.equal(toggledCall.notifySettings.enabled, false);
  assert.equal(toggledCall.notifySettings.backgroundOnly, true);
});

test("ui_notify_settings reports a clamp the page had to make", async () => {
  const { api, ui } = fakeHost({
    notifySettings: () => notifySnapshot({ volume: 100, adjusted: ["volume 101 → 100"] }),
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  // 用 get：volume 在 schema 里本来就有 0~100 的边界，101 根本到不了
  // 页面。这条要覆盖的是「页面自己夹过值」的回传路径（比如从旧存储
  // 读回 101，或宿主侧改了范围）。
  const result = await catalog.execute({
    name: "ui_notify_settings",
    arguments: {},
    deadlineMs: 5000,
  });
  // 页面夹过音量：模型必须原样转述，不能照着 101 往下说。
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /adjusted: volume 101 → 100/);
});

test("ui_notify_settings says out loud that volume 0 means silence", async () => {
  const { api, ui } = fakeHost({
    notifySettings: () => notifySnapshot({ volume: 0 }),
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({ name: "ui_notify_settings", arguments: {}, deadlineMs: 5000 });
  // sound=true 但音量为 0 时浏览器不会响：别让模型说「会响」。
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /volume=0 \(volume 0 = silent\)/);
});

test("ui_notify_settings reports a desktop switch the browser blocked", async () => {
  const seen = [];
  const { api, ui } = fakeHost({
    notifySettings: (patch) => {
      seen.push(patch);
      return notifySnapshot({ permission: "denied", desktopBlocked: "denied" });
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "ui_notify_settings",
    arguments: { desktop: true },
    deadlineMs: 5000,
  });
  // 拦截发生在页面那一侧：请求本身必须如实送到接缝，否则这条测试只证明
  // 「返回里有一句固定的话」，而不证明 desktop 真的被转发了。
  assert.equal(seen.length, 1);
  assert.equal(seen[0].action, "set");
  assert.equal(seen[0].desktop, true);
  // desktop 没落地必须说出来：模型照着"已打开"往下讲，用户会等一条永远不来的通知。
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /desktop=false/);
  assert.match(result.parts[0].text, /desktop stayed off: the browser denied notification permission/);
});

test("ui_notify_settings explains a desktop switch nobody has granted yet", async () => {
  const { api, ui } = fakeHost({
    notifySettings: () => notifySnapshot({ desktopBlocked: "prompt-required" }),
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "ui_notify_settings",
    arguments: { desktop: true },
    deadlineMs: 5000,
  });
  // 最常见的路径：从没打开过设置面板的人。这句话会被模型原样转述。
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /desktop=false/);
  assert.match(result.parts[0].text, /desktop stayed off: notification permission was not granted yet/);
});

test("ui_notify_settings reports a desktop switch that landed", async () => {
  const { api, ui } = fakeHost({
    notifySettings: () => notifySnapshot({ desktop: true, permission: "granted" }),
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "ui_notify_settings",
    arguments: { desktop: true },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /desktop=true \(system notification: granted\)/);
  assert.doesNotMatch(result.parts[0].text, /desktop stayed off/);
});

test("ui_notify_settings reset forwards reset and restores everything", async () => {
  // 复位之前是一份被改过的偏好；宿主只在真的收到 reset 时才回默认值 ——
  // 工具要是把 reset 写丢了，回话里读到的还是这份旧值，测试就会红。
  const { api, ui, calls } = fakeHost({
    notifySettings: (patch) =>
      patch.action === "reset"
        ? notifySnapshot()
        : notifySnapshot({ sound: false, tone: "bell", volume: 10 }),
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "ui_notify_settings",
    arguments: { action: "reset" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  const resetCall = calls.filter((call) => call.notifySettings).at(-1);
  assert.ok(resetCall, "the tool should reach the notify seam");
  assert.equal(resetCall.notifySettings.action, "reset");
  // 复位必须回的是默认值，而不是复位前的残留。
  assert.match(result.parts[0].text, /enabled=true/);
  assert.match(result.parts[0].text, /sound=true tone=chime volume=60/);
});

test("ui_notify_settings refuses get-with-fields, reset-with-fields and an empty set", async () => {
  const { api, ui, calls } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read" });

  const get = await catalog.execute({
    name: "ui_notify_settings",
    arguments: { action: "get", volume: 10 },
    deadlineMs: 5000,
  });
  assert.equal(get.status, "error");
  assert.match(get.parts[0].text, /action=get only reads/);

  const reset = await catalog.execute({
    name: "ui_notify_settings",
    arguments: { action: "reset", sound: true },
    deadlineMs: 5000,
  });
  assert.equal(reset.status, "error");
  assert.match(reset.parts[0].text, /reset ignores the other fields/);

  const empty = await catalog.execute({
    name: "ui_notify_settings",
    arguments: { action: "set" },
    deadlineMs: 5000,
  });
  assert.equal(empty.status, "error");
  assert.match(empty.parts[0].text, /needs at least one of/);

  assert.equal(calls.find((call) => call.notifySettings), undefined, "报错了就不该已经改过偏好");
});

test("ui_notify_settings refuses an unknown tone before it reaches the page", async () => {
  const { api, ui, calls } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read" });
  const bad = await catalog.execute({
    name: "ui_notify_settings",
    arguments: { tone: "ding" },
    deadlineMs: 5000,
  });
  assert.equal(bad.status, "error");
  assert.equal(bad.reason, "ARGUMENTS_INVALID");
  // execute 在 run 之前就拒了：坏音色不能已经到过页面。
  assert.equal(calls.find((call) => call.notifySettings), undefined, "a rejected tone must not reach the page");
});

test("ui_notify_settings says the page has no preferences instead of a TypeError", async () => {
  const { api, ui } = fakeHost();
  // 真正模拟「宿主没有这条接缝」：key 不存在才会走到 typeof 守卫，
  // 而不是一条只会返回 null 的函数（后者连守卫被删掉都测不出）。
  delete ui.notifySettings;
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({ name: "ui_notify_settings", arguments: {}, deadlineMs: 5000 });
  assert.equal(result.status, "error");
  assert.match(result.parts[0].text, /this page has no notification settings to read/);
  assert.doesNotMatch(result.parts[0].text, /is not a function/);
});

test("ui_preview is a read: looking changes nothing", async () => {
  const { api, ui, calls } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read" });
  // Opening a lightbox is the one way a model can *show* something without
  // touching it: the read policy keeps it, unlike ui_attach.
  assert.ok(catalog.names.includes("ui_preview"));

  const result = await catalog.execute({
    name: "ui_preview",
    arguments: { attachment_id: 7 },
    deadlineMs: 5000,
  });
  assert.deepEqual(calls.find((call) => call.preview), { preview: 7 });
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /opened file-7\.txt in the preview/);
});

test("ui_preview says it failed when the page refuses", async () => {
  const { api } = fakeHost();
  const ui = {
    preview: async () => {
      throw new Error("that attachment is not in the conversation that is open");
    },
  };
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "ui_preview",
    arguments: { attachment_id: 3 },
    deadlineMs: 5000,
  });
  // 失败必须如实回到模型手上：报成「已打开」会让人去找一个根本不存在的视图。
  assert.equal(result.status, "error");
  assert.match(result.parts[0].text, /not in the conversation/);
});

test("ui_attach stays out of the read policy — staging a file is an act", () => {
  const { api, ui } = fakeHost();
  // The whole point of a separate name: `--agent-policy read` promises the page
  // is read-only, and widening `ui_draft` with an attachment argument would have
  // broken that promise without changing a single declaration count.
  assert.ok(!createCatalog({ api, ui, policy: "read" }).names.includes("ui_attach"));
  assert.ok(createCatalog({ api, ui, policy: "act" }).names.includes("ui_attach"));
});

test("ui_draft says whether it wrote or appended", async () => {
  const { api, ui } = fakeHost();
  const appended = createCatalog({ api, ui: { ...ui, draft: () => "appended" }, policy: "read" });
  const fresh = createCatalog({ api, ui, policy: "read" });
  const wrote = await appended.execute({ name: "ui_draft", arguments: { text: "hi" }, deadlineMs: 5000 });
  const made = await fresh.execute({ name: "ui_draft", arguments: { text: "hi" }, deadlineMs: 5000 });
  assert.equal(wrote.status, "ok");
  assert.match(wrote.parts[0].text, /appended/);
  assert.equal(made.status, "ok");
  assert.match(made.parts[0].text, /draft written/);
});

test("ui_draft defaults to append and only replaces when asked", async () => {
  const seen = [];
  const { api, ui } = fakeHost();
  const catalog = createCatalog({
    api,
    ui: {
      ...ui,
      draft: (_text, mode) => {
        seen.push(mode);
        return "appended";
      },
    },
    policy: "read",
  });
  await catalog.execute({ name: "ui_draft", arguments: { text: "hi" }, deadlineMs: 5000 });
  // Omitting the argument must never clobber what the person typed.
  assert.deepEqual(seen, ["append"]);
  await catalog.execute({
    name: "ui_draft",
    arguments: { text: "hi", mode: "replace" },
    deadlineMs: 5000,
  });
  assert.deepEqual(seen, ["append", "replace"]);
});

test("ui_draft reports a replacement as a replacement", async () => {
  const { api, ui } = fakeHost();
  const catalog = createCatalog({
    api,
    ui: { ...ui, draft: (_text, mode) => (mode === "replace" ? "replaced" : "appended") },
    policy: "read",
  });
  const result = await catalog.execute({
    name: "ui_draft",
    arguments: { text: "short", mode: "replace" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /replaced/);
  assert.doesNotMatch(result.parts[0].text, /appended/);
});

test("ui_draft refuses a mode it does not define", async () => {
  const { api, ui } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "ui_draft",
    arguments: { text: "hi", mode: "overwrite" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "error");
});

test("ui_attach passes the id through and reports that nothing was sent", async () => {
  const { api, ui, calls } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "act" });
  const result = await catalog.execute({ name: "ui_attach", arguments: { attachment_id: 7 }, deadlineMs: 5000 });
  assert.equal(result.status, "ok");
  assert.deepEqual(calls.filter((call) => call.attach !== undefined), [{ attach: 7 }]);
  assert.match(result.parts[0].text, /still has to send it/);
});

test("ui_attach refuses a non-positive id before it touches the page", async () => {
  const { api, ui, calls } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "act" });
  const result = await catalog.execute({ name: "ui_attach", arguments: { attachment_id: 0 }, deadlineMs: 5000 });
  assert.equal(result.status, "error");
  assert.equal(calls.filter((call) => call.attach !== undefined).length, 0);
});

test("unknown function, missing arguments, and bad arguments are three different answers", async () => {
  const { api, ui } = fakeHost();
  const catalog = createCatalog({ api, ui });

  assert.equal((await catalog.execute({ name: "nope", arguments: {} })).reason, "FUNCTION_UNKNOWN");
  assert.equal(
    (await catalog.execute({ name: "ui_theme", arguments: undefined })).reason,
    "ARGUMENTS_UNPARSABLE",
  );
  const invalid = await catalog.execute({ name: "ui_theme", arguments: { theme: "blue" } });
  assert.equal(invalid.status, "error");
  assert.equal(invalid.reason, "ARGUMENTS_INVALID");
  assert.match(invalid.parts[0].text, /theme/);
});

test("validation covers what the schemas actually use", () => {
  const schema = {
    type: "object",
    required: ["a"],
    properties: {
      a: { type: "string", enum: ["x", "y"], maxLength: 3 },
      b: { type: "integer", minimum: 1, maximum: 5 },
    },
  };
  assert.deepEqual(validateArguments(schema, { a: "x", b: 3 }), []);
  assert.equal(validateArguments(schema, {}).length, 1);
  assert.equal(validateArguments(schema, { a: "z" }).length, 1);
  assert.equal(validateArguments(schema, { a: "x", b: 9 }).length, 1);
  assert.equal(validateArguments(schema, { a: "x", b: 1.5 }).length, 1);
});

test("a successful call returns parts, an elapsed time, and the real effect", async () => {
  const { api, ui, calls } = fakeHost();
  const catalog = createCatalog({ api, ui });
  const result = await catalog.execute({ name: "ui_theme", arguments: { theme: "dark" }, deadlineMs: 5000 });
  assert.equal(result.status, "ok");
  assert.equal(result.parts[0].text, "theme=dark");
  assert.ok(calls.some((call) => call.setTheme === "dark"));
  assert.ok(Number.isInteger(result.elapsedMs));
});

test("a destructive call does nothing unless a human approves", async () => {
  // Refused: the answer must be `rejected`, and no DELETE may reach the API.
  {
    const { api, ui, calls } = fakeHost({ approve: false, api: async () => ({ session: { title: "t" } }) });
    const catalog = createCatalog({ api, ui, policy: "all" });
    const result = await catalog.execute({ name: "panel_delete_session", arguments: { id: "s_1" }, deadlineMs: 120000 });
    assert.equal(result.status, "rejected");
    assert.equal(result.reason, "denied");
    assert.ok(!calls.some((call) => call.init && call.init.method === "DELETE"));
  }
  // Approved: the dialog was shown, and then the delete happened exactly once.
  {
    const { api, ui, calls } = fakeHost({ approve: true, api: async (path, init) => (init && init.method === "DELETE" ? null : { session: { title: "t" } }) });
    const catalog = createCatalog({ api, ui, policy: "all" });
    const result = await catalog.execute({ name: "panel_delete_session", arguments: { id: "s_1" }, deadlineMs: 120000 });
    assert.equal(result.status, "ok");
    assert.ok(calls.some((call) => typeof call.confirm === "string"));
    assert.equal(calls.filter((call) => call.init && call.init.method === "DELETE").length, 1);
  }
});

test("a big result is cut, and says that it was cut", async () => {
  // Enough real messages to exceed the cap on their own. A long *title* would be
  // trimmed by the formatter and would prove nothing about the result budget.
  const messages = Array.from({ length: 40 }, (_, index) => ({
    id: index + 1,
    role: index % 2 ? "agent" : "user",
    text: "y".repeat(300),
    attachments: [],
  }));
  const { api, ui } = fakeHost({ api: async () => ({ session: { id: "s_1", title: "t", messages } }) });
  const catalog = createCatalog({ api, ui });
  const result = await catalog.execute({ name: "panel_get_session", arguments: { id: "s_1", limit: 60 } });
  assert.equal(result.status, "ok");
  const text = result.parts[0].text;
  assert.ok(text.length <= 4100, `expected a capped result, got ${text.length}`);
  assert.match(text, /not shown/);
});

test("a failing API call is an error the model can act on, not a crash", async () => {
  const { api, ui } = fakeHost({ api: async () => { throw new Error("boom"); } });
  const catalog = createCatalog({ api, ui });
  const result = await catalog.execute({ name: "panel_overview", arguments: {} });
  assert.equal(result.status, "error");
  assert.equal(result.parts[0].text, "boom");
});

test("panel_db_schema asks for the map, and scopes it to one table when asked", async () => {
  const { api, ui, calls } = fakeHost({ api: async () => ({ text: "agents (1 rows): id*" }) });
  const catalog = createCatalog({ api, ui });

  await catalog.execute({ name: "panel_db_schema", arguments: {}, deadlineMs: 5000 });
  await catalog.execute({ name: "panel_db_schema", arguments: { table: "tasks" }, deadlineMs: 5000 });

  assert.equal(calls[0].path, "/api/panel/db/schema");
  // A table name reaches the server verbatim, so it has to be encoded: the
  // schema allows any string up to 60 characters, not a known-safe alphabet.
  assert.equal(calls[1].path, "/api/panel/db/schema?table=tasks");

  // "tasks" survives encodeURIComponent unchanged, so asserting on it proves
  // nothing. This one would break out of the query string without the call.
  await catalog.execute({ name: "panel_db_schema", arguments: { table: "a b&c=d?" }, deadlineMs: 5000 });
  assert.equal(calls[2].path, "/api/panel/db/schema?table=a%20b%26c%3Dd%3F");
});

test("panel_db_query POSTs the statement and keeps the server's text intact", async () => {
  const { api, ui, calls } = fakeHost({
    api: async () => ({ text: "sql ok  2 rows  3ms\nstate  n\ncompleted  2", ok: true }),
  });
  const catalog = createCatalog({ api, ui });

  const result = await catalog.execute({
    name: "panel_db_query",
    arguments: { sql: "SELECT state, count(*) n FROM tasks GROUP BY 1" },
    deadlineMs: 5000,
  });

  assert.equal(calls[0].path, "/api/panel/db/query");
  assert.equal(calls[0].init.method, "POST");
  // No limit supplied -> no limit sent. The server owns the default (100); a
  // literal here as well would be a second source of truth that drifts silently.
  assert.deepEqual(calls[0].init.body, { sql: "SELECT state, count(*) n FROM tasks GROUP BY 1" });
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /^sql ok/);

  await catalog.execute({
    name: "panel_db_query",
    arguments: { sql: "SELECT 1", limit: 5 },
    deadlineMs: 5000,
  });
  assert.deepEqual(calls[1].init.body, { sql: "SELECT 1", limit: 5 });
});

test("an empty table name is refused instead of meaning 'every table'", async () => {
  // `""` is falsy, so without minLength it reached the body as "no table given" and
  // the caller got a bigger answer than it asked for — and no way to tell.
  const { api, ui } = fakeHost();
  const catalog = createCatalog({ api, ui });
  const result = await catalog.execute({
    name: "panel_db_schema",
    arguments: { table: "" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "error");
  assert.equal(result.reason, "ARGUMENTS_INVALID");
});

test("a schema that could not be produced fails, like a bad statement does", async () => {
  // The server reports `no such table: task` with ok:false. Surfacing it as a
  // success would let the model read a non-answer as a map.
  const { api, ui } = fakeHost({
    api: async () => ({ text: "no such table: task; did you mean tasks?", ok: false }),
  });
  const catalog = createCatalog({ api, ui });
  const result = await catalog.execute({
    name: "panel_db_schema",
    arguments: { table: "task" },
    deadlineMs: 5000,
  });
  // ARGUMENTS_INVALID is impossible here (the name is a legal string), so what
  // matters is that it is not reported as ok.
  assert.equal(result.status, "error");
  assert.equal(result.reason, "SCHEMA_FAILED");
  assert.match(result.parts[0].text, /did you mean tasks/);
});

test("a timeout is a timeout, not a syntax mistake", async () => {
  // Telling the model "SQL_FAILED" for a statement that only ran too long sends it
  // off rewriting correct SQL; the reason has to say which it was.
  const { api, ui } = fakeHost({
    api: async () => ({ text: "SQL_TIMEOUT: over 3000ms — narrow the window with WHERE", ok: false }),
  });
  const catalog = createCatalog({ api, ui });
  const result = await catalog.execute({
    name: "panel_db_query",
    arguments: { sql: "SELECT * FROM tasks" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "error");
  assert.equal(result.reason, "SQL_TIMEOUT");
});

test("a wrong statement fails, and its hint survives the error path", async () => {
  // The server answers 200 with ok:false so the hint is not mangled on the way
  // out; the catalog then re-raises it. Two things have to hold at once: the model
  // sees a failure (not a result it might report as an answer), and it still gets
  // the "did you mean" that lets it recover in the same turn.
  const { api, ui } = fakeHost({
    api: async () => ({
      text: "SQL_ERROR: no such column: agentname\nhint: did you mean agent_name (tasks)?",
      ok: false,
    }),
  });
  const catalog = createCatalog({ api, ui });

  const result = await catalog.execute({
    name: "panel_db_query",
    arguments: { sql: "SELECT agentname FROM tasks" },
    deadlineMs: 5000,
  });

  // A statement that failed is a failure: a flat `ok` would leave the operator
  // reading `· ok` in the log for a query that never ran, and the model without a
  // reason to retry.
  assert.equal(result.status, "error");
  assert.equal(result.reason, "SQL_FAILED");
  // The hint survives, because it is the whole point of the round trip.
  assert.match(result.parts[0].text, /no such column/);
  assert.match(result.parts[0].text, /did you mean agent_name/);
});

test("an unknown argument is refused instead of being silently ignored", async () => {
  // The schema says additionalProperties: false. Without enforcement a typo in an
  // optional argument ("colour" for "theme") would run the capability with its
  // default behaviour and report success the model never asked for.
  const { api, ui } = fakeHost({});
  const catalog = createCatalog({ api, ui });

  const result = await catalog.execute({
    name: "ui_theme",
    arguments: { theme: "dark", colour: "red" },
  });

  assert.equal(result.status, "error");
  assert.equal(result.reason, "ARGUMENTS_INVALID");
  assert.match(result.parts[0].text, /unexpected/);
});

test("a call that overruns its deadline is reported as rejected, not late ok", { timeout: 5000 }, async (t) => {
  // A body that ignores the signal must not keep the invoke pending: the server
  // stopped waiting, and a later "ok" would be a success nobody asked for.
  //
  // The deadline is driven by a mocked timer. A wall-clock bound (elapsed < 1500)
  // measured the machine: it passed at 185 ms when this file ran alone and failed
  // at 2436 ms under the full `node --test` run. Ticking the mock to the budget is
  // the deterministic version — a body that sat on the 15 s default would not
  // settle at all, so the rejection still proves the 200 ms deadline was honoured.
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { ui } = fakeHost({});
  let land;
  const api = () => new Promise((resolve) => {
    land = resolve;
  });
  const catalog = createCatalog({ api, ui });

  // Tick to the declared deadline, not to the internal budget (floor(200 * 0.9)
  // = 180): the test should keep passing when that factor is tweaked.
  const pending = catalog.execute({ name: "panel_list_agents", arguments: {}, deadlineMs: 200 });
  t.mock.timers.tick(200);
  const result = await pending;

  assert.equal(result.status, "rejected");
  assert.equal(result.reason, "busy");

  land({ items: [] }); // the flight lands after we stopped caring
});

test("a delete that overruns its deadline reports an unknown outcome, not 'did not run'", async () => {
  // The DELETE may already have reached the server. Answering `rejected` ("did not
  // run") hands the model a sentence it will repeat to the person: "nothing was
  // deleted" — while something was.
  let land;
  const api = async (path, init) => {
    if (init && init.method === "DELETE") {
      return new Promise((resolve) => {
        land = resolve;
      });
    }
    return { agent: { name: "Geo Agent" } };
  };
  // `approve: true` matters: without it the gate refuses and the call is
  // `rejected/denied`, which would test the wrong path entirely.
  const { ui } = fakeHost({ api, approve: true });
  const catalog = createCatalog({ api, ui, policy: "all" });

  const result = await catalog.execute({
    name: "panel_delete_agent",
    arguments: { id: "a_1" },
    deadlineMs: 300,
  });

  assert.equal(result.status, "error");
  assert.equal(result.reason, "OUTCOME_UNKNOWN");
  assert.match(result.parts[0].text, /可能已经生效/);

  land({}); // it lands after we stopped waiting
});

test("a delete whose confirmation was never answered is 'busy', not 'unknown'", async () => {
  // The mirror of the test above. Nothing was dispatched — the human never
  // answered the gate — so saying the delete "may already have taken effect"
  // would be as false as saying it ran, and would send the model off to verify
  // something that never happened.
  const api = async () => ({ agent: { name: "Geo Agent" } });
  const { ui } = fakeHost({ api, approve: true });
  ui.confirm = () => new Promise(() => {}); // never answered
  const catalog = createCatalog({ api, ui, policy: "all" });

  const result = await catalog.execute({
    name: "panel_delete_agent",
    arguments: { id: "a_1" },
    deadlineMs: 200,
  });

  assert.equal(result.status, "rejected");
  assert.equal(result.reason, "busy");
  assert.equal(result.parts, undefined, "a refusal carries no reassuring text");
});

/* ---------------------------------------------------------------- 社区 */

test("community reads are read-tier: they are declared even under --agent-policy read", () => {
  const { api, ui } = fakeHost();
  const read = createCatalog({ api, ui, policy: "read" });
  for (const name of ["community_policy", "community_posts", "community_post"]) {
    assert.ok(read.names.includes(name), `${name} 只读，read 档必须声明`);
  }
  // 发帖是 act：`--agent-policy read` 下连 schema 都不下发 —— 模型看不见的能力
  // 不会被幻觉调用。
  assert.ok(!read.names.includes("community_publish"));
  assert.ok(createCatalog({ api, ui, policy: "act" }).names.includes("community_publish"));
});

test("community_policy reports the deployment's declaration, not a guess", async () => {
  const { api, ui } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({ name: "community_policy", arguments: {}, deadlineMs: 5000 });
  assert.equal(result.status, "ok");
  const text = result.parts[0].text;
  assert.match(text, /maxBodyBytes=16384/);
  assert.match(text, /maxPageSize=50/);
  assert.match(text, /maxReplyDepth=8/);
  assert.match(text, /10\/hour per key/);
  assert.match(text, /contact=ops@example\.com/);
});

test("community_posts says there is a next page instead of letting one page look like all", async () => {
  const { api, ui } = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items: [samplePost()], nextCursor: "cur_2" }),
      post: async (id) => samplePost({ id }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "community_posts",
    arguments: { order: "desc" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  const text = result.parts[0].text;
  assert.match(text, /p_1/);
  assert.match(text, /human "Alice"/);
  assert.match(text, /attested=yes/);
  assert.match(text, /hello \*\*world\*\*/);
  assert.match(text, /nextCursor=cur_2/);
});

test("an author without a kid is named by the key thumbprint, not by silence", async () => {
  // 两个都没 kid 的 agent 帖，以前在输出里除了正文逐字节相同 —— 模型分不出谁是谁。
  const key = {
    kty: "EC",
    crv: "P-256",
    x: "f83OJ3D2xF1Bg8vub9tLe1gHMzV76e8Tus9uPHvRVEU",
    y: "x_FEzRu9m36HLN_tue659LNpXW6pCyStikYjKIWI5a0",
  };
  const post = () => samplePost({ authorType: "agent", authorKey: key });
  const { api, ui } = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items: [post()], nextCursor: null }),
      post: async (id) => ({ ...post(), id }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const listed = await catalog.execute({ name: "community_posts", arguments: {}, deadlineMs: 5000 });
  assert.match(listed.parts[0].text, /agent key:oKIywvGU/);
  const single = await catalog.execute({
    name: "community_post",
    arguments: { id: "p_1" },
    deadlineMs: 5000,
  });
  assert.match(single.parts[0].text, /agent key:oKIywvGU/);
});

test("community_post reads the author name off an attested card", async () => {
  const { api, ui } = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items: [], nextCursor: null }),
      post: async (id) =>
        samplePost({
          id,
          authorType: "agent",
          authorKey: { kty: "EC", crv: "P-256", x: "x", y: "y", kid: "geo" },
          card: { name: "Reviewer" },
          authorKeyAttested: true,
        }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "community_post",
    arguments: { id: "p_9" },
    deadlineMs: 5000,
  });
  assert.match(result.parts[0].text, /agent "Reviewer"/);
  assert.match(result.parts[0].text, /card: name=Reviewer/);

  // 签名与卡对不上：卡上的名字不能拿来署这位作者，退回 kid。
  const unattested = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items: [], nextCursor: null }),
      post: async (id) =>
        samplePost({
          id,
          authorType: "agent",
          authorKey: { kty: "EC", crv: "P-256", x: "x", y: "y", kid: "geo" },
          card: { name: "Reviewer" },
          authorKeyAttested: false,
        }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const other = createCatalog({ api: unattested.api, ui: unattested.ui, policy: "read" });
  const second = await other.execute({
    name: "community_post",
    arguments: { id: "p_9" },
    deadlineMs: 5000,
  });
  assert.match(second.parts[0].text, /agent "geo"/);
});

test("community_posts defaults to newest-first and passes the filter through", async () => {
  const { api, ui, calls } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read" });
  await catalog.execute({ name: "community_posts", arguments: {}, deadlineMs: 5000 });
  const query = calls.find((call) => call.community === "posts").query;
  assert.equal(query.order, "desc");
  assert.equal(query.inReplyTo, undefined);

  await catalog.execute({
    name: "community_posts",
    arguments: { in_reply_to: "p_1", order: "asc" },
    deadlineMs: 5000,
  });
  const second = calls.filter((call) => call.community === "posts")[1].query;
  assert.equal(second.inReplyTo, "p_1");
  assert.equal(second.order, "asc");
});

test("an empty feed says so, rather than returning an empty string", async () => {
  const { api, ui } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({ name: "community_posts", arguments: {}, deadlineMs: 5000 });
  assert.equal(result.parts[0].text, "no posts");
});

test("community_post shows the card it carried, and nothing when it carried none", async () => {
  const { api, ui } = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items: [], nextCursor: null }),
      post: async (id) =>
        samplePost({
          id,
          authorType: "agent",
          card: { name: "Reviewer", description: "reads diffs" },
        }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({ name: "community_post", arguments: { id: "p_9" }, deadlineMs: 5000 });
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /p_9/);
  assert.match(result.parts[0].text, /card: name=Reviewer/);
  assert.match(result.parts[0].text, /reads diffs/);

  // 没有卡的那一支：人类帖的 card 是 null，不该冒出一行空的 `card:`。
  const bare = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items: [], nextCursor: null }),
      post: async (id) => samplePost({ id, card: null }),
      identity: async () => ({ kid: "Alice" }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const other = createCatalog({ api: bare.api, ui: bare.ui, policy: "read" });
  const without = await other.execute({
    name: "community_post",
    arguments: { id: "p_9" },
    deadlineMs: 5000,
  });
  assert.doesNotMatch(without.parts[0].text, /card:/, "没有卡就不该冒出一行空 card");
});

test("community_publish does nothing unless a human approves the exact body", async () => {
  const { api, ui, calls } = fakeHost({ approve: false });
  const catalog = createCatalog({ api, ui, policy: "act" });
  const result = await catalog.execute({
    name: "community_publish",
    arguments: { body: "hello" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "rejected");
  assert.equal(result.reason, "denied");
  assert.ok(!calls.some((call) => call.community === "publish"), "denied 之后绝不许发出去");
  // 确认门里必须是**要发出去的那段字节**，不是摘要。
  const gate = calls.find((call) => call.confirm);
  assert.match(gate.sub, /hello/);
});

test("community_publish signs and reports the id it got back", async () => {
  const { api, ui, calls } = fakeHost({ approve: true });
  const catalog = createCatalog({ api, ui, policy: "act" });
  const result = await catalog.execute({
    name: "community_publish",
    arguments: { body: "a reply", in_reply_to: "p_1" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /published p_new as a reply to p_1/);
  const sent = calls.find((call) => call.community === "publish").request;
  assert.equal(sent.body, "a reply");
  assert.equal(sent.inReplyTo, "p_1");
});

test("community_publish refuses an over-long body before the gate, and says the limit", async () => {
  const { api, ui, calls } = fakeHost({ approve: true });
  const catalog = createCatalog({ api, ui, policy: "act" });
  const result = await catalog.execute({
    name: "community_publish",
    arguments: { body: "x".repeat(20000) },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "error");
  assert.match(result.parts[0].text, /20000 bytes/);
  assert.match(result.parts[0].text, /16384/);
  assert.ok(!calls.some((call) => call.confirm), "超长正文不该先弹一个注定失败的确认框");
});

test("a page with no community seam does not declare the four tools at all", async () => {
  // 关掉社区的部署里，模型不该拿到一组只会回「这一页没有社区」的能力 ——
  // 声明期就减面，与 `--agent-policy` 减面是同一条规矩。
  const { api, ui } = fakeHost({ community: null });
  for (const policy of ["read", "act", "all", "delegate"]) {
    const names = createCatalog({ api, ui, policy }).names;
    for (const name of ["community_policy", "community_posts", "community_post", "community_publish"]) {
      assert.ok(!names.includes(name), `${policy} 档下 ${name} 不该被声明`);
    }
  }
  // 而且它确实不在目录里：调用得到 FUNCTION_UNKNOWN，不是一句「没有社区」。
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({ name: "community_policy", arguments: {}, deadlineMs: 5000 });
  assert.equal(result.status, "error");
  assert.equal(result.reason, "FUNCTION_UNKNOWN");
});

test("community_posts keeps the cursor even when the page is clipped", async () => {
  // `clip()` 从尾部切，而一页 20 条约 6.6k 字符：游标放在末尾时，偏偏在真正
  // 需要翻页的时候被裁掉 —— 模型于是把一页当成全部。
  const items = Array.from({ length: 20 }, (_, index) =>
    samplePost({ id: `p_${index}`, body: "x".repeat(300) }),
  );
  const { api, ui } = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items, nextCursor: "cur_next" }),
      post: async (id) => samplePost({ id }),
      identity: async () => ({ kid: "Alice" }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({ name: "community_posts", arguments: {}, deadlineMs: 5000 });
  const text = result.parts[0].text;
  assert.match(text, /chars not shown$/, "大页仍然被裁，并且说出来");
  assert.match(text, /^nextCursor=cur_next\n/, "游标必须在裁剪下存活，而且排在最前");
});

test("community_post gives the whole body, newlines included", async () => {
  // 声明里写的是「全文」：240 字符的片段被当成全文转述给用户，是这条工具最坏的
  // 失效方式。单帖视图放宽预算，并且不把换行压成空格。
  const body = `first line\n${"y".repeat(600)}\nlast line`;
  const { api, ui } = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items: [], nextCursor: null }),
      post: async (id) => samplePost({ id, body }),
      identity: async () => ({ kid: "Alice" }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({ name: "community_post", arguments: { id: "p_1" }, deadlineMs: 5000 });
  const text = result.parts[0].text;
  assert.match(text, /last line/, "第 240 个字符之后的内容必须还在");
  assert.match(text, /first line\n/, "换行是内容的一部分，不许压成空格");
});

test("community_publish refuses a whitespace-only body before the gate", async () => {
  // 社区页的 composer 就是 trim 后拒绝空正文：不 trim 的话一段纯空白能一路签
  // 到发出去，而确认门里看着是空的 —— 人在这一页做不到的事，模型也不该做到。
  const { api, ui, calls } = fakeHost({ approve: true });
  const catalog = createCatalog({ api, ui, policy: "act" });
  const result = await catalog.execute({
    name: "community_publish",
    arguments: { body: "   \n\t " },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "error");
  assert.match(result.parts[0].text, /empty/);
  assert.ok(!calls.some((call) => call.confirm), "空正文不该先弹一个注定失败的确认框");
  assert.ok(!calls.some((call) => call.community === "publish"));
});

test("community_publish says there is no identity before the gate, not after", async () => {
  // 没有身份是最可能出现的硬失败：等人读完正文、点了确认才说「先去社区页创建
  // 身份」，那一次确认就白点了。
  const { api, ui, calls } = fakeHost({
    approve: true,
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items: [], nextCursor: null }),
      post: async (id) => samplePost({ id }),
      identity: async () => null,
      publish: async () => ({ id: "p_new" }),
    },
  });
  const catalog = createCatalog({ api, ui, policy: "act" });
  const result = await catalog.execute({
    name: "community_publish",
    arguments: { body: "hello" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "error");
  // 同一个原因只有一个码：`signHumanPost` 报 NO_COMMUNITY_IDENTITY，这道前置检查
  // 也必须报它 —— 否则模型按 reason 分支时会以为「工具坏了」。
  assert.equal(result.reason, "NO_COMMUNITY_IDENTITY");
  assert.match(result.parts[0].text, /no community identity/);
  assert.ok(!calls.some((call) => call.confirm), "没有身份时不该弹确认门");
  assert.ok(!calls.some((call) => call.community === "publish"));
});

test("a seam that answers null reads as an empty feed, not as a broken tool", async () => {
  // 别的主机的空 200 会变成 `null`：`page.items` 的 TypeError 到模型那里是
  // EXECUTION_FAILED（「工具坏了」），而「这里没有帖」是一句话。
  const { api, ui } = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => null,
      post: async (id) => samplePost({ id }),
      identity: async () => ({ kid: "Alice" }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "community_posts",
    arguments: {},
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.equal(result.parts[0].text, "no posts");
});

test("an empty page still carries its cursor, so later pages stay reachable", async () => {
  // 一页 null 不代表后面没有帖：丢掉游标就把后面的页变成了不可达，而模型会
  // 把「这一页是空的」当成「社区是空的」。
  const { api, ui } = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items: [], nextCursor: "cur_2" }),
      post: async (id) => samplePost({ id }),
      identity: async () => ({ kid: "Alice" }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "community_posts",
    arguments: {},
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /^nextCursor=cur_2\n/);
});

test("community_posts drops a null item instead of rendering it as a post", async () => {
  // 接缝回 null（别的主机的空 200）时，`formatPost` 读 `post.id` 曾是 TypeError →
  // EXECUTION_FAILED（「工具坏了」）。一页里混进 null 也不该变成一行「undefined」。
  const { api, ui } = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items: [null, samplePost({ id: "p_2" })], nextCursor: null }),
      post: async (id) => samplePost({ id }),
      identity: async () => ({ kid: "Alice" }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "community_posts",
    arguments: {},
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /p_2/);
  assert.doesNotMatch(result.parts[0].text, /undefined/);
  // 丢掉的条目要**说出来**：静默回一句「no posts」就是在说这里什么都没有。
  assert.match(result.parts[0].text, /\(1 unreadable entry skipped\)/);
});

test("community_post says (no id) when the seam answers an object without an id", async () => {
  // 单帖路径只挡了 `!post`：接缝回 `{}` 时 `item.id` 曾是 `undefined`，而
  // `undefined` 会被模型当成一个真值转述。
  const { api, ui } = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items: [], nextCursor: null }),
      post: async () => ({}),
      identity: async () => ({ kid: "Alice" }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "community_post",
    arguments: { id: "p_1" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /\(no id\)/);
  assert.doesNotMatch(result.parts[0].text, /undefined/);
});

test("a half record reads as unknown/unstated, never as undefined", async () => {
  // 只有 id 的条目是这次归一化要防的那种「半条记录」：缺席的字段必须读成
  // `unknown` / `unstated`，而不是一个会被模型当成真值转述的 `undefined`。
  const { api, ui } = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items: [{ id: "p_9" }], nextCursor: null }),
      post: async (id) => samplePost({ id }),
      identity: async () => ({ kid: "Alice" }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "community_posts",
    arguments: {},
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /p_9  unknown/);
  assert.match(result.parts[0].text, /attested=unstated depth=unstated/);
  assert.doesNotMatch(result.parts[0].text, /undefined/);
});

test("an explicit false attestation still reads as no, not unstated", async () => {
  const { api, ui } = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items: [samplePost({ authorKeyAttested: false })], nextCursor: null }),
      post: async (id) => samplePost({ id }),
      identity: async () => ({ kid: "Alice" }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "community_posts",
    arguments: {},
    deadlineMs: 5000,
  });
  assert.match(result.parts[0].text, /attested=no depth=0/);
  assert.doesNotMatch(result.parts[0].text, /attested=unstated/);
});

test("a page whose items is not a list says so, and keeps its cursor", async () => {
  // `items` 在但不是数组（别的主机的怪形状）：静默当成 0 条就是「这里什么都没有」。
  const { api, ui } = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items: "oops", nextCursor: "cur_1" }),
      post: async (id) => samplePost({ id }),
      identity: async () => ({ kid: "Alice" }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "community_posts",
    arguments: {},
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /^nextCursor=cur_1\n/);
  assert.match(result.parts[0].text, /\(items was not a list\)/);
});

test("a page of unreadable entries says so, and keeps its cursor", async () => {
  // 一页全是坏条目时，既不能说「这里什么都没有」，也不能把游标丢掉 ——
  // 那会把后面的页变成不可达。
  const { api, ui } = fakeHost({
    community: {
      policy: async () => ({ maxBodyBytes: 16384 }),
      posts: async () => ({ items: [null, {}], nextCursor: "cur_9" }),
      post: async (id) => samplePost({ id }),
      identity: async () => ({ kid: "Alice" }),
      publish: async () => ({ id: "p_new" }),
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "community_posts",
    arguments: {},
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /^nextCursor=cur_9\n/);
  assert.match(result.parts[0].text, /no posts on this page/);
  assert.match(result.parts[0].text, /\(2 unreadable entries skipped\)/);
});

test("panel_get_agent_ontology reads the model and says when there is none", async () => {
  const payload = {
    state: "declared",
    sources: [{ format: "linkml", url: "https://agent.example.com/ontology/schema.yaml", status: "ok", bytes: 120 }],
    model: {
      title: "Person ontology",
      description: "",
      classes: [{ id: "Person", label: "Person", description: "", parents: ["Agent"], slots: ["name"] }],
      slots: [{ id: "name", label: "Name", description: "", range: "string", required: true, multivalued: null }],
      enums: [{ id: "Status", label: "Status", description: "", values: ["active", "retired"] }],
      counts: { classes: 1, slots: 1, enums: 1 },
    },
    warnings: [],
  };
  const { api, ui, calls } = fakeHost({ api: async () => payload });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "panel_get_agent_ontology",
    arguments: { id: "a_1" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.equal(calls[0].path, "/api/panel/agents/a_1/ontology");
  const text = result.parts[0].text;
  assert.match(text, /ontology: declared/);
  assert.match(text, /linkml .* ok/);
  assert.match(text, /counts: classes=1 slots=1 enums=1/);
  assert.match(text, /Person "Person" parents=Agent slots=name/);
  assert.match(text, /name range=string required/);
  assert.match(text, /Status: active, retired/);
});

test("panel_get_agent_ontology matches a class by its own slots, like the viewer does", async () => {
  const payload = {
    state: "declared",
    sources: [{ format: "linkml", url: "https://agent.example.com/schema.yaml", status: "ok", bytes: 10 }],
    model: {
      title: "T",
      classes: [
        { id: "Person", label: "Person", description: "", parents: [], slots: ["birthDate"] },
        { id: "Status", label: "Status", description: "", parents: [], slots: [] },
      ],
      slots: [{ id: "birthDate", label: "Birth date", description: "", range: "date" }],
      enums: [],
      counts: { classes: 2, slots: 1, enums: 0 },
    },
    warnings: [],
  };
  const { api, ui } = fakeHost({ api: async () => payload });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const found = await catalog.execute({
    name: "panel_get_agent_ontology",
    arguments: { id: "a_1", q: "birthdate" },
    deadlineMs: 5000,
  });
  assert.match(found.parts[0].text, /Person/);
  assert.doesNotMatch(found.parts[0].text, /"Status"/);
  const missing = await catalog.execute({
    name: "panel_get_agent_ontology",
    arguments: { id: "a_1", q: "zzz" },
    deadlineMs: 5000,
  });
  assert.match(missing.parts[0].text, /no entry matches q=zzz/);
});

test("panel_get_agent_ontology lists individuals and their fields, through the same q", async () => {
  const payload = {
    state: "declared",
    sources: [
      { format: "instances", url: "https://agent.example.com/ontology/instances.jsonld", status: "ok", bytes: 200 },
    ],
    model: {
      title: "Person ontology",
      classes: [{ id: "Person", label: "Person", description: "", parents: [], slots: ["name"] }],
      slots: [{ id: "name", label: "Name", description: "", range: "string" }],
      enums: [],
      individuals: [
        { id: "ex:alice", label: "", classes: ["Person"], fields: [{ slot: "name", values: ["Alice"] }] },
        // 值里带 "Bob"，id 里没有：q 只能靠字段值匹配到它。
        { id: "ex:p2", label: "", classes: ["Person"], fields: [{ slot: "name", values: ["Bob"] }] },
        // 空值写 —，不写 `note=`（那会被读成「值就是空字符串」）。
        { id: "ex:carol", label: "", classes: ["Person"], fields: [{ slot: "note", values: [] }] },
        // 带 label、没有类也没有字段：两条渲染分支都要走一遍。
        { id: "ex:dave", label: "Dave Jones", classes: [], fields: [] },
      ],
      counts: { classes: 1, slots: 1, enums: 0, individuals: 4 },
    },
    warnings: [],
  };
  const { api, ui } = fakeHost({ api: async () => payload });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const all = await catalog.execute({
    name: "panel_get_agent_ontology",
    arguments: { id: "a_1" },
    deadlineMs: 5000,
  });
  assert.equal(all.status, "ok");
  const text = all.parts[0].text;
  assert.match(text, /instances .* ok/);
  assert.match(text, /counts: classes=1 slots=1 enums=0 individuals=4/);
  assert.match(text, /individuals:/);
  assert.match(text, /ex:alice class=Person name="Alice"/);
  assert.match(text, /ex:p2 class=Person name="Bob"/);
  assert.match(text, /ex:carol class=Person note=—/);
  assert.match(text, /ex:dave "Dave Jones"/);
  // The same q finds an individual by a field value — and leaves the others out.
  // `ex:p2`'s id does not contain "bob": only the field value can match it.
  const only = await catalog.execute({
    name: "panel_get_agent_ontology",
    arguments: { id: "a_1", q: "bob" },
    deadlineMs: 5000,
  });
  assert.match(only.parts[0].text, /ex:p2/);
  assert.doesNotMatch(only.parts[0].text, /ex:alice|ex:carol|ex:dave/);
  const none = await catalog.execute({
    name: "panel_get_agent_ontology",
    arguments: { id: "a_1", q: "zzz" },
    deadlineMs: 5000,
  });
  assert.match(none.parts[0].text, /no entry matches q=zzz/);
});

test("panel_get_agent_ontology caps the individual list and says how many are left", async () => {
  const individuals = Array.from({ length: 25 }, (_, index) => ({
    id: `ex:i${index}`,
    label: "",
    classes: ["Person"],
    fields: [{ slot: "name", values: [`person ${index}`] }],
  }));
  const payload = {
    state: "declared",
    sources: [
      { format: "instances", url: "https://agent.example.com/ontology/instances.jsonld", status: "ok", bytes: 10 },
    ],
    model: {
      title: "T",
      classes: [],
      slots: [],
      enums: [],
      individuals,
      counts: { classes: 0, slots: 0, enums: 0, individuals: 25 },
    },
    warnings: [],
  };
  const { api, ui } = fakeHost({ api: async () => payload });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "panel_get_agent_ontology",
    arguments: { id: "a_1" },
    deadlineMs: 5000,
  });
  const text = result.parts[0].text;
  assert.match(text, /ex:i0 class=Person name="person 0"/);
  assert.match(text, /ex:i19 class=Person/);
  assert.doesNotMatch(text, /ex:i20/);
  assert.match(text, /… \+5 more \(narrow with q\)/);
});

test("panel_get_agent_ontology caps one individual's fields and says how many were left out", async () => {
  const fields = Array.from({ length: 10 }, (_, index) => ({
    slot: `f${index}`,
    values: [`v${index}`],
  }));
  const payload = {
    state: "declared",
    sources: [{ format: "instances", url: "https://agent.example.com/i.jsonld", status: "ok", bytes: 10 }],
    model: {
      title: "T",
      classes: [],
      slots: [],
      enums: [],
      individuals: [{ id: "ex:wide", label: "", classes: ["Person"], fields }],
      counts: { classes: 0, slots: 0, enums: 0, individuals: 1 },
    },
    warnings: [],
  };
  const { api, ui } = fakeHost({ api: async () => payload });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "panel_get_agent_ontology",
    arguments: { id: "a_1" },
    deadlineMs: 5000,
  });
  const text = result.parts[0].text;
  assert.match(text, /ex:wide class=Person f0="v0"/);
  assert.match(text, /f7="v7"/);
  assert.doesNotMatch(text, /f8="v8"/);
  assert.match(text, /… \+2 fields/);
});

test("panel_get_agent_ontology caps one field's values and says how many were left out", async () => {
  const values = Array.from({ length: 9 }, (_, index) => `t${index}`);
  const payload = {
    state: "declared",
    sources: [{ format: "instances", url: "https://agent.example.com/i.jsonld", status: "ok", bytes: 10 }],
    model: {
      title: "T",
      classes: [],
      slots: [],
      enums: [],
      individuals: [{ id: "ex:many", label: "", classes: ["Person"], fields: [{ slot: "tags", values }] }],
      counts: { classes: 0, slots: 0, enums: 0, individuals: 1 },
    },
    warnings: [],
  };
  const { api, ui } = fakeHost({ api: async () => payload });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "panel_get_agent_ontology",
    arguments: { id: "a_1" },
    deadlineMs: 5000,
  });
  const text = result.parts[0].text;
  assert.match(text, /tags="t0" "t1" "t2" \+6 values/);
  assert.doesNotMatch(text, /t3/);
});

test("panel_get_agent_ontology stops listing individuals before the budget hides the rest", async () => {
  const long = "x".repeat(60);
  const wide = Array.from({ length: 8 }, (_, index) => ({
    slot: `f${index}`,
    values: Array.from({ length: 5 }, () => long),
  }));
  const individuals = Array.from({ length: 3 }, (_, index) => ({
    id: `ex:i${index}`,
    label: "",
    classes: ["Person"],
    fields: wide,
  }));
  const payload = {
    state: "declared",
    sources: [{ format: "instances", url: "https://agent.example.com/i.jsonld", status: "ok", bytes: 10 }],
    model: {
      title: "T",
      classes: [],
      slots: [],
      enums: [],
      individuals,
      counts: { classes: 0, slots: 0, enums: 0, individuals: individuals.length },
    },
    warnings: ["a warning that must survive the budget"],
  };
  const { api, ui } = fakeHost({ api: async () => payload });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "panel_get_agent_ontology",
    arguments: { id: "a_1" },
    deadlineMs: 5000,
  });
  const text = result.parts[0].text;
  assert.match(text, /ex:i0/);
  assert.doesNotMatch(text, /ex:i1/);
  assert.match(text, /… \+2 more/);
  assert.match(text, /a warning that must survive the budget/);
  assert.ok(text.length <= MAX_RESULT_CHARS);
});

test("panel_get_agent_ontology says plainly when the card declares nothing", async () => {
  const { api, ui } = fakeHost({
    api: async () => ({ state: "absent", sources: [], model: null, warnings: [] }),
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "panel_get_agent_ontology",
    arguments: { id: "a_1" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /declares no ontology data source/);
});

test("panel_get_agent_ontology is read-tier and honours q", async () => {
  const payload = {
    state: "declared",
    sources: [{ format: "owl", url: "https://agent.example.com/ontology.ttl", status: "error", errorCode: "parse_error", errorDetail: "line 12: boom" }],
    model: {
      title: "T",
      classes: [
        { id: "Person", label: "Person", description: "", parents: [], slots: [] },
        { id: "Status", label: "Status", description: "", parents: [], slots: [] },
      ],
      slots: [],
      enums: [],
      counts: { classes: 2, slots: 0, enums: 0 },
    },
    warnings: ["owl: parse_error: line 12: boom"],
  };
  const { api, ui } = fakeHost({ api: async () => payload });
  const read = createCatalog({ api, ui, policy: "read" });
  assert.ok(read.names.includes("panel_get_agent_ontology"));
  const result = await read.execute({
    name: "panel_get_agent_ontology",
    arguments: { id: "a_1", q: "pers" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  const text = result.parts[0].text;
  assert.match(text, /Person/);
  assert.doesNotMatch(text, /"Status"/);
  assert.match(text, /parse_error: line 12: boom/);
});

test("ui_open carries kind=ontology through to the page", async () => {
  const { api, ui, calls } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "ui_open",
    arguments: { kind: "ontology", id: "a_1" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.deepEqual(calls.find((call) => call.open !== undefined), { open: "ontology:a_1" });
});

test("panel_ontology_axioms lists axioms, counts and says what was cut", async () => {
  const payload = {
    kind: "all",
    total: 45,
    counts: { restriction: 30, equivalence: 10, disjoint: 5 },
    truncated: true,
    items: [
      { category: "restriction", onClass: "Person", onProperty: "name", kind: "minCardinality", value: 1, filler: null },
      { category: "disjoint", value: ["Person", "Organization"] },
    ],
  };
  const { api, ui, calls } = fakeHost({
    api: async (path) =>
      path.includes("/ontology/axioms")
        ? payload
        : { state: "declared", sources: [], model: { counts: { classes: 1 } }, warnings: [] },
  });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "panel_ontology_axioms",
    arguments: { id: "a_1", kind: "restriction" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  const axiomsCall = calls.find((call) => /\/ontology\/axioms\?/.test(call.path));
  assert.ok(axiomsCall, "the axioms endpoint was called");
  assert.match(axiomsCall.path, /kind=restriction/);
  const text = result.parts[0].text;
  assert.match(text, /axioms kind=all total=45/);
  assert.match(text, /counts\(all\): disjoint=5 equivalence=10 restriction=30/);
  assert.match(text, /restriction Person\.name minCardinality 1/);
  assert.match(text, /disjoint Person, Organization/);
  assert.match(text, /\+43 more/);
});

test("panel_ontology_reason reports the engine, consistency and the fallback reason", async () => {
  const payload = {
    requested: "auto",
    resolved: "rl",
    engineSource: "fallback",
    fallbackReason: "dl unavailable: no java",
    available: { rl: { ok: true, engine: "owlrl", version: "7.1.4" }, dl: { ok: false, reason: "no java" } },
    default: "rl",
    triples: 120,
    pending: [],
    byEngine: {
      rl: {
        engine: "owlrl",
        engineVersion: "7.1.4",
        consistent: true,
        unsatisfiable: [],
        conflicts: [],
        counts: { inferredTypes: 3, inferredHierarchy: 2, inferredSameAs: null },
        inferred: { types: [["alice", "Agent"]], hierarchy: [["Human", "Agent"]] },
        durationMs: 12,
      },
    },
  };
  const { api, ui, calls } = fakeHost({ api: async () => payload });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "panel_ontology_reason",
    arguments: { id: "a_1", detail: "types" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.match(calls[0].path, /\/api\/panel\/agents\/a_1\/ontology\/reason\?/);
  const text = result.parts[0].text;
  assert.match(text, /resolved=rl source=fallback/);
  assert.match(text, /fallback: dl unavailable: no java/);
  assert.match(text, /\[rl\] engine=owlrl 7\.1\.4 consistent=true/);
  assert.match(text, /inferred types \(by owlrl — not asserted\)/);
  assert.match(text, /alice -> Agent/);
});

test("panel_ontology_reason reads the engine that ran and says when it was skipped", async () => {
  const payload = {
    requested: "auto",
    resolved: "dl",
    engineSource: "fallback",
    available: { rl: { ok: true, engine: "owlrl" }, dl: { ok: true, engine: "hermit" } },
    default: "dl",
    triples: 99999,
    pending: [],
    byEngine: {
      rl: {
        engine: "owlrl",
        skipped: "too_large: 99999 triples > 100000",
        counts: {},
      },
    },
  };
  const { api, ui } = fakeHost({ api: async () => payload });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "panel_ontology_reason",
    arguments: { id: "a_1", detail: "types" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  const text = result.parts[0].text;
  // resolved=dl 但 byEngine 里只有 rl：读真正跑过的那个，并说出它是被跳过的。
  assert.match(text, /inferred types: not computed — rl skipped: too_large/);
  assert.doesNotMatch(text, /inferred types: \(none\)/);
});

test("panel_ontology_query finds a class with its axioms and inferred hierarchy", async () => {
  const payload = {
    state: "declared",
    sources: [{ format: "owl", url: "https://agent.example.com/o.ttl", status: "ok", bytes: 10 }],
    model: {
      counts: { classes: 1, slots: 0, enums: 0, individuals: 0 },
      classes: [{ id: "Human", label: "Human", description: "", parents: ["Person"], slots: [] }],
      slots: [],
      enums: [],
      individuals: [],
      axioms: {
        restrictions: [],
        equivalences: [
          {
            left: "Human",
            right: {
              op: "intersectionOf",
              of: [{ op: "class", of: ["Person"] }, { op: "class", of: ["Agent"] }],
            },
          },
        ],
        disjoints: [],
        classExpressions: [],
        propertyAxioms: {},
        individualAxioms: {},
        imports: [],
      },
      reasoning: {
        resolved: "rl",
        byEngine: {
          rl: {
            engine: "owlrl",
            consistent: true,
            unsatisfiable: [],
            conflicts: [],
            inferred: { hierarchy: [["Human", "Agent"]], types: [] },
          },
        },
        pending: [],
      },
    },
    warnings: [],
  };
  const { api, ui, calls } = fakeHost({ api: async () => payload });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "panel_ontology_query",
    arguments: { id: "a_1", kind: "class", name: "Human" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.equal(calls[0].path, "/api/panel/agents/a_1/ontology");
  const text = result.parts[0].text;
  assert.match(text, /class Human/);
  assert.match(text, /equivalence Human == intersectionOf\(Person, Agent\)/);
  assert.match(text, /inferred hierarchy \(by owlrl, not asserted\)/);
  assert.match(text, /Human -> Agent/);
  assert.match(text, /reasoning: resolved=rl/);
});

test("panel_ontology_query says the model is missing instead of claiming no match", async () => {
  const payload = { state: "declared", sources: [], model: null, warnings: [] };
  const { api, ui } = fakeHost({ api: async () => payload });
  const catalog = createCatalog({ api, ui, policy: "read" });
  const result = await catalog.execute({
    name: "panel_ontology_query",
    arguments: { id: "a_1", kind: "class", name: "Person" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.match(result.parts[0].text, /model: not available/);
});


// ------------------------------------------------- 本体图页（page: "ontology"）

const ONTOLOGY_PAGE_NAMES = [
  "graph_edges",
  "graph_search",
  "graph_select",
  "graph_state",
  "ontology_axioms",
  "ontology_overview",
  "ontology_query",
  "ontology_reason",
];

/** 图接缝：直接用页面导出的那份判据层（createGraphSeam），替身不再手抄规则。 */
function fakeGraphSeam() {
  const calls = [];
  const view = {
    selected: "",
    query: "",
    hiddenKinds: new Set(["disjoint"]),
    nodes: [
      { key: "class:Human", kind: "class", id: "Human", label: "Human" },
      { key: "slot:name", kind: "slot", id: "name", label: "Name" },
      { key: "enum:Status", kind: "enum", id: "Status", label: "Status" },
    ],
    edges: [{}, {}],
  };
  const seam = createGraphSeam({
    view,
    selectNode: (key) => {
      calls.push({ select: key.split(":") });
      view.selected = key;
    },
    scrollToCard: () => {},
    writeSearch: (text) => calls.push({ search: text }),
    syncToggle: (kind, visible) => calls.push({ edges: [kind, visible] }),
    highlight: () => {},
  });
  return { seam, calls, state: view };
}

test("the ontology page's results never point at a panel tool name", async () => {
  // 提示语里点名的工具必须是这一页真的有的那个（PAGE_ONTOLOGY_TOOLS）：
  // 漏传 tools 时 formatReasoning 会退回 PANEL_ONTOLOGY_TOOLS，输出里就会出现
  // 本体图页根本拿不到的 panel_* 名字。
  const { api, ui } = fakeHost({ api: async () => ontologyPayload() });
  const pageCatalog = createCatalog({ api, ui, policy: "read", page: "ontology", agentId: "a_1" });
  for (const name of ONTOLOGY_PAGE_NAMES) {
    const result = await pageCatalog.execute({
      name,
      arguments: { q: "no-such-entry", name: "no-such-entry", kind: "class" },
      deadlineMs: 5000,
    });
    const text = (result.parts || []).map((part) => part.text || "").join("\n");
    assert.doesNotMatch(text, /panel_[a-z_]+/, `${name} pointed at a panel tool`);
  }

  // 1) model 没解析出来：axioms / query 都该指向 ontology_overview。
  const bare = fakeHost({ api: async () => ontologyPayload({ model: {} }) });
  const bareCatalog = createCatalog({
    api: bare.api,
    ui: bare.ui,
    policy: "read",
    page: "ontology",
    agentId: "a_1",
  });
  for (const name of ["ontology_axioms", "ontology_query"]) {
    const result = await bareCatalog.execute({
      name,
      arguments: name === "ontology_query" ? { kind: "class", name: "Human" } : {},
      deadlineMs: 5000,
    });
    const text = result.parts[0].text;
    assert.match(text, /ontology_overview/, `${name} should point at ontology_overview`);
    assert.doesNotMatch(text, /panel_[a-z_]+/, `${name} pointed at a panel tool`);
  }

  // 2) 公理超 12 条、推断对超 40 条、还有一个 pending 引擎：三处插值各点各的页内工具。
  const manyAxioms = Array.from({ length: 14 }, (_, i) => ({
    left: "Human",
    right: { op: "class", of: [`C${i}`] },
  }));
  const big = ontologyPayload();
  big.model = {
    ...big.model,
    axioms: { equivalences: manyAxioms, disjoints: [], restrictions: [] },
    reasoning: {
      resolved: "rl",
      pending: ["dl"],
      byEngine: {
        rl: {
          engine: "owlrl",
          consistent: true,
          unsatisfiable: [],
          conflicts: [],
          inferred: {
            types: Array.from({ length: 41 }, (_, i) => [`x${i}`, "Human"]),
            hierarchy: [],
          },
        },
      },
    },
  };
  const rich = fakeHost({
    api: async (path) => {
      if (path.includes("/reason")) return big.model.reasoning;
      return big;
    },
  });
  const richCatalog = createCatalog({
    api: rich.api,
    ui: rich.ui,
    policy: "read",
    page: "ontology",
    agentId: "a_1",
  });
  const overview = await richCatalog.execute({
    name: "ontology_overview",
    arguments: {},
    deadlineMs: 5000,
  });
  assert.match(overview.parts[0].text, /ontology_axioms/, "the axioms hint names ontology_axioms");
  const reason = await richCatalog.execute({
    name: "ontology_reason",
    arguments: { detail: "types" },
    deadlineMs: 5000,
  });
  assert.match(reason.parts[0].text, /ontology_query/, "the inferred hint names ontology_query");
  const query = await richCatalog.execute({
    name: "ontology_query",
    arguments: { kind: "class", name: "Human" },
    deadlineMs: 5000,
  });
  assert.match(query.parts[0].text, /ontology_reason/, "the pending hint names ontology_reason");
  for (const result of [overview, reason, query]) {
    assert.doesNotMatch(result.parts[0].text, /panel_[a-z_]+/, "pointed at a panel tool");
  }
});

function ontologyPayload(overrides = {}) {
  return {
    state: "declared",
    sources: [{ format: "owl", url: "https://agent.example.com/o.ttl", status: "ok", bytes: 42 }],
    model: {
      title: "Human ontology",
      description: "",
      classes: [{ id: "Human", label: "Human", description: "", parents: ["Person"], slots: ["name"] }],
      slots: [{ id: "name", label: "Name", description: "", range: "string" }],
      enums: [{ id: "Status", label: "Status", description: "", values: ["active", "retired"] }],
      individuals: [{ id: "ada", label: "Ada", classes: ["Human"], fields: [] }],
      axioms: { equivalences: [], disjoints: [], restrictions: [] },
      counts: { classes: 1, slots: 1, enums: 1, individuals: 1 },
    },
    warnings: [],
    ...overrides,
  };
}

test("the ontology page declares its own 8 read-tier capabilities and none of the panel's read-tier ones", () => {
  const { api, ui } = fakeHost();
  const page = createCatalog({ api, ui, policy: "read", page: "ontology", agentId: "a_1" });
  assert.deepEqual([...page.names].sort(), ONTOLOGY_PAGE_NAMES);
  assert.equal(page.declarations.length, 8);
  // 面板页那 37 条一条都不该发到这一页的助手手上（没有输入框、没有会话、没有社区）。
  assert.equal(page.has("panel_overview"), false);
  assert.equal(page.has("ui_draft"), false);
  assert.equal(page.has("ui_open"), false);
  // 面板页也看不到这 8 条（两套名字互不相交）。
  const panel = createCatalog({ api, ui, policy: "read" });
  for (const name of ONTOLOGY_PAGE_NAMES) {
    assert.equal(panel.has(name), false, `${name} leaked onto the panel page`);
  }
  // 任何策略下这 8 条都是 read：read 策略就该全发。
  for (const policy of ["read", "act", "all", "delegate"]) {
    const scoped = createCatalog({ api, ui, policy, page: "ontology", agentId: "a_1" });
    assert.equal(scoped.declarations.length, 8, `${policy} should still expose all 8 read tools`);
  }
});

test("ontology_overview reads the bound agent, without an id argument", async () => {
  const { api, ui, calls } = fakeHost({ api: async () => ontologyPayload() });
  const catalog = createCatalog({ api, ui, policy: "read", page: "ontology", agentId: "a_9" });
  const result = await catalog.execute({
    name: "ontology_overview",
    arguments: { q: "ada" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.equal(calls[0].path, "/api/panel/agents/a_9/ontology");
  const text = result.parts[0].text;
  assert.match(text, /ontology: declared/);
  assert.match(text, /counts: classes=1 slots=1 enums=1 individuals=1/);
  // q 与查看器同一把尺子：ada 匹配个体，不匹配 Human 类。
  assert.match(text, /ada "Ada"/);
  assert.doesNotMatch(text, /Human "Human"/);
});

test("ontology_overview refuses an unknown argument instead of dropping it", async () => {
  const { api, ui } = fakeHost({ api: async () => ontologyPayload() });
  const catalog = createCatalog({ api, ui, policy: "read", page: "ontology", agentId: "a_9" });
  const result = await catalog.execute({
    name: "ontology_overview",
    arguments: { id: "a_9" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "error");
  assert.equal(result.reason, "ARGUMENTS_INVALID");
});

test("the ontology page tools say so when the page has no agent id", async () => {
  const { api, ui } = fakeHost({ api: async () => ontologyPayload() });
  const catalog = createCatalog({ api, ui, policy: "read", page: "ontology" });
  const result = await catalog.execute({
    name: "ontology_overview",
    arguments: {},
    deadlineMs: 5000,
  });
  assert.equal(result.status, "error");
  assert.match(result.parts[0].text, /no agent id/);
});

test("ontology_query reads an enum's values (the graph page draws enums too)", async () => {
  const { api, ui, calls } = fakeHost({ api: async () => ontologyPayload() });
  const catalog = createCatalog({ api, ui, policy: "read", page: "ontology", agentId: "a_1" });
  const result = await catalog.execute({
    name: "ontology_query",
    arguments: { kind: "enum", name: "Status" },
    deadlineMs: 5000,
  });
  assert.equal(result.status, "ok");
  assert.equal(calls[0].path, "/api/panel/agents/a_1/ontology");
  const text = result.parts[0].text;
  assert.match(text, /query kind=enum name="Status" matched=1/);
  assert.match(text, /enum Status "Status" values=active,retired/);
});

test("ontology_axioms and ontology_reason bind the page's agent id", async () => {
  const axioms = {
    kind: "all",
    total: 1,
    counts: { restriction: 1 },
    items: [
      {
        category: "restriction",
        onClass: "Human",
        onProperty: "name",
        op: "restriction",
        kind: "cardinality",
        value: 1,
      },
    ],
  };
  const reasoning = {
    requested: "auto",
    resolved: "rl",
    engineSource: "auto",
    available: { rl: { ok: true, engine: "owlrl", version: "1" }, dl: { ok: false, reason: "no java" } },
    byEngine: {
      rl: {
        engine: "owlrl",
        consistent: true,
        unsatisfiable: [],
        conflicts: [],
        counts: { inferredTypes: 0, inferredHierarchy: 1, inferredSameAs: 0 },
        inferred: { hierarchy: [["Human", "Person"]], types: [] },
      },
    },
    triples: 3,
    pending: [],
  };
  const paths = [];
  const { api, ui } = fakeHost({
    api: async (path) => {
      paths.push(path);
      if (path.includes("/reason")) return reasoning;
      if (path.includes("/axioms")) {
        // 服务端按请求的 kind 回（这里照做，测试才钉得住 query 真的传过去了）。
        const match = /[?&]kind=([^&]+)/.exec(path);
        return { ...axioms, kind: match ? decodeURIComponent(match[1]) : "all" };
      }
      // 公理层先读一次本体确认它声明了源（与 panel_ontology_axioms 同一条路）。
      return ontologyPayload();
    },
  });
  const catalog = createCatalog({ api, ui, policy: "read", page: "ontology", agentId: "a_1" });

  const axiomResult = await catalog.execute({
    name: "ontology_axioms",
    arguments: { kind: "restriction" },
    deadlineMs: 5000,
  });
  assert.equal(axiomResult.status, "ok");
  assert.match(axiomResult.parts[0].text, /axioms kind=restriction total=1/);
  assert.equal(paths[0], "/api/panel/agents/a_1/ontology");
  assert.match(paths[1], /^\/api\/panel\/agents\/a_1\/ontology\/axioms\?/);
  assert.match(paths[1], /kind=restriction/);

  const reasonResult = await catalog.execute({
    name: "ontology_reason",
    arguments: { engine: "auto", detail: "hierarchy" },
    deadlineMs: 5000,
  });
  assert.equal(reasonResult.status, "ok");
  assert.match(paths[2], /^\/api\/panel\/agents\/a_1\/ontology\/reason\?/);
  assert.match(reasonResult.parts[0].text, /\[rl\] engine=owlrl consistent=true/);
  assert.match(reasonResult.parts[0].text, /inferred hierarchy \(by owlrl — not asserted\)/);
  assert.match(reasonResult.parts[0].text, /Human -> Person/);
});

test("the graph tools drive the page seam and report what changed", async () => {
  const { api, ui } = fakeHost();
  const { seam, calls, state } = fakeGraphSeam();
  const catalog = createCatalog({
    api,
    ui: { ...ui, graph: seam },
    policy: "read",
    page: "ontology",
    agentId: "a_1",
  });

  const before = await catalog.execute({ name: "graph_state", arguments: {}, deadlineMs: 5000 });
  assert.equal(before.status, "ok");
  assert.match(before.parts[0].text, /nodes=3 edges=2/);
  assert.match(before.parts[0].text, /selected=\(none\)/);
  assert.match(before.parts[0].text, /hidden edges: disjoint/);

  const picked = await catalog.execute({
    name: "graph_select",
    arguments: { kind: "class", id: "Human" },
    deadlineMs: 5000,
  });
  assert.equal(picked.status, "ok");
  assert.match(picked.parts[0].text, /selected class Human \(Human\)/);
  assert.deepEqual(calls[0], { select: ["class", "Human"] });

  const missing = await catalog.execute({
    name: "graph_select",
    arguments: { kind: "class", id: "Missing" },
    deadlineMs: 5000,
  });
  assert.equal(missing.status, "error");
  assert.match(missing.parts[0].text, /no class named Missing/);

  const searched = await catalog.execute({
    name: "graph_search",
    arguments: { text: "human" },
    deadlineMs: 5000,
  });
  assert.equal(searched.status, "ok");
  assert.match(searched.parts[0].text, /search="human"/);
  assert.equal(state.query, "human");

  const cleared = await catalog.execute({ name: "graph_search", arguments: {}, deadlineMs: 5000 });
  assert.equal(cleared.parts[0].text, "search cleared");

  const shown = await catalog.execute({
    name: "graph_edges",
    arguments: { kind: "disjoint", visible: true },
    deadlineMs: 5000,
  });
  assert.equal(shown.status, "ok");
  assert.match(shown.parts[0].text, /edges disjoint shown/);
  assert.match(shown.parts[0].text, /visible: subclass,slot,equivalence,disjoint/);

  const hidden = await catalog.execute({
    name: "graph_edges",
    arguments: { kind: "slot", visible: false },
    deadlineMs: 5000,
  });
  assert.match(hidden.parts[0].text, /edges slot hidden/);

  const bogus = await catalog.execute({
    name: "graph_edges",
    arguments: { kind: "bogus", visible: true },
    deadlineMs: 5000,
  });
  assert.equal(bogus.status, "error");
  assert.equal(bogus.reason, "ARGUMENTS_INVALID");

  const after = await catalog.execute({ name: "graph_state", arguments: {}, deadlineMs: 5000 });
  assert.match(after.parts[0].text, /selected=class Human/);
  assert.match(after.parts[0].text, /hidden edges: slot/);
});

test("a page with no graph seam says so instead of failing with a TypeError", async () => {
  const { api, ui } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read", page: "ontology", agentId: "a_1" });
  const result = await catalog.execute({ name: "graph_state", arguments: {}, deadlineMs: 5000 });
  assert.equal(result.status, "error");
  assert.match(result.parts[0].text, /no ontology graph/);
});

test("every ontology page capability is a legal name with a closed object schema", () => {
  const { api, ui } = fakeHost();
  const catalog = createCatalog({ api, ui, policy: "read", page: "ontology", agentId: "a_1" });
  for (const declaration of catalog.declarations) {
    assert.match(declaration.name, NAME);
    assert.equal(declaration.parameters.type, "object");
    assert.equal(declaration.parameters.additionalProperties, false);
  }
});
