// 担当 H（選曲装置のロジックと、選曲装置・消音標のメニュー）のぶんのテスト。
//
// 実行: node tools/harness/test_selector.mjs
//
// `tools/harness/test.mjs` は 5000 行の 1 枚で全員が衝突するので触らず、
// 同じ書き方（スタブ越しに実スクリプトを読む・ミニランナー）で自己完結させる。

import assert from "node:assert/strict";
import {
  world,
  commandLog,
  settle,
  resetStub,
  nowMs,
  advanceTicks,
  FakePlayer,
  FakeItemStack,
} from "./stubs/minecraft-server.mjs";
import {
  formLog,
  setFormResponder,
  resetForms,
  FormCancelationReason,
} from "./stubs/minecraft-server-ui.mjs";

import { buildCatalog } from "../../addon/BgmJukeboxBP/scripts/catalog.js";
import * as memoryModule from "../../addon/BgmJukeboxBP/scripts/memory.js";
import * as settingsModule from "../../addon/BgmJukeboxBP/scripts/settings.js";
import * as remoteModule from "../../addon/BgmJukeboxBP/scripts/remote.js";
import * as votingModule from "../../addon/BgmJukeboxBP/scripts/voting.js";
import {
  openSelectorMenu,
  openMuteMenu,
  selectorActionLabel,
  selectorTriggerLabel,
} from "../../addon/BgmJukeboxBP/scripts/ui.js";
import {
  requestJukeboxPlay,
  getActiveSongId,
  resetPlaybackState,
  setWallClockForTesting,
} from "../../addon/BgmJukeboxBP/scripts/playback.js";
import { resetRangeViewForTesting } from "../../addon/BgmJukeboxBP/scripts/rangeview.js";
import {
  BLOCK_ID,
  BLOCK_SELECTOR_ID,
  BLOCK_MUTE_ID,
  BLOCK_AREA_ID,
  ITEM_REMOTE_ID,
  DP_SELECTOR_LINK_PREFIX,
  DP_MUTE_LINK_PREFIX,
  DP_AREA_LINK_PREFIX,
  SELECTOR_BLOCK_KEY_PREFIXES,
  MUTE_BLOCK_KEY_PREFIXES,
  SELECTOR_PLAY,
  SELECTOR_STOP,
  SELECTOR_NEXT,
  SELECTOR_TRIGGER_OFF,
  SELECTOR_TRIGGER_NEAR,
  SELECTOR_TRIGGER_REDSTONE,
  SELECTOR_TRIGGER_BOTH,
  SELECTOR_RADIUS_DEFAULT,
  blockKey,
} from "../../addon/BgmJukeboxBP/scripts/constants.js";
import { CATALOG, SOUND_EVENTS } from "../../addon/BgmJukeboxBP/scripts/data/catalog_data.js";

// ループの再生し直しは実時刻を基準にするので、ハーネスの模擬時計に差し替える。
setWallClockForTesting(nowMs);

// main.js は読み込んだ時点でイベントを購読する。巡回も破壊の後始末もここから。
const mainModule = await import("../../addon/BgmJukeboxBP/scripts/main.js");

// --- 最小テストランナー -------------------------------------------------------

const results = [];
let currentGroup = "";

function group(name) {
  currentGroup = name;
}

async function test(name, fn) {
  resetStub();
  resetForms();
  resetPlaybackState();
  votingModule.resetVotingState();
  resetRangeViewForTesting();
  mainModule.resetPollStateForTesting();
  warnLog.length = 0;
  try {
    await fn();
    results.push({ ok: true, name: `${currentGroup} / ${name}` });
  } catch (err) {
    results.push({ ok: false, name: `${currentGroup} / ${name}`, err });
  }
}

// --- コンテンツログの写し -----------------------------------------------------
//
// 「繋ぎ先が壊れている・曲が無い」ときは何もしないのが正しいが、**黙って落とさず
// ログへ出す**ところまでが仕様（禁止事項 7-2）。出ていることを確かめる手段が要る。

const warnLog = [];
const realWarn = console.warn;
console.warn = (...args) => {
  warnLog.push(args.join(" "));
};
process.on("exit", () => {
  console.warn = realWarn;
});

function warned(part) {
  return warnLog.some((line) => line.includes(part));
}

// --- テスト用のヘルパー -------------------------------------------------------

