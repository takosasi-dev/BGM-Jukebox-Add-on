// ゲーム外テスト（消音標の再生側・担当 G）。
//
// 消音標（`bgmjb:bgm_mute`）は**エリア標の補集合**で、2 個以上を台に繋ぐと
// その 2 点を囲む直方体の中にいる人には鳴らさない。
//
// `test.mjs` は 5,000 行の単一ファイルで全員が衝突するので、こちらは自己完結させてある
// （ヘルパは `test_playback_extras.mjs` から必要なぶんだけ写した）。
//
// 実行: node tools/harness/test_mute.mjs

import assert from "node:assert/strict";
import {
  world,
  commandLog,
  advanceTicks,
  resetStub,
  nowMs,
  FakePlayer,
} from "./stubs/minecraft-server.mjs";

import {
  requestJukeboxPlay,
  getActiveSongId,
  listenerCountOf,
  resetPlaybackState,
  setCatalog,
  setWallClockForTesting,
  resolveMuteBox,
  resolveRange,
} from "../../addon/BgmJukeboxBP/scripts/playback.js";
import { setBlockLink } from "../../addon/BgmJukeboxBP/scripts/memory.js";
import {
  BLOCK_ID,
  DP_MUTE_LINK_PREFIX,
  DP_AREA_LINK_PREFIX,
  blockKey,
} from "../../addon/BgmJukeboxBP/scripts/constants.js";

// ループの再生し直しは実時刻を基準にするので、ハーネスの模擬時計に差し替える。
setWallClockForTesting(nowMs);

// --- 最小テストランナー -------------------------------------------------------

const results = [];
let currentGroup = "";

function group(name) {
  currentGroup = name;
}

async function test(name, fn) {
  resetStub();
  resetPlaybackState();
  try {
    await fn();
    results.push({ ok: true, name: `${currentGroup} / ${name}` });
  } catch (err) {
    results.push({ ok: false, name: `${currentGroup} / ${name}`, err });
  }
}

// --- テスト用のヘルパー -------------------------------------------------------

const DIM_ID = "minecraft:overworld";
const LOC = { x: 10, y: 64, z: -3 };
const JUKEBOX_KEY = blockKey(DIM_ID, LOC);

function dim() {
  return world.getDimension(DIM_ID);
}

function setupBlock(location = LOC) {
  const dimension = dim();
  dimension.setBlockType(location, BLOCK_ID);
  return dimension.getBlock(location);
}

/**
 * カタログ（`catalog.js` の出力の形）を作る。再生側が要るのは `songsById` だけなので、
 * `buildCatalog` は通さない（通すとカタログの検証まで巻き込む）。
 */
function useCatalog(...songs) {
  setCatalog({
    categories: [{ id: "c", displayName: "c", songs }],
    songsById: new Map(songs.map((s) => [s.id, s])),
    warnings: [],
    volumeStep: 10,
  });
}

function makeSong(overrides = {}) {
  const id = overrides.id || "s1";
  const base = `bgmjb.${id}`;
  return {
    id,
    displayName: `曲${id}`,
    soundEvent: base,
    soloSoundEvent: `${base}.solo`,
    volumeEvents: { 100: base },
    soloVolumeEvents: { 100: `${base}.solo` },
    durationSeconds: 10,
    loop: false,
    volume: 1,
    categoryId: "c",
    lyrics: [],
    ...overrides,
  };
}

function addPlayer(id, location) {
  return dim().addPlayer(new FakePlayer(id), location);
}

/** 消音標を置いて台に繋ぐ。**記録の持ち方はエリア標とまったく同じ。** */
function placeMute(location, jukeboxKey = JUKEBOX_KEY, dimensionId = DIM_ID) {
  setBlockLink(DP_MUTE_LINK_PREFIX, dimensionId, location, jukeboxKey);
}

/** 消音標を壊した状態（繋ぎ元のブロックが消えれば記録も一緒に消える）。 */
function breakMute(location, dimensionId = DIM_ID) {
  setBlockLink(DP_MUTE_LINK_PREFIX, dimensionId, location, undefined);
}

/** 箱の隅。この 2 点で x:8..14 / y:62..67 / z:-8..1 の直方体になる。 */
const MUTE_A = { x: 8, y: 62, z: -8 };
const MUTE_B = { x: 13, y: 66, z: 0 };
const INSIDE = { x: 11, y: 64, z: -4 };
const OUTSIDE = { x: 20, y: 64, z: -4 };

function placeBox() {
  placeMute(MUTE_A);
  placeMute(MUTE_B);
}

function commandsFor(playerId) {
  return commandLog.filter((e) => e.target === `player:${playerId}`).map((e) => e.command);
}

function playsoundsFor(playerId) {
  return commandsFor(playerId).filter((c) => c.startsWith("playsound"));
}

function stopsoundsFor(playerId) {
  return commandsFor(playerId).filter((c) => c.startsWith("stopsound"));
}

/** 一括で撃つ経路（`@a[r=...]`）で鳴らしたコマンド。 */
function broadcastPlaysounds() {
  return commandLog
    .map((e) => e.command)
    .filter((c) => c.startsWith("playsound") && c.includes("@a["));
}

