// ゲーム外テスト用の @minecraft/server スタブ。
// BP の実スクリプトをそのまま import して動かすためのもので、
// 実行したコマンド・動的プロパティ・タイマーを観測できるようにしてある。

export const commandLog = [];

function coordKey(location) {
  return `${Math.floor(location.x)},${Math.floor(location.y)},${Math.floor(location.z)}`;
}

export class FakeBlock {
  constructor(dimension, location, typeId) {
    this.dimension = dimension;
    this.location = { x: location.x, y: location.y, z: location.z };
    this.typeId = typeId;
    /** レッドストーン信号。undefined = 「読めない」（コンポーネント無しの実機に対応）。 */
    this.redstonePower = undefined;
  }

  getRedstonePower() {
    return this.redstonePower;
  }
}

export class FakeDimension {
  constructor(id) {
    this.id = id;
    this._blocks = new Map();
    this._unloaded = new Set();
    this._players = [];
  }

  setBlockType(location, typeId) {
    this._blocks.set(coordKey(location), new FakeBlock(this, location, typeId));
    return this._blocks.get(coordKey(location));
  }

  /** レッドストーン信号を置く。実機のレバーやダストに相当。 */
  setRedstonePower(location, power) {
    const key = coordKey(location);
    if (!this._blocks.has(key)) {
      this._blocks.set(key, new FakeBlock(this, location, "minecraft:redstone_block"));
    }
    this._blocks.get(key).redstonePower = power;
  }

  /** テスト用。プレイヤーをこのディメンションの座標に置く。 */
  addPlayer(player, location) {
    player.location = { x: location.x, y: location.y, z: location.z };
    this._players.push(player);
    return player;
  }

  getPlayers(options = {}) {
    const { location, maxDistance } = options;
    if (!location || maxDistance === undefined) return [...this._players];
    return this._players.filter((player) => {
      if (!player.location) return false;
      const dx = player.location.x - location.x;
      const dy = player.location.y - location.y;
      const dz = player.location.z - location.z;
      return Math.sqrt(dx * dx + dy * dy + dz * dz) <= maxDistance;
    });
  }

  removeBlock(location) {
    this._blocks.delete(coordKey(location));
  }

  /** チャンク未読み込みを模す。getBlock が例外を投げるようになる。 */
  markUnloaded(location) {
    this._unloaded.add(coordKey(location));
  }

  /** markUnloaded の逆。チャンクが読み込まれた状態に戻す。 */
  markLoaded(location) {
    this._unloaded.delete(coordKey(location));
  }

  getBlock(location) {
    const key = coordKey(location);
    // 実際の Bedrock はチャンクが読み込まれていなければ例外になる。
    // 読み込まれていれば、何も置かれていない場所でも空気ブロックが返る。
    if (this._unloaded.has(key)) throw new Error("chunk not loaded");
    return this._blocks.get(key) ?? new FakeBlock(this, location, "minecraft:air");
  }

  runCommand(command) {
    commandLog.push({ target: `dimension:${this.id}`, command });
    return { successCount: 1 };
  }
}

/** ItemStack のごく一部。リモコンのロア読み書きを検証するために要るぶんだけ。 */
export class FakeItemStack {
  constructor(typeId, lore = []) {
    this.typeId = typeId;
    this._lore = [...lore];
  }

  getLore() {
    return [...this._lore];
  }

  setLore(lines) {
    this._lore = Array.isArray(lines) ? [...lines] : [];
  }

  clone() {
    return new FakeItemStack(this.typeId, this._lore);
  }
}

export class FakeContainer {
  constructor(size = 36) {
    this.size = size;
    this._slots = new Map();
    /** setItem を無視する（アイテムを書き換えられない環境の再現）。 */
    this.readOnly = false;
    /** setItem で例外を投げる（同上・例外になる形の再現）。 */
    this.throwOnSet = false;
  }

  getItem(slot) {
    const item = this._slots.get(slot);
    // 実機の getItem は複製を返す。参照を返すと「書き戻し忘れ」に気づけない。
    return item ? item.clone() : undefined;
  }

  setItem(slot, item) {
    if (this.throwOnSet) throw new Error("container is read-only");
    if (this.readOnly) return;
    if (item === undefined) this._slots.delete(slot);
    else this._slots.set(slot, item.clone());
  }
}

export class FakePlayer {
  constructor(id, name = id) {
    this.id = id;
    this.name = name;
    this.messages = [];
    this.actionBar = undefined;
    this.isSneaking = false;
    this.selectedSlotIndex = 0;
    this._properties = new Map();
    this._container = new FakeContainer();
    const self = this;
    this.onScreenDisplay = {
      setActionBar(text) {
        self.actionBar = text;
      },
    };
  }