const DIM_ID = "minecraft:overworld";
const LOC = { x: 10, y: 64, z: -3 };
const SELECTOR_LOC = { x: 20, y: 64, z: 0 };
const MUTE_LOC = { x: 30, y: 64, z: 0 };
const JUKEBOX_KEY = blockKey(DIM_ID, LOC);

function sampleCatalog() {
  return buildCatalog(CATALOG, SOUND_EVENTS);
}

/** 同梱サンプルの 1 曲目（main.js が読むカタログと同じもの）。 */
function sampleSong() {
  return sampleCatalog().categories[0].songs[0];
}

function setupJukebox(location = LOC) {
  const dimension = world.getDimension(DIM_ID);
  dimension.setBlockType(location, BLOCK_ID);
  return dimension.getBlock(location);
}

/**
 * 指示を出せる状態の選曲装置を置く。
 *
 * 既定は「人が入ったら / 曲を鳴らす」。発火だけ既定が off なので、
 * 何も渡さなければ**置いただけのブロックは動かない**ことも一緒に確かめられる。
 */
function setupSelector({
  trigger = SELECTOR_TRIGGER_NEAR,
  action = SELECTOR_PLAY,
  songId = sampleSong().id,
  link = JUKEBOX_KEY,
} = {}) {
  const dimension = world.getDimension(DIM_ID);
  dimension.setBlockType(SELECTOR_LOC, BLOCK_SELECTOR_ID);
  // 「無し」は null で渡す（undefined だと既定値が効いてしまう）。
  if (link) memoryModule.setBlockLink(DP_SELECTOR_LINK_PREFIX, DIM_ID, SELECTOR_LOC, link);
  if (songId) settingsModule.setSelectorSongId(DIM_ID, SELECTOR_LOC, songId);
  settingsModule.setSelectorAction(DIM_ID, SELECTOR_LOC, action);
  settingsModule.setSelectorTrigger(DIM_ID, SELECTOR_LOC, trigger);
  return dimension;
}

function placePlayer(dimension, id, location) {
  return dimension.addPlayer(new FakePlayer(id), location);
}

function playSoundCommands() {
  return commandLog.filter((e) => e.command.startsWith("playsound"));
}

function stopSoundCommands() {
  return commandLog.filter((e) => e.command.startsWith("stopsound"));
}

/** `MessageFormData` のボタンは文字列、`ActionFormData` は {label}。 */
function labelOf(button) {
  return typeof button === "string" ? button : button.label;
}

/** 指定した文字を含むボタンを順に押す。尽きたら閉じる。 */
function pressLabels(sequence) {
  let index = 0;
  setFormResponder((form) => {
    if (index >= sequence.length) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    const wanted = sequence[index];
    const selection = (form.buttons || []).findIndex((b) => labelOf(b).includes(wanted));
    if (selection < 0) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    index += 1;
    return { canceled: false, selection };
  });
}

function interactEvent(block, player, itemTypeId) {
  return {
    block,
    player,
    itemStack: itemTypeId ? { typeId: itemTypeId } : undefined,
    isFirstEvent: true,
    cancel: false,
  };
}

async function flush(ticks = 6) {
  for (let i = 0; i < ticks; i++) {
    await new Promise((resolve) => setImmediate(resolve));
    advanceTicks(1);
  }
  await new Promise((resolve) => setImmediate(resolve));
}

// --- 巡回 ---------------------------------------------------------------------

group("選曲装置の巡回");

await test("最初から人が範囲に居ても、いきなり指示を出さない", () => {
  // ワールドを読み込み直した直後は、既に人が立っている装置がありうる。
  // 初回を「入ってきた」と読むと、誰も触っていないのに一斉に鳴り出す。
  const dimension = setupSelector();
  setupJukebox();
  placePlayer(dimension, "standing", { x: 21, y: 64, z: 0 });
  commandLog.length = 0;

  mainModule.pollSelectors();

  assert.equal(playSoundCommands().length, 0);
});

await test("最初から信号が入っていても、いきなり指示を出さない", () => {
  const dimension = setupSelector({ trigger: SELECTOR_TRIGGER_REDSTONE });
  setupJukebox();
  placePlayer(dimension, "listener", { x: 11, y: 64, z: -3 });
  dimension.setRedstonePower({ x: 21, y: 64, z: 0 }, 15);
  commandLog.length = 0;

  mainModule.pollSelectors();

  assert.equal(playSoundCommands().length, 0);
});