// --- 箱の組み立て ----------------------------------------------------------------

group("消音標の箱");

await test("2 個繋ぐと 2 点を囲む直方体になる", () => {
  setupBlock();
  placeBox();

  const box = resolveMuteBox(dim(), LOC);
  assert.ok(box, "箱にならなかった");
  // 標そのものも含めたいので、ブロック中心から半ブロックぶん広げる（エリア標と同じ）。
  assert.deepEqual(box.min, { x: 8, y: 62, z: -8 });
  assert.deepEqual(box.max, { x: 14, y: 67, z: 1 });
});

await test("1 個しか繋がっていなければ箱にならない", () => {
  // 置き途中で黙り始めないように、エリア標が 1 個だと球に倒れるのと同じ流儀で無視する。
  setupBlock();
  placeMute(MUTE_A);

  assert.equal(resolveMuteBox(dim(), LOC), undefined);
});

await test("別ディメンションの標は箱に混ぜない", () => {
  setupBlock();
  placeMute(MUTE_A);
  placeMute(MUTE_B, JUKEBOX_KEY, "minecraft:nether");

  assert.equal(resolveMuteBox(dim(), LOC), undefined, "同じ台に 1 個しか残らないので箱にならない");
});

await test("別の台に繋いだ標はこの台の箱にならない", () => {
  setupBlock();
  placeMute(MUTE_A, blockKey(DIM_ID, { x: 99, y: 64, z: 99 }));
  placeMute(MUTE_B, blockKey(DIM_ID, { x: 99, y: 64, z: 99 }));

  assert.equal(resolveMuteBox(dim(), LOC), undefined);
});

await test("消音標は鳴る範囲（resolveRange）を変えない", () => {
  // 🔴 エリア標（鳴る箱）と消音標（鳴らない箱）は別物。一方を他方の記録に混ぜない。
  setupBlock();
  placeBox();

  assert.equal(resolveRange(dim(), LOC).kind, "sphere");
});

// --- 鳴らし始め ------------------------------------------------------------------

group("鳴らし始め");

await test("箱の中の人には最初から鳴らさない", () => {
  const block = setupBlock();
  const inside = addPlayer("inside", INSIDE);
  const outside = addPlayer("outside", { x: 18, y: 64, z: -3 });
  const song = makeSong();
  useCatalog(song);
  placeBox();

  requestJukeboxPlay(block, song, outside);

  assert.equal(playsoundsFor("inside").length, 0, playsoundsFor("inside").join("\n"));
  assert.equal(playsoundsFor("outside").length, 1, "箱の外の人には鳴る");
});

await test("箱の中の人は聞き手にも数えない", () => {
  const block = setupBlock();
  const inside = addPlayer("inside", INSIDE);
  addPlayer("outside", { x: 18, y: 64, z: -3 });
  const song = makeSong();
  useCatalog(song);
  placeBox();

  requestJukeboxPlay(block, song, inside);
  advanceTicks(20);

  assert.equal(listenerCountOf(DIM_ID, LOC), 1, "聞こえていない人がスキップ投票の母数に入っている");
});

await test("全員が箱の中でも一括で撃つ経路に落ちない", () => {
  // 🔴 ここが落ちると `@a[r=...]` になり、黙らせたい人全員に鳴る。
  const block = setupBlock();
  const inside = addPlayer("inside", INSIDE);
  const song = makeSong();
  useCatalog(song);
  placeBox();

  requestJukeboxPlay(block, song, inside);

  assert.equal(playsoundsFor("inside").length, 0);
  assert.deepEqual(broadcastPlaysounds(), []);
});

await test("消音標が無い台は今までどおり一括で撃つ経路の保険が残る", () => {
  const block = setupBlock();
  const song = makeSong();
  useCatalog(song);
  // 誰も居ない（getPlayers が人を取りこぼす版のための保険）。

  requestJukeboxPlay(block, song, undefined);

  assert.equal(broadcastPlaysounds().length, 1, broadcastPlaysounds().join("\n"));
});

await test("エリア標の箱の中でも、消音標の箱に入っていれば鳴らさない", () => {
  const block = setupBlock();
  const inside = addPlayer("inside", INSIDE);
  const song = makeSong();
  useCatalog(song);
  // 部屋の形に合わせて鳴らしている台の中に、静かにしたい一角がある形。
  setBlockLink(DP_AREA_LINK_PREFIX, DIM_ID, { x: 0, y: 60, z: -20 }, JUKEBOX_KEY);
  setBlockLink(DP_AREA_LINK_PREFIX, DIM_ID, { x: 20, y: 70, z: 10 }, JUKEBOX_KEY);
  placeBox();

  assert.equal(resolveRange(dim(), LOC).kind, "box", "エリア標の箱になっていない");
  requestJukeboxPlay(block, song, inside);

  assert.equal(playsoundsFor("inside").length, 0, playsoundsFor("inside").join("\n"));
});

// --- 鳴っている最中 ---------------------------------------------------------------

group("鳴っている最中");

