/* notify.js —— 「任务完成提醒」的唯一真源。
 *
 * 三件事必须分开，因为它们的错法不同：
 *
 *   1. **偏好**：要不要提醒、有没有声音、音色、音量、是不是只在页面在后台时
 *      提醒、要不要发系统通知。与 layout.js 同一套规矩 —— 读回**宽松**（坏值
 *      回默认，别让人下次打开看到一个错位的设置），写入**严格**（字段名写错、
 *      类型写坏当场报错，绝不「什么都没发生、却回一个成功」）。
 *   2. **判据**：这一次任务完成该不该提醒。纯函数，tests/js/notify.test.mjs
 *      直接钉它 —— 页面里那条轮询路径太贵，判据不能只活在它里面。
 *   3. **音效**：WebAudio 现场合成，不新增任何二进制资源。没有 AudioContext
 *      的环境（node、老浏览器）安静地返回 false：没有声音不等于页面坏了。
 *
 * 为什么声音是合成的而不是一个 mp3：这个仓库没有构建步骤，静态文件就是全部。
 * 一段半秒的双音比一个二进制更容易审、也更容易改（频率与包络都在这里），
 * 还不会因为某个音频格式在不该失败的地方失败。
 */

export const NOTIFY_KEY = "oacp.notify.v1";
export const NOTIFY_VERSION = 1;

/** 音量：0 = 静音，100 = 最大。默认 60 —— 听得见，但不至于从别的房间跳起来。 */
export const VOLUME = Object.freeze({ min: 0, max: 100, default: 60 });

/**
 * 三种音色。名字与 UI 的选项是同一份（SOUND_NAMES），模型那边也用它当 enum ——
 * 三处各抄一份，迟早出现「设置面板里有的音色，模型说它不存在」。
 *
 * 每个音是若干正弦音符：频率（Hz）、相对起点的延迟（秒）、时长（秒）、
 * 与主音量相乘之前的相对响度。`gain` 都 ≤ 1，两音叠加也不会削顶。
 */
export const SOUNDS = Object.freeze({
  // 上行五度：880Hz → 1318.51Hz。短促、明亮，最像「叮—咚」。
  chime: Object.freeze({
    notes: Object.freeze([
      Object.freeze({ frequency: 880.0, at: 0.0, duration: 0.18, gain: 0.85 }),
      Object.freeze({ frequency: 1318.51, at: 0.1, duration: 0.45, gain: 0.7 }),
    ]),
  }),
  // 一个基音加两个泛音（2×、3×）：衰减长一点，像一枚小铃。
  bell: Object.freeze({
    notes: Object.freeze([
      Object.freeze({ frequency: 1046.5, at: 0.0, duration: 0.7, gain: 0.6 }),
      Object.freeze({ frequency: 2093.0, at: 0.0, duration: 0.45, gain: 0.18 }),
      Object.freeze({ frequency: 3139.5, at: 0.0, duration: 0.3, gain: 0.08 }),
    ]),
  }),
  // 单音、极短：只想起到「到这里了」的作用时用它。
  blip: Object.freeze({
    notes: Object.freeze([Object.freeze({ frequency: 660.0, at: 0.0, duration: 0.09, gain: 0.8 })]),
  }),
});
export const SOUND_NAMES = Object.freeze(Object.keys(SOUNDS));
export const SOUND_DEFAULT = "chime";

/** 音量 100 时单个音符的峰值幅度。两音叠加后约 0.5，留足了余量。 */
const MASTER_GAIN = 0.32;

/**
 * 包络的四个时间常数（秒）。散在 playSound 里的魔数没法审：试听与任务完成时
 * 听到的是同一套，调音就改这里。
 */
const ENVELOPE = Object.freeze({ preRoll: 0.02, attack: 0.012, stopMargin: 0.03, silent: 0.0001 });

function has(object, key) {
  return Object.prototype.hasOwnProperty.call(object, key);
}

function toNumber(value) {
  // `Number("")` 是 0，`Number("   ")` 也是 0 —— 空白字符串是**坏值**，不是
  // 「音量 0」。放它过去的话，一份读坏的存储会把人悄悄变静音，正是 clampVolume
  // 承诺不做的那件事。
  let number = value;
  if (typeof value === "string") number = value.trim() === "" ? Number.NaN : Number(value);
  return typeof number === "number" && Number.isFinite(number) ? number : null;
}

/**
 * 夹进 0~100。
 *
 * 读了坏值回**默认**而不是 0：一份读坏的存储不该把人的提示音悄悄变成静音
 * （那正是「设置了没生效」最说不清的一种）。
 */
function clampVolume(value, fallback = VOLUME.default) {
  const number = toNumber(value);
  if (number === null) return fallback;
  return Math.round(Math.min(Math.max(number, VOLUME.min), VOLUME.max));
}