await test("人が入った瞬間だけ指示し、立ち続けても繰り返さない", () => {
  const dimension = setupSelector();
  setupJukebox();
  commandLog.length = 0;

  mainModule.pollSelectors(); // 誰も居ない状態を覚える
  placePlayer(dimension, "customer", { x: 21, y: 64, z: 0 });
  mainModule.pollSelectors();
  assert.equal(playSoundCommands().length, 1);

  commandLog.length = 0;
  mainModule.pollSelectors();
  mainModule.pollSelectors();
  assert.equal(playSoundCommands().length, 0, "立っている間は繰り返さない");
});

await test("信号の立ち上がりで指示する", () => {
  const dimension = setupSelector({ trigger: SELECTOR_TRIGGER_REDSTONE });
  setupJukebox();
  placePlayer(dimension, "listener", { x: 11, y: 64, z: -3 });
  dimension.setRedstonePower({ x: 21, y: 64, z: 0 }, 0);
  commandLog.length = 0;

  mainModule.pollSelectors();
  dimension.setRedstonePower({ x: 21, y: 64, z: 0 }, 15);
  mainModule.pollSelectors();

  assert.equal(playSoundCommands().length, 1);
});

await test("「人か信号が入ったら」はどちらでも発火する", () => {
  const dimension = setupSelector({ trigger: SELECTOR_TRIGGER_BOTH });
  setupJukebox();
  dimension.setRedstonePower({ x: 21, y: 64, z: 0 }, 0);
  commandLog.length = 0;

  mainModule.pollSelectors(); // 何も無い状態を覚える
  dimension.setRedstonePower({ x: 21, y: 64, z: 0 }, 15);
  mainModule.pollSelectors();

  assert.equal(playSoundCommands().length, 1, "信号だけでも発火する");
});

await test("発火を「何もしない」にした装置は動かない", () => {
  const dimension = setupSelector({ trigger: SELECTOR_TRIGGER_OFF });
  setupJukebox();
  commandLog.length = 0;

  mainModule.pollSelectors();
  placePlayer(dimension, "customer", { x: 21, y: 64, z: 0 });
  mainModule.pollSelectors();

  assert.equal(playSoundCommands().length, 0, "置いただけの装置が鳴り出さない");
});

await test("選んだ曲を鳴らす（「前回の曲」ではない）", () => {
  // これがこの装置を足した理由。レッドストーン連動は前回の曲しか鳴らせなかった。
  const catalog = sampleCatalog();
  const previous = catalog.categories[0].songs[0];
  const other = catalog.categories[0].songs[1];
  const dimension = setupSelector({ songId: other.id });
  setupJukebox();
  // 「前回の曲」を記録だけ作る。実際に鳴らすと `requestJukeboxPlay` の連打よけに
  // 当たって、選曲装置の指示のほうが落ちてしまう。
  memoryModule.setJukeboxLastSong(DIM_ID, LOC, previous.id, previous.soundEvent);
  commandLog.length = 0;

  mainModule.pollSelectors();
  placePlayer(dimension, "customer", { x: 21, y: 64, z: 0 });
  mainModule.pollSelectors();

  assert.equal(getActiveSongId(DIM_ID, LOC), other.id);
  assert.notEqual(getActiveSongId(DIM_ID, LOC), previous.id);
});

await test("動作「止める」で繋ぎ先が止まる", () => {
  const dimension = setupSelector({ action: SELECTOR_STOP });
  const block = setupJukebox();
  placePlayer(dimension, "listener", { x: 11, y: 64, z: -3 });
  requestJukeboxPlay(block, sampleSong());
  assert.ok(getActiveSongId(DIM_ID, LOC), "まず鳴っている");
  commandLog.length = 0;

  mainModule.pollSelectors();
  placePlayer(dimension, "customer", { x: 21, y: 64, z: 0 });
  mainModule.pollSelectors();

  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
  assert.ok(stopSoundCommands().length > 0, commandLog.map((e) => e.command).join(" / "));
});