  /** テスト用。手に持たせる。 */
  setHeldItem(item) {
    this._container.setItem(this.selectedSlotIndex, item);
    return this;
  }

  getHeldItem() {
    return this._container.getItem(this.selectedSlotIndex);
  }

  get container() {
    return this._container;
  }

  getComponent(id) {
    if (id === "minecraft:inventory") return { container: this._container };
    return undefined;
  }

  runCommand(command) {
    commandLog.push({ target: `player:${this.id}`, command });
    return { successCount: 1 };
  }

  sendMessage(message) {
    this.messages.push(message);
  }

  getDynamicProperty(key) {
    return this._properties.get(key);
  }

  setDynamicProperty(key, value) {
    if (value === undefined) this._properties.delete(key);
    else this._properties.set(key, value);
  }
}

function createSignal() {
  const handlers = new Set();
  return {
    subscribe(handler) {
      handlers.add(handler);
      return handler;
    },
    unsubscribe(handler) {
      handlers.delete(handler);
    },
    /** テストからイベントを発火する。 */
    emit(event) {
      for (const handler of handlers) handler(event);
      return event;
    },
    get size() {
      return handlers.size;
    },
  };
}

const worldProperties = new Map();
const dimensions = new Map();

export const world = {
  getDimension(id) {
    if (!dimensions.has(id)) dimensions.set(id, new FakeDimension(id));
    return dimensions.get(id);
  },
  getDynamicProperty(key) {
    return worldProperties.get(key);
  },
  setDynamicProperty(key, value) {
    if (value === undefined) worldProperties.delete(key);
    else worldProperties.set(key, value);
  },
  getDynamicPropertyIds() {
    return [...worldProperties.keys()];
  },
  afterEvents: {
    worldLoad: createSignal(),
    playerBreakBlock: createSignal(),
    blockExplode: createSignal(),
    itemUse: createSignal(),
    playerLeave: createSignal(),
  },
  beforeEvents: {
    playerInteractWithBlock: createSignal(),
  },
};

let nextHandle = 1;
const timers = new Map(); // handle -> { dueTick, callback, intervalTicks }

export const system = {
  currentTick: 0,
  run(callback) {
    return system.runTimeout(callback, 1);
  },
  runTimeout(callback, ticks) {
    const handle = nextHandle++;
    timers.set(handle, { dueTick: system.currentTick + Math.max(1, ticks), callback });
    return handle;
  },
  runInterval(callback, ticks) {
    const handle = nextHandle++;
    const intervalTicks = Math.max(1, ticks);
    timers.set(handle, {
      dueTick: system.currentTick + intervalTicks,
      callback,
      intervalTicks,
    });
    return handle;
  },
  clearRun(handle) {
    timers.delete(handle);
  },
  afterEvents: {
    scriptEventReceive: createSignal(),
  },
};

/**
 * 模擬の実時刻（ミリ秒）。
 * 既定は 1 ティック = 50ms（= 20tps）で、advanceTicks の第2引数を増やすと
 * 「ティックが実時間より遅れている（サーバーが重い）」状況を再現できる。
 */
let mockNowMs = 0;

export function nowMs() {
  return mockNowMs;
}

/** 指定ティック進めて、期限の来たタイマーを発火する。 */
export function advanceTicks(count = 1, msPerTick = 50) {
  for (let i = 0; i < count; i++) {
    system.currentTick += 1;
    mockNowMs += msPerTick;
    const due = [...timers.entries()].filter(([, t]) => t.dueTick <= system.currentTick);
    for (const [handle, timer] of due) {
      if (timer.intervalTicks === undefined) {
        timers.delete(handle);
      } else {
        timer.dueTick = system.currentTick + timer.intervalTicks;
      }
      timer.callback();
    }
  }
}

export function pendingTimerCount() {
  return timers.size;
}

/**
 * Promise が解決するまでマイクロタスクとティックを交互に進める。
 * UI のように「await の途中で runTimeout を挟む」コードを testable にするためのもの。
 */
export async function settle(promise, maxTicks = 200) {
  let done = false;
  const wrapped = Promise.resolve(promise).then(
    (value) => {
      done = true;
      return value;
    },
    (err) => {
      done = true;
      throw err;
    }
  );
  for (let i = 0; i < maxTicks && !done; i++) {
    await new Promise((resolve) => setImmediate(resolve));
    if (done) break;
    advanceTicks(1);
  }
  await new Promise((resolve) => setImmediate(resolve));
  return wrapped;
}

/** テスト間で状態を持ち越さないための初期化。 */
export function resetStub() {
  commandLog.length = 0;
  worldProperties.clear();
  dimensions.clear();
  timers.clear();
  system.currentTick = 0;
  mockNowMs = 0;
}