/**
 * 布尔只能从布尔来。`Boolean("false")` 是 true —— 存储里一个字符串
 * `"false"` 会**打开**提醒，而人以为自己关掉了。
 */
function pickBoolean(value, fallback) {
  return typeof value === "boolean" ? value : fallback;
}

/** 全新的默认偏好。提醒默认开：加这个功能的理由就是「完成时告诉我」。 */
export function defaults() {
  return {
    enabled: true,
    sound: true,
    tone: SOUND_DEFAULT,
    volume: VOLUME.default,
    backgroundOnly: false,
    desktop: false,
  };
}

/**
 * 想要的值 → 真正生效的值。
 *
 * 与 `resolveLayout` 同一条纪律：越界的输入**照实报**（`adjusted`），
 * 不能夹完还回一个像模像样的成功 —— 模型会照着那个数字对用户说话。
 *
 * @returns {{settings: object, adjusted: string[]}}
 */
export function resolveNotify(wanted) {
  const base = defaults();
  const source = wanted && typeof wanted === "object" && !Array.isArray(wanted) ? wanted : {};
  const volume = clampVolume(source.volume, base.volume);
  const asked = toNumber(source.volume);
  const settings = {
    enabled: pickBoolean(source.enabled, base.enabled),
    sound: pickBoolean(source.sound, base.sound),
    tone: has(SOUNDS, source.tone) ? source.tone : base.tone,
    volume,
    backgroundOnly: pickBoolean(source.backgroundOnly, base.backgroundOnly),
    desktop: pickBoolean(source.desktop, base.desktop),
  };
  const adjusted = [];
  // 与**原始请求值**比，而不是与它的四舍五入比：100.4 被夹到 100、50.5 被
  // 取整到 51，都改了值却没报，等于把「越界的输入照实报」这句话撕了。
  if (asked !== null && asked !== volume) {
    adjusted.push(`volume ${asked} → ${volume}`);
  }
  return { settings, adjusted };
}

/**
 * 宽松读回：任何坏值都退回默认。
 *
 * 版本不对就当没存过（与 parseLayout 同一条理由：将来的 v2 可能换掉字段
 * 含义，静默按 v1 解释会得到一个错位的设置）。
 */