await test("動作「次の曲へ」で繋ぎ先がスキップする", () => {
  const catalog = sampleCatalog();
  const next = catalog.categories[0].songs[1];
  const dimension = setupSelector({ action: SELECTOR_NEXT });
  const block = setupJukebox();
  placePlayer(dimension, "listener", { x: 11, y: 64, z: -3 });
  requestJukeboxPlay(block, catalog.categories[0].songs[0]);
  // 予約を入れておく。**止めるだけなら予約は残る**ので、進んだことが確かめられる
  // （`skipJukebox` と `stopJukebox` を書き分けていたらここで割れる）。
  settingsModule.enqueueSong(DIM_ID, LOC, next.id);
  commandLog.length = 0;

  mainModule.pollSelectors();
  placePlayer(dimension, "customer", { x: 21, y: 64, z: 0 });
  mainModule.pollSelectors();

  assert.equal(getActiveSongId(DIM_ID, LOC), next.id);
  assert.deepEqual(settingsModule.getQueueSongIds(DIM_ID, LOC), [], "予約を使い切る");
});

await test("止める・次の曲へは曲を選ばなくても動く", () => {
  const dimension = setupSelector({ action: SELECTOR_STOP, songId: null });
  const block = setupJukebox();
  placePlayer(dimension, "listener", { x: 11, y: 64, z: -3 });
  requestJukeboxPlay(block, sampleSong());

  mainModule.pollSelectors();
  placePlayer(dimension, "customer", { x: 21, y: 64, z: 0 });
  mainModule.pollSelectors();

  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
  assert.equal(warned("曲が選ばれていません"), false);
});

// --- 何もしない場合（黙って落とさない） ------------------------------------------

group("選曲装置が何もしない場合");

await test("台に繋がっていなければ何もしない（ログには出る）", () => {
  const dimension = setupSelector({ link: null });
  setupJukebox();
  commandLog.length = 0;

  mainModule.pollSelectors();
  placePlayer(dimension, "customer", { x: 21, y: 64, z: 0 });
  mainModule.pollSelectors();

  assert.equal(playSoundCommands().length, 0);
  assert.ok(warned("繋がっていません"), warnLog.join(" / "));
});

await test("繋ぎ先の台が壊れていれば何もしない（ログには出る）", () => {
  const dimension = setupSelector();
  // 台を置かない = その座標は空気。記録だけが残っている状態。
  commandLog.length = 0;

  mainModule.pollSelectors();
  placePlayer(dimension, "customer", { x: 21, y: 64, z: 0 });
  mainModule.pollSelectors();

  assert.equal(playSoundCommands().length, 0);
  assert.ok(warned("台がありません"), warnLog.join(" / "));
});

await test("繋ぎ先のチャンクが読み込まれていなければ何もしない", () => {
  const dimension = setupSelector();
  setupJukebox();
  dimension.markUnloaded(LOC);
  commandLog.length = 0;

  mainModule.pollSelectors();
  placePlayer(dimension, "customer", { x: 21, y: 64, z: 0 });
  mainModule.pollSelectors();

  assert.equal(playSoundCommands().length, 0);
  assert.ok(warned("読み込まれていません"), warnLog.join(" / "));
  assert.equal(warned("台がありません"), false, "壊れたと決めつけない");
});

await test("曲が今のパックに無ければ何もしない（ログには出る）", () => {
  const dimension = setupSelector({ songId: "no_such_song" });
  setupJukebox();
  commandLog.length = 0;

  mainModule.pollSelectors();
  placePlayer(dimension, "customer", { x: 21, y: 64, z: 0 });
  mainModule.pollSelectors();

  assert.equal(playSoundCommands().length, 0);
  assert.ok(warned("今のパックにありません"), warnLog.join(" / "));
});

await test("曲を選んでいない装置は鳴らさない（ログには出る）", () => {
  const dimension = setupSelector({ songId: null });
  setupJukebox();
  commandLog.length = 0;

  mainModule.pollSelectors();
  placePlayer(dimension, "customer", { x: 21, y: 64, z: 0 });
  mainModule.pollSelectors();

  assert.equal(playSoundCommands().length, 0);
  assert.ok(warned("曲が選ばれていません"), warnLog.join(" / "));
});

await test("ロックされた台へは指示しない", () => {
  // 画面もディスクもコマンドも断っている以上、ここだけ通すと
  // 「レバー越しなら他人の台を動かせる」抜け道になる。
  const dimension = setupSelector();
  setupJukebox();
  settingsModule.setJukeboxOwner(DIM_ID, LOC, { id: "owner", name: "Owner" });
  commandLog.length = 0;

  mainModule.pollSelectors();
  placePlayer(dimension, "customer", { x: 21, y: 64, z: 0 });
  mainModule.pollSelectors();

  assert.equal(playSoundCommands().length, 0);
  assert.ok(warned("ロックしています"), warnLog.join(" / "));
});

