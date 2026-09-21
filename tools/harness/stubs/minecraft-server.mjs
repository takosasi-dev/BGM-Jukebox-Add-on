// ゲーム外テスト用の @minecraft/server スタブ。
// BP の実スクリプトをそのまま import して動かすためのもので、
// 実行したコマンド・動的プロパティ・タイマーを観測できるようにしてある。

export const commandLog = [];

/** 出たパーティクル。演出が「出た／出ない」だけを見るために使う。 */
export const particleLog = [];

/** 出たアクションバー。`{playerId, text}`。バー表示が「出た／出ない」を見るために使う。 */
export const actionBarLog = [];

/**
 * いま「生きている」エンティティ。`spawnEntity` が足し、`remove()` が外す。
 * テストから直に push もできる（`{typeId, location, families, dimensionId}` の素の
 * オブジェクトで足りる。`dimensionId` を省くとどのディメンションからも見える）。
 */
export const fakeEntities = [];

function coordKey(location) {
  return `${Math.floor(location.x)},${Math.floor(location.y)},${Math.floor(location.z)}`;
}

function withinDistance(a, b, maxDistance) {
  const dx = a.x - b.x;
  const dy = a.y - b.y;
  const dz = a.z - b.z;
  return Math.sqrt(dx * dx + dy * dy + dz * dz) <= maxDistance;
}

/**
 * エンティティのごく一部。曲名表示（`bgmjb:bgm_label`）の出し入れを見るために要るぶんだけ。
 * `remove()` で `fakeEntities` から外れる = 実機で消えたのと同じに見える。
 */
export class FakeEntity {
  constructor(dimension, typeId, location) {
    this.dimension = dimension;
    this.dimensionId = dimension ? dimension.id : undefined;
    this.typeId = typeId;
    this.location = { x: location.x, y: location.y, z: location.z };
    this.nameTag = "";
    /** `getEntities({families})` の絞り込み用。テストから差し替える。 */
    this.families = [];
    this._properties = new Map();
  }

  remove() {
    const index = fakeEntities.indexOf(this);
    if (index >= 0) fakeEntities.splice(index, 1);
  }

  getDynamicProperty(key) {
    return this._properties.get(key);
  }

  setDynamicProperty(key, value) {
    if (value === undefined) this._properties.delete(key);
    else this._properties.set(key, value);
  }
}

/**
 * ブロック状態のごく一部。見た目（`bgmjb:style`）の切り替えを見るために要るぶんだけ。
 * 実機と同じく `withState` は**新しい permutation を返す**（元を書き換えない）。
 */
export class FakePermutation {
  constructor(states = {}) {
    this._states = { ...states };
  }

  getState(name) {
    return this._states[name];
  }

  withState(name, value) {
    return new FakePermutation({ ...this._states, [name]: value });
  }
}

export class FakeBlock {
  constructor(dimension, location, typeId) {
    this.dimension = dimension;
    this.location = { x: location.x, y: location.y, z: location.z };
    this.typeId = typeId;
    /** レッドストーン信号。undefined = 「読めない」（コンポーネント無しの実機に対応）。 */
    this.redstonePower = undefined;
    this.permutation = new FakePermutation();
    /** setPermutation で例外を投げる（状態を変えられない環境の再現）。 */
    this.throwOnSetPermutation = false;
  }

  getRedstonePower() {
    return this.redstonePower;
  }

  setPermutation(permutation) {
    if (this.throwOnSetPermutation) throw new Error("cannot set permutation");
    this.permutation = permutation;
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
    // 実機の `Player` は自分の居るディメンションを持っている。持たせておかないと、
    // プレイヤーの位置から天気や周りの敵を見る処理がスタブでは素通りしてしまう。
    player.dimension = this;
    this._players.push(player);
    return player;
  }

  /** テスト用。プレイヤーをこのディメンションから外す（離れた・抜けたの再現）。 */
  removePlayer(player) {
    const index = this._players.indexOf(player);
    if (index >= 0) this._players.splice(index, 1);
    if (player.dimension === this) player.dimension = undefined;
    return player;
  }

  getPlayers(options = {}) {
    const { location, maxDistance } = options;
    if (!location || maxDistance === undefined) return [...this._players];
    return this._players.filter(
      (player) => player.location && withinDistance(player.location, location, maxDistance)
    );
  }