await test("箱へ入った人にだけ stopsound @s を撃つ", () => {
  const block = setupBlock();
  const walker = addPlayer("walker", OUTSIDE);
  const stay = addPlayer("stay", { x: 18, y: 64, z: -3 });
  const song = makeSong({ durationSeconds: 30 });
  useCatalog(song);
  placeBox();

  requestJukeboxPlay(block, song, stay);
  assert.equal(playsoundsFor("walker").length, 1, "まだ箱の外なので鳴っている");

  walker.location = { ...INSIDE };
  advanceTicks(20);

  const stopped = stopsoundsFor("walker");
  assert.equal(stopped.length, 1, stopped.join("\n"));
  assert.equal(stopped[0], `stopsound @s ${song.soundEvent}`);
  assert.equal(stopsoundsFor("stay").length, 0, "箱の外の人まで止めている");
});

await test("同じ人に毎秒 stopsound を撃ち続けない", () => {
  const block = setupBlock();
  const walker = addPlayer("walker", OUTSIDE);
  const song = makeSong({ durationSeconds: 60 });
  useCatalog(song);
  placeBox();

  requestJukeboxPlay(block, song, walker);
  walker.location = { ...INSIDE };
  advanceTicks(20 * 6);

  assert.equal(stopsoundsFor("walker").length, 1, stopsoundsFor("walker").join("\n"));
});

await test("箱から出ても鳴り直さない", () => {
  // ⚠ 意図した割り切り。`/playsound` は途中から鳴らせないので、鳴らし直すと
  // その人の曲だけ頭に戻って他の人とずれる。次の曲の切れ目で自然に戻る。
  const block = setupBlock();
  const walker = addPlayer("walker", OUTSIDE);
  const song = makeSong({ durationSeconds: 60 });
  useCatalog(song);
  placeBox();

  requestJukeboxPlay(block, song, walker);
  walker.location = { ...INSIDE };
  advanceTicks(20 * 2);
  walker.location = { ...OUTSIDE };
  advanceTicks(20 * 3);

  assert.equal(playsoundsFor("walker").length, 1, playsoundsFor("walker").join("\n"));
  assert.equal(stopsoundsFor("walker").length, 1, "出入りのたびに撃ち直している");

  // もう聞こえていないので、出ても聞き手には戻さない（バーも歌詞も出さない）。
  assert.equal(listenerCountOf(DIM_ID, LOC), 0);

  // 一度黙らせた人を覚えていないと、入り直すたびに空撃ちの stopsound が増える。
  walker.location = { ...INSIDE };
  advanceTicks(20 * 2);
  assert.equal(stopsoundsFor("walker").length, 1, "入り直すたびに撃ち直している");
});

await test("次の曲の切れ目で鳴り直す", () => {
  const block = setupBlock();
  const walker = addPlayer("walker", OUTSIDE);
  const song = makeSong({ durationSeconds: 5, loop: true });
  useCatalog(song);
  placeBox();

  requestJukeboxPlay(block, song, walker);
  walker.location = { ...INSIDE };
  advanceTicks(20); // 黙らされる
  assert.equal(stopsoundsFor("walker").length, 1);

  walker.location = { ...OUTSIDE };
  advanceTicks(20 * 6); // 曲が終わってループが掛かり直る

  assert.ok(playsoundsFor("walker").length >= 2, playsoundsFor("walker").join("\n"));
  assert.equal(getActiveSongId(DIM_ID, LOC), "s1");
});

// --- 標を壊したとき --------------------------------------------------------------

group("標が消えたとき");

await test("標を壊すと箱も消える（鳴らし始めた時点の写しを使い続けない）", () => {
  // 🔴 2026-09-21 にスピーカーで実際に踏んだ形。写しを使い続けると壊した標の箱が残る。
  const block = setupBlock();
  const walker = addPlayer("walker", OUTSIDE);
  const song = makeSong({ durationSeconds: 60 });
  useCatalog(song);
  placeBox();

  requestJukeboxPlay(block, song, walker);
  breakMute(MUTE_B);
  walker.location = { ...INSIDE };
  advanceTicks(20 * 3);

  assert.equal(stopsoundsFor("walker").length, 0, "壊した標の箱が残っている");
});

await test("標を足すと鳴っている最中でも箱になる", () => {
  const block = setupBlock();
  const walker = addPlayer("walker", INSIDE);
  const song = makeSong({ durationSeconds: 60 });
  useCatalog(song);
  placeMute(MUTE_A); // 1 個だけ＝まだ箱ではない

  requestJukeboxPlay(block, song, walker);
  assert.equal(playsoundsFor("walker").length, 1, "箱になっていないのに鳴っていない");

  placeMute(MUTE_B);
  advanceTicks(20);

  assert.equal(stopsoundsFor("walker").length, 1, stopsoundsFor("walker").join("\n"));
});

// --- 結果 --------------------------------------------------------------------

const failed = results.filter((r) => !r.ok);
for (const result of results) {
  if (!result.ok) {
    console.log(`FAIL  ${result.name}`);
    console.log(`      ${result.err && result.err.message}`);
  }
}
console.log(`\n${results.length - failed.length}/${results.length} passed`);
if (failed.length > 0) process.exitCode = 1;