// --- 記録と掃除 ---------------------------------------------------------------

group("選曲装置の記録");

await test("壊すと繋ぎ先も設定も消える", () => {
  const dimension = setupSelector();

  world.afterEvents.playerBreakBlock.emit({
    brokenBlockPermutation: { type: { id: BLOCK_SELECTOR_ID } },
    dimension,
    block: { location: SELECTOR_LOC },
  });

  assert.equal(
    memoryModule.getBlockLink(DP_SELECTOR_LINK_PREFIX, DIM_ID, SELECTOR_LOC),
    undefined
  );
  assert.equal(settingsModule.getSelectorSongId(DIM_ID, SELECTOR_LOC), undefined);
  assert.equal(settingsModule.getSelectorTrigger(DIM_ID, SELECTOR_LOC), SELECTOR_TRIGGER_OFF);
  assert.equal(settingsModule.getSelectorAction(DIM_ID, SELECTOR_LOC), SELECTOR_PLAY);
  assert.equal(settingsModule.getSelectorRadius(DIM_ID, SELECTOR_LOC), SELECTOR_RADIUS_DEFAULT);
});

await test("同じ場所に置き直した選曲装置は、古い繋ぎ先を引き継がない", () => {
  const dimension = setupSelector();

  world.afterEvents.playerPlaceBlock.emit({
    dimension,
    block: { typeId: BLOCK_SELECTOR_ID, location: SELECTOR_LOC },
  });

  assert.equal(
    memoryModule.getBlockLink(DP_SELECTOR_LINK_PREFIX, DIM_ID, SELECTOR_LOC),
    undefined
  );
});

await test("選曲装置の記録はジュークボックスの掃除で消えない", () => {
  // 一覧を混ぜると、「この座標に台が無い」という判定で立っているそばから消される。
  setupSelector();

  memoryModule.sweepOrphanedJukeboxMemory(() => false, Number.MAX_SAFE_INTEGER);

  assert.equal(
    memoryModule.getBlockLink(DP_SELECTOR_LINK_PREFIX, DIM_ID, SELECTOR_LOC),
    JUKEBOX_KEY
  );
  assert.equal(settingsModule.getSelectorSongId(DIM_ID, SELECTOR_LOC), sampleSong().id);
});

await test("消音標の記録は選曲装置の掃除で消えない", () => {
  setupSelector();
  memoryModule.setBlockLink(DP_MUTE_LINK_PREFIX, DIM_ID, MUTE_LOC, JUKEBOX_KEY);

  // 「どの座標にも選曲装置が無い」状況で選曲装置ぶんだけ掃除する。
  memoryModule.sweepOrphanedLinkMemory(
    SELECTOR_BLOCK_KEY_PREFIXES,
    () => false,
    Number.MAX_SAFE_INTEGER
  );

  assert.equal(memoryModule.getBlockLink(DP_MUTE_LINK_PREFIX, DIM_ID, MUTE_LOC), JUKEBOX_KEY);
  assert.equal(
    memoryModule.getBlockLink(DP_SELECTOR_LINK_PREFIX, DIM_ID, SELECTOR_LOC),
    undefined,
    "自分のぶんは消える"
  );
});

await test("選曲装置の記録はエリア標の掃除で消えない", () => {
  setupSelector();
  memoryModule.setBlockLink(DP_AREA_LINK_PREFIX, DIM_ID, { x: 4, y: 60, z: -10 }, JUKEBOX_KEY);

  memoryModule.sweepOrphanedLinkMemory(
    [DP_AREA_LINK_PREFIX],
    () => false,
    Number.MAX_SAFE_INTEGER
  );

  assert.equal(
    memoryModule.getBlockLink(DP_SELECTOR_LINK_PREFIX, DIM_ID, SELECTOR_LOC),
    JUKEBOX_KEY
  );
});

await test("消音標を壊すと記録が消える", () => {
  const dimension = world.getDimension(DIM_ID);
  dimension.setBlockType(MUTE_LOC, BLOCK_MUTE_ID);
  memoryModule.setBlockLink(DP_MUTE_LINK_PREFIX, DIM_ID, MUTE_LOC, JUKEBOX_KEY);

  world.afterEvents.playerBreakBlock.emit({
    brokenBlockPermutation: { type: { id: BLOCK_MUTE_ID } },
    dimension,
    block: { location: MUTE_LOC },
  });

  assert.equal(memoryModule.getBlockLink(DP_MUTE_LINK_PREFIX, DIM_ID, MUTE_LOC), undefined);
});