export function parseNotify(raw) {
  const base = defaults();
  if (raw === null || raw === undefined || raw === "") return base;
  let parsed = raw;
  if (typeof raw === "string") {
    try {
      parsed = JSON.parse(raw);
    } catch {
      return base;
    }
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return base;
  if (parsed.v !== undefined && parsed.v !== NOTIFY_VERSION) return base;
  return resolveNotify(parsed).settings;
}

/** 写盘用：只存生效值 + 版本号。 */
export function serializeNotify(settings) {
  return JSON.stringify({ v: NOTIFY_VERSION, ...resolveNotify(settings).settings });
}

/** `apply()` 认识的字段。多一个都不行 —— 见 apply 里的理由。 */
export const FIELDS = Object.freeze(["enabled", "sound", "tone", "volume", "backgroundOnly", "desktop"]);

/**
 * 建一个偏好控制器。人点设置面板、模型调 `ui_notify_settings`，都走
 * `apply()` —— 同一个写入口，于是「模型说改了」与「人看见的」不会分叉。
 *
 * 没有 localStorage 也能建（测试、隐私模式）：所有落盘操作都被挡在 try 里，
 * 这次的选择在本页面内仍然有效。
 *
 * @param {{storage?: object}} [options]
 */
export function createNotifyStore({ storage = null } = {}) {
  // `storage` 是调用方已经解析好的对象（app.js 的 safeLocalStorage 在访问
  // localStorage 那一步就把隐私模式的异常挡住了）。这里的 getItem / setItem
  // 仍可能抛，那两处各有自己的 try。
  const box = () => storage || null;

  const load = () => {
    try {
      const store = box();
      return parseNotify(store ? store.getItem(NOTIFY_KEY) : null);
    } catch {
      return defaults();
    }
  };

  let wanted = load();
  let applied = resolveNotify(wanted);
  const listeners = new Set();

  function snapshot() {
    return { ...applied.settings, adjusted: applied.adjusted.slice() };
  }

  function persist() {
    try {
      const store = box();
      if (store) store.setItem(NOTIFY_KEY, serializeNotify(wanted));
    } catch {
      /* 配额 / 隐私模式：这次的选择在本页面内仍然有效 */
    }
  }

  function announce() {
    const state = snapshot();
    for (const listener of listeners) {
      try {
        listener(state);
      } catch {
        /* 一个订阅者出错不该让其他订阅者收不到 */
      }
    }
  }

  /**
   * 唯一的写入口。
   *
   * 名字写错必须当场报错：静默丢参数的写入比拒绝更坏 —— 调用方会以为
   * 自己改成了，然后照着那个状态往下说。`layout.js` 的 `sidebar`/`side`
   * 就吃过这个亏。
   */
  function apply(patch = {}, { persist: save = true } = {}) {
    for (const key of Object.keys(patch)) {
      if (!FIELDS.includes(key)) {
        throw new Error(`unknown notify field: ${key} (expected ${FIELDS.join(" / ")})`);
      }
    }
    const next = { ...wanted };
    for (const key of ["enabled", "sound", "backgroundOnly", "desktop"]) {
      if (!has(patch, key)) continue;
      // 显式 `undefined` 也算写坏：静默跳过就是 apply 自称要消灭的那种
      // 「回了成功、其实什么都没发生」。
      if (typeof patch[key] !== "boolean") {
        throw new Error(`notify ${key} must be a boolean, got ${String(patch[key])}`);
      }
      next[key] = patch[key];
    }
    if (has(patch, "tone")) {
      if (!has(SOUNDS, patch.tone)) {
        throw new Error(`unknown notify tone: ${String(patch.tone)} (expected ${SOUND_NAMES.join(" / ")})`);
      }
      next.tone = patch.tone;
    }
    if (has(patch, "volume")) {
      if (typeof patch.volume !== "number" || !Number.isFinite(patch.volume)) {
        throw new Error(`notify volume must be a finite number, got ${String(patch.volume)}`);
      }
      next.volume = patch.volume;
    }

    applied = resolveNotify(next);
    // 与 layout 不同：这里没有视口，越界就是越界。生效值回写 wanted —— 否则
    // 140 会一直留在里面，让之后每一次 apply / get 都重报一遍「140 → 100」，
    // 而那次调用其实什么都没夹。
    wanted = { ...next, volume: applied.settings.volume };
    if (save) persist();
    announce();
    return snapshot();
  }

  /** 复位：所有偏好回到默认，并写盘。 */
  function reset() {
    wanted = defaults();
    applied = resolveNotify(wanted);
    persist();
    announce();
    return snapshot();
  }

  return {
    get state() {
      return snapshot();
    },
    apply,
    reset,
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

/**
 * 这一次完成该不该提醒 —— 纯函数，页面把「页面是不是在后台」与浏览器
 * 权限原样传进来，它只回答三个布尔。
 *
 * `reason` 是给测试与排查用的，不进文案：`disabled` = 人关掉了提醒，
 * `visible` = 选了「只在后台提醒」而现在页面就在眼前。
 *
 * @param {object} settings
 * @param {{hidden?: boolean, permission?: string}} [options]
 * @returns {{notify: boolean, sound: boolean, desktop: boolean, reason: string}}
 */
export function completionPlan(settings, { hidden = false, permission = "default" } = {}) {
  const value = settings && typeof settings === "object" ? settings : defaults();
  if (value.enabled !== true) return { notify: false, sound: false, desktop: false, reason: "disabled" };
  if (value.backgroundOnly === true && hidden !== true) {
    return { notify: false, sound: false, desktop: false, reason: "visible" };
  }
  return {
    notify: true,
    // 音效开关与音量是两件事：滑块拖到 0 也是静音，别让它照样响一声。
    sound: value.sound === true && clampVolume(value.volume) > 0,
    // 系统通知只有浏览器已经授权时才可能真的出现。未授权时**不**在这里弹授权框：
    // 完成的那一刻没有用户手势，浏览器只会静默拒绝，而「已通知」就成了谎话。
    desktop: value.desktop === true && permission === "granted",
    reason: "ok",
  };
}

/**
 * 一次「做完」的跃迁。
 *
 * 只看 `working → done`：`canceled` 是人自己按的停止，`failed` 不是成功，
 * 两者都不该响一声「完成」。id 不同就不是同一段会话（重新打开、换会话时
 * 上一代轮询的迟到回调也能走到这里）。
 */
export function finishedTurn(previous, next) {
  if (!previous || !next) return false;
  if (previous.id !== undefined && next.id !== undefined && previous.id !== next.id) return false;
  return previous.state === "working" && next.state === "done";
}

/**
 * 一个音色的播放计划：每音符的绝对响度已经乘过主音量。
 *
 * 纯数据，测试直接钉它（音量 0 → 空列表、音量越大越响、频率来自音色表）。
 */
export function noteSchedule(tone, volume) {
  const sound = SOUNDS[has(SOUNDS, tone) ? tone : SOUND_DEFAULT];
  const level = clampVolume(volume);
  if (level <= 0) return [];
  const master = MASTER_GAIN * (level / VOLUME.max);
  return sound.notes.map((note) => ({
    frequency: note.frequency,
    at: note.at,
    duration: note.duration,
    gain: Number((note.gain * master).toFixed(4)),
  }));
}

/** 一个 AudioContext 复用到底：每个音符建一个，但上下文只建一次。 */
let audioContext = null;

function contextCtor() {
  return globalThis.AudioContext || globalThis.webkitAudioContext;
}

/**
 * 拿一个可用的上下文。
 *
 * `closed` 的上下文不能再建振荡器（浏览器或系统可能在我们不知情时把它关掉），
 * 所以它必须被**重建** —— 否则一次关闭之后提示音会永久静默到下一次刷新，而这
 * 正是「设置了却没声音」最难查的那一类。
 */
function contextFor(AudioContextImpl) {
  // 注入的实例**不进缓存**、失败也不清缓存：那是调用方（测试、别的宿主）的
  // 上下文，与页面这一份无关。混在一起的话，一次注入就会把真实上下文挤掉。
  if (AudioContextImpl) {
    try {
      return new AudioContextImpl();
    } catch {
      return null;
    }
  }
  if (audioContext && audioContext.state !== "closed") return audioContext;
  const Ctor = contextCtor();
  if (typeof Ctor !== "function") {
    audioContext = null;
    return null;
  }
  try {
    audioContext = new Ctor();
  } catch {
    audioContext = null;
  }
  return audioContext;
}

/** 上下文被挂起时试一次恢复，但**不等**它 —— 声音晚一点比卡住更可接受。 */
function wake(audio) {
  // Safari 还有第四种状态 "interrupted"（被系统打断之后）：它既不是 running
  // 也不是 closed，不按 suspended 处理的话，上下文会一直哑着直到刷新。
  const asleep = audio && (audio.state === "suspended" || audio.state === "interrupted");
  if (!asleep || typeof audio.resume !== "function") return;
  try {
    const pending = audio.resume();
    if (pending && typeof pending.catch === "function") pending.catch(() => {});
  } catch {
    /* 老浏览器：resume 可能直接抛，忽略 */
  }
}

/**
 * 在用户手势里预热音频上下文。
 *
 * 浏览器的自动播放策略只允许在用户手势里启动 AudioContext，而任务完成的
 * 那一刻不一定有手势。所以页面在第一次点击 / 按键时先调它一次；失败就
 * 静默 —— 没声音不等于页面坏了，设置面板里的「试听」仍然是一次手势。
 *
 * @returns {boolean} 是否拿到了可用的上下文
 */
export function primeSound({ AudioContextImpl = null } = {}) {
  const audio = contextFor(AudioContextImpl);
  if (!audio) return false;
  wake(audio);
  return true;
}

/**
 * 播放一次提示音。返回是否真的排上了音 —— 调用方据此决定要不要说一句
 * 「这个浏览器出不了声」，而不是对着一片安静假装播放了。
 *
 * @param {string} tone  音色（不认识的回落到默认）
 * @param {number} volume 0~100
 * @param {{context?: object, AudioContextImpl?: Function}} [options]
 */
export function playSound(tone, volume, { context = null, AudioContextImpl = null } = {}) {
  const notes = noteSchedule(tone, volume);
  // 这里的 `false` 有两个来源，调用方分不清：音量 0 是「本来就没声」，拿不到
  // AudioContext 是「这个环境出不了声」。设置面板的试听先看自己的音量，再决定
  // 要不要说「浏览器出不了声」—— 别把静音报成故障。
  if (!notes.length) return false;
  const audio = context || contextFor(AudioContextImpl);
  if (!audio) return false;
  wake(audio);
  const now = toNumber(audio.currentTime) || 0;
  let scheduled = 0;
  for (const note of notes) {
    // 每一颗音各管各的：第三颗失败不该把前两颗已经排上的音否掉 —— 否则会出现
    // 「返回 false、其实已经响了一半」那种最难解释的状态。
    try {
      const start = now + ENVELOPE.preRoll + note.at;
      const oscillator = audio.createOscillator();
      const gain = audio.createGain();
      oscillator.type = "sine";
      if (oscillator.frequency && oscillator.frequency.setValueAtTime) {
        oscillator.frequency.setValueAtTime(note.frequency, start);
      }
      if (gain.gain) {
        // 指数包络不能落到 0：用 ENVELOPE.silent 当「静音」，否则 ramp 会抛。
        gain.gain.setValueAtTime(ENVELOPE.silent, start);
        gain.gain.exponentialRampToValueAtTime(note.gain, start + ENVELOPE.attack);
        gain.gain.exponentialRampToValueAtTime(ENVELOPE.silent, start + note.duration);
      }
      oscillator.connect(gain);
      if (typeof gain.connect === "function") gain.connect(audio.destination);
      oscillator.start(start);
      oscillator.stop(start + note.duration + ENVELOPE.stopMargin);
      scheduled += 1;
    } catch {
      // 设备被拔掉、上下文被关掉：这一颗排不上就跳过，剩下的照排。
    }
  }
  return scheduled > 0;
}