  /**
   * `{type}` と `{location, maxDistance, families}` に対応。
   * `families` は実機と同じで**全部を満たすもの**だけを返す。
   */
  getEntities(options = {}) {
    const { type, location, maxDistance, families } = options;
    return fakeEntities.filter((entity) => {
      if (entity.dimensionId !== undefined && entity.dimensionId !== this.id) return false;
      if (type !== undefined && entity.typeId !== type) return false;
      if (families !== undefined && !families.every((f) => (entity.families || []).includes(f))) {
        return false;
      }
      if (location !== undefined && maxDistance !== undefined) {
        if (!entity.location) return false;
        if (!withinDistance(entity.location, location, maxDistance)) return false;
      }
      return true;
    });
  }

  spawnEntity(typeId, location) {
    const entity = new FakeEntity(this, typeId, location);
    fakeEntities.push(entity);
    return entity;
  }

  /**
   * 空へのレイ。**既定は `undefined`（= 何にも当たらない = 空が見えている）**。
   * 実機でも使えない環境があるので、地下判定は当たらなかったときに
   * 「地上」へ倒れる形でなければならない。
   */
  getBlockFromRay(location, direction, options) {
    return this._blockFromRay ? this._blockFromRay(location, direction, options) : undefined;
  }

  /** テスト用。`getBlockFromRay` の戻り値を差し替える。`undefined` で既定へ戻る。 */
  setBlockFromRay(fn) {
    this._blockFromRay = fn;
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

  /** 演出用。音には関わらないので、出たことだけ観測できれば足りる。 */
  spawnParticle(id, location) {
    if (this._throwOnParticle) throw new Error("particle unavailable");
    particleLog.push({ dimensionId: this.id, id, location: { ...location } });
  }

  /** テスト用。`spawnParticle` が例外を投げる環境を作る。 */
  breakParticles(broken = true) {
    this._throwOnParticle = broken;
  }

  getWeather() {
    return this._weather || "Clear";
  }

  /** テスト用。"Clear" | "Rain" | "Thunder"。 */
  setWeather(weather) {
    this._weather = weather;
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
        // 「いま出ている文字」だけだと、書き換わった回数や順番が見えない
        // （バー表示は毎秒書き換わるので、履歴が要る）。
        actionBarLog.push({ playerId: self.id, text });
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

/** 0〜23999。既定は昼（時刻・天候で曲を変える機能の判定に使う）。 */
let timeOfDay = 6000;

export const world = {
  getDimension(id) {
    if (!dimensions.has(id)) dimensions.set(id, new FakeDimension(id));
    return dimensions.get(id);
  },
  /** 全ディメンションのプレイヤー。拡声器（距離もディメンションも無視）が使う。 */
  getAllPlayers() {
    return [...dimensions.values()].flatMap((dimension) => dimension.getPlayers());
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
  getTimeOfDay() {
    return timeOfDay;
  },
  setTimeOfDay(value) {
    timeOfDay = value;
  },
  afterEvents: {
    worldLoad: createSignal(),
    playerBreakBlock: createSignal(),
    // 置いた瞬間。同じ座標に置き直したときに古い記録を引き継がないための後始末を
    // main.js が購読している。これが無いと購読ごと失敗して、その後始末が未検証になる。
    playerPlaceBlock: createSignal(),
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

/**
 * テスト間で状態を持ち越さないための初期化。
 *
 * **記録や状態を足したら、必ずここにも足すこと。** 消し忘れると前のテストの状態が
 * 次のテストへ漏れ、いちばん効かせたい「読み込み直した直後」の判定が
 * 初回でなくなってテストから触れなくなる（実際に踏んだ）。
 *
 * ディメンション単位のもの（置いたブロック・プレイヤー・`setBlockFromRay` の
 * 差し替え）は `dimensions.clear()` でインスタンスごと捨てるので個別の後始末は要らない。
 * モジュール単位で持っている `fakeEntities` / `actionBarLog` はここで消すしかない。
 */
export function resetStub() {
  commandLog.length = 0;
  particleLog.length = 0;
  actionBarLog.length = 0;
  fakeEntities.length = 0;
  worldProperties.clear();
  dimensions.clear();
  timers.clear();
  system.currentTick = 0;
  mockNowMs = 0;
  timeOfDay = 6000;
}