await test("消音標の記録はジュークボックスの掃除で消えない", () => {
  memoryModule.setBlockLink(DP_MUTE_LINK_PREFIX, DIM_ID, MUTE_LOC, JUKEBOX_KEY);

  memoryModule.sweepOrphanedJukeboxMemory(() => false, Number.MAX_SAFE_INTEGER);

  assert.equal(memoryModule.getBlockLink(DP_MUTE_LINK_PREFIX, DIM_ID, MUTE_LOC), JUKEBOX_KEY);
});

await test("掃除の一覧に選曲装置と消音標のぶんが入っている", () => {
  // 足し忘れると記録がワールドに残り続ける（引き継ぎメモ 4 章）。
  assert.ok(SELECTOR_BLOCK_KEY_PREFIXES.includes(DP_SELECTOR_LINK_PREFIX));
  assert.ok(MUTE_BLOCK_KEY_PREFIXES.includes(DP_MUTE_LINK_PREFIX));
  for (const prefix of MUTE_BLOCK_KEY_PREFIXES) {
    assert.equal(
      SELECTOR_BLOCK_KEY_PREFIXES.includes(prefix),
      false,
      "混ぜると、ある種類の掃除が別の種類の記録を消す"
    );
  }
});

// --- リモコンで繋ぐ -----------------------------------------------------------

group("リモコンで繋ぐ");

await test("リモコンで選曲装置を右クリックすると繋がる", async () => {
  const dimension = world.getDimension(DIM_ID);
  setupJukebox();
  dimension.setBlockType(SELECTOR_LOC, BLOCK_SELECTOR_ID);
  remoteModule.resetRemoteStateForTesting();
  const player = new FakePlayer("sel-link");
  player.setHeldItem(new FakeItemStack(ITEM_REMOTE_ID));
  remoteModule.setRemoteLink(player, DIM_ID, LOC);

  const ev = interactEvent(dimension.getBlock(SELECTOR_LOC), player, ITEM_REMOTE_ID);
  world.beforeEvents.playerInteractWithBlock.emit(ev);
  assert.equal(ev.cancel, true, "手持ちのブロックを置いてしまわない");
  await flush();

  assert.equal(
    memoryModule.getBlockLink(DP_SELECTOR_LINK_PREFIX, DIM_ID, SELECTOR_LOC),
    JUKEBOX_KEY
  );
  assert.ok(
    player.messages.some((m) => m.includes("選曲装置を繋ぎました")),
    player.messages.join(" / ")
  );
});

await test("リモコンで消音標を右クリックすると繋がる", async () => {
  const dimension = world.getDimension(DIM_ID);
  setupJukebox();
  dimension.setBlockType(MUTE_LOC, BLOCK_MUTE_ID);
  remoteModule.resetRemoteStateForTesting();
  const player = new FakePlayer("mute-link");
  player.setHeldItem(new FakeItemStack(ITEM_REMOTE_ID));
  remoteModule.setRemoteLink(player, DIM_ID, LOC);

  const ev = interactEvent(dimension.getBlock(MUTE_LOC), player, ITEM_REMOTE_ID);
  world.beforeEvents.playerInteractWithBlock.emit(ev);
  await flush();

  assert.equal(memoryModule.getBlockLink(DP_MUTE_LINK_PREFIX, DIM_ID, MUTE_LOC), JUKEBOX_KEY);
  assert.ok(
    player.messages.some((m) => m.includes("消音標を繋ぎました")),
    player.messages.join(" / ")
  );
});

// --- 選曲装置のメニュー -------------------------------------------------------

group("選曲装置のメニュー");

/** 画面を 1 枚開いて、押したボタンの並びを読む。 */
async function openSelector(player, sequence = []) {
  pressLabels(sequence);
  const dimension = world.getDimension(DIM_ID);
  await settle(openSelectorMenu(player, dimension, SELECTOR_LOC, sampleCatalog()));
  return formLog[0];
}

await test("今の値がボタンに出る", async () => {
  setupSelector({ action: SELECTOR_NEXT, trigger: SELECTOR_TRIGGER_REDSTONE });
  setupJukebox();
  const form = await openSelector(new FakePlayer("sel-menu"));

  const labels = form.buttons.map(labelOf);
  assert.ok(labels.some((l) => l.includes("動作: 次の曲へ")), labels.join(" / "));
  assert.ok(labels.some((l) => l.includes("発火: 信号が入ったら")), labels.join(" / "));
  assert.ok(labels.some((l) => l.includes("曲: Cat")), labels.join(" / "));
  assert.ok(
    labels.some((l) => l.includes(`人を見る範囲: ${SELECTOR_RADIUS_DEFAULT} ブロック`)),
    labels.join(" / ")
  );
});

await test("繋がっていなければ繋ぎ方を案内する", async () => {
  setupSelector({ link: null });
  const form = await openSelector(new FakePlayer("sel-unlinked"));

  assert.ok(form.body.includes("繋ぎ先"), form.body);
  assert.ok(form.body.includes("リモコン"), form.body);
  assert.equal(
    form.buttons.map(labelOf).some((l) => l.includes("リンクを解除")),
    false,
    "繋がっていないのに解除は出さない"
  );
});

await test("繋ぎ先が本文に出る", async () => {
  setupSelector();
  setupJukebox();
  const form = await openSelector(new FakePlayer("sel-linked"));

  assert.ok(form.body.includes("繋ぎ先: "), form.body);
  assert.ok(form.buttons.map(labelOf).some((l) => l.includes("リンクを解除")));
});

await test("動作を選び直せる", async () => {
  setupSelector();
  setupJukebox();
  const player = new FakePlayer("sel-action");
  await openSelector(player, ["動作:", "止める"]);

  assert.equal(settingsModule.getSelectorAction(DIM_ID, SELECTOR_LOC), SELECTOR_STOP);
  assert.ok(
    player.messages.some((m) => m.includes("動作を「止める」")),
    player.messages.join(" / ")
  );
});

await test("発火を選び直せる", async () => {
  setupSelector({ trigger: SELECTOR_TRIGGER_OFF });
  setupJukebox();
  const player = new FakePlayer("sel-trigger");
  await openSelector(player, ["発火:", "人か信号が入ったら"]);

  assert.equal(settingsModule.getSelectorTrigger(DIM_ID, SELECTOR_LOC), SELECTOR_TRIGGER_BOTH);
});

await test("リンクを解除できる", async () => {
  setupSelector();
  setupJukebox();
  const player = new FakePlayer("sel-unlink");
  await openSelector(player, ["リンクを解除"]);

  assert.equal(
    memoryModule.getBlockLink(DP_SELECTOR_LINK_PREFIX, DIM_ID, SELECTOR_LOC),
    undefined
  );
  assert.equal(
    settingsModule.getSelectorSongId(DIM_ID, SELECTOR_LOC),
    sampleSong().id,
    "曲の割り当ては残る"
  );
});

await test("曲の割り当てを消せる", async () => {
  setupSelector();
  setupJukebox();
  const player = new FakePlayer("sel-clear");
  await openSelector(player, ["曲の割り当てを消す"]);

  assert.equal(settingsModule.getSelectorSongId(DIM_ID, SELECTOR_LOC), undefined);
});

await test("消えた曲は「見つかりません」と出す", async () => {
  setupSelector({ songId: "no_such_song" });
  setupJukebox();
  const form = await openSelector(new FakePlayer("sel-missing"));

  assert.ok(
    form.buttons.map(labelOf).some((l) => l.includes("見つかりません")),
    form.buttons.map(labelOf).join(" / ")
  );
});

await test("素手の右クリックで選曲装置の画面が開く", async () => {
  const dimension = setupSelector();
  setupJukebox();
  const player = new FakePlayer("sel-bare");
  pressLabels([]);

  const ev = interactEvent(dimension.getBlock(SELECTOR_LOC), player, undefined);
  world.beforeEvents.playerInteractWithBlock.emit(ev);
  assert.equal(ev.cancel, true);
  await flush();

  assert.ok(
    formLog.some((f) => f.title === "BGM選曲装置"),
    formLog.map((f) => f.title).join(" / ")
  );
});

await test("ゲーム内に出す文字は日本語と ASCII だけ", () => {
  // 記号は実機で □ になる（引き継ぎメモ 4 章）。値の名前はここで固定しておく。
  const ok = /^[\x20-\x7E、。々-〇「」ぁ-ゟ゠-ヿ一-鿿]*$/;
  const texts = [
    selectorActionLabel(SELECTOR_PLAY),
    selectorActionLabel(SELECTOR_STOP),
    selectorActionLabel(SELECTOR_NEXT),
    selectorTriggerLabel(SELECTOR_TRIGGER_OFF),
    selectorTriggerLabel(SELECTOR_TRIGGER_NEAR),
    selectorTriggerLabel(SELECTOR_TRIGGER_REDSTONE),
    selectorTriggerLabel(SELECTOR_TRIGGER_BOTH),
  ];
  for (const text of texts) assert.ok(ok.test(text), text);
  assert.equal(selectorTriggerLabel(SELECTOR_TRIGGER_OFF), "何もしない");
});

// --- 消音標のメニュー ---------------------------------------------------------

group("消音標のメニュー");

async function openMute(player, sequence = []) {
  pressLabels(sequence);
  const dimension = world.getDimension(DIM_ID);
  await settle(openMuteMenu(player, dimension, MUTE_LOC, sampleCatalog()));
  return formLog[0];
}

await test("繋がっていなければ繋ぎ方を案内する", async () => {
  world.getDimension(DIM_ID).setBlockType(MUTE_LOC, BLOCK_MUTE_ID);
  const form = await openMute(new FakePlayer("mute-unlinked"));

  assert.ok(form.body.includes("リモコン"), form.body);
  assert.ok(form.body.includes("直方体"), form.body);
});

await test("1 個だけなら、まだ静かにならないと言う", async () => {
  setupJukebox();
  world.getDimension(DIM_ID).setBlockType(MUTE_LOC, BLOCK_MUTE_ID);
  memoryModule.setBlockLink(DP_MUTE_LINK_PREFIX, DIM_ID, MUTE_LOC, JUKEBOX_KEY);

  const form = await openMute(new FakePlayer("mute-one"));

  assert.ok(form.body.includes("1 個です"), form.body);
});

await test("2 個以上なら効いていると言う", async () => {
  setupJukebox();
  const dimension = world.getDimension(DIM_ID);
  dimension.setBlockType(MUTE_LOC, BLOCK_MUTE_ID);
  memoryModule.setBlockLink(DP_MUTE_LINK_PREFIX, DIM_ID, MUTE_LOC, JUKEBOX_KEY);
  memoryModule.setBlockLink(DP_MUTE_LINK_PREFIX, DIM_ID, { x: 34, y: 64, z: 4 }, JUKEBOX_KEY);

  const form = await openMute(new FakePlayer("mute-two"));

  assert.ok(form.body.includes("2 個の消音標"), form.body);
});

await test("リンクを解除できる", async () => {
  setupJukebox();
  world.getDimension(DIM_ID).setBlockType(MUTE_LOC, BLOCK_MUTE_ID);
  memoryModule.setBlockLink(DP_MUTE_LINK_PREFIX, DIM_ID, MUTE_LOC, JUKEBOX_KEY);

  const player = new FakePlayer("mute-unlink");
  await openMute(player, ["リンクを解除"]);

  assert.equal(memoryModule.getBlockLink(DP_MUTE_LINK_PREFIX, DIM_ID, MUTE_LOC), undefined);
  assert.ok(
    player.messages.some((m) => m.includes("消音標のリンクを解除")),
    player.messages.join(" / ")
  );
});

await test("素手の右クリックで消音標の画面が開く", async () => {
  const dimension = world.getDimension(DIM_ID);
  dimension.setBlockType(MUTE_LOC, BLOCK_MUTE_ID);
  const player = new FakePlayer("mute-bare");
  pressLabels([]);

  const ev = interactEvent(dimension.getBlock(MUTE_LOC), player, undefined);
  world.beforeEvents.playerInteractWithBlock.emit(ev);
  assert.equal(ev.cancel, true);
  await flush();

  assert.ok(
    formLog.some((f) => f.title === "BGM消音標"),
    formLog.map((f) => f.title).join(" / ")
  );
});

// --- 結果 --------------------------------------------------------------------

const failed = results.filter((r) => !r.ok);
for (const result of results) {
  if (!result.ok) {
    console.log(`FAIL  ${result.name}`);
    console.log(`      ${result.err && result.err.stack}`);
  }
}
console.log(`\n${results.length - failed.length}/${results.length} passed`);
if (failed.length > 0) process.exitCode = 1;
