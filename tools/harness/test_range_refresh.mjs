// ゲーム外テスト（再生まわりの改善 2 件・担当 I）。
//
// 1. 鳴る範囲（`entry.range` / `entry.radius`）を見張りの巡回で引き直す。
//    鳴らし始めた時点の写しを使い続けると、エリア標や拡声器を壊しても
//    その曲のあいだは古い箱のままになる（消音標で先に直したのと同じ形の問題）。
// 2. 連続再生（カテゴリ順・カテゴリからランダム）の対象を**曲の `categoryId`**
//    からカタログに引きに行く。写しをメモリに持たないので、ワールドを
//    読み込み直しても単曲に戻らない。
// 3. 「最近かけた曲」の記録を、人が分かる経路からだけ呼ぶ。
//
// `test.mjs` は 5,000 行の単一ファイルで全員が衝突するので、こちらは自己完結させてある
// （ヘルパは `test_mute.mjs` から必要なぶんだけ写した）。
//
// 実行: node tools/harness/test_range_refresh.mjs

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
  playSolo,
  stopJukebox,
  getActiveSongId,
  listActiveJukeboxes,
  listenerCountOf,
  playlistFor,
  resetPlaybackState,
  setCatalog,
  setWallClockForTesting,
  resolveRange,
} from "../../addon/BgmJukeboxBP/scripts/playback.js";
import { setBlockLink } from "../../addon/BgmJukeboxBP/scripts/memory.js";
import { getHistorySongIds } from "../../addon/BgmJukeboxBP/scripts/favorites.js";
import { setPlaylistMode } from "../../addon/BgmJukeboxBP/scripts/settings.js";
import {
  BLOCK_ID,
  DP_AREA_LINK_PREFIX,
  DP_BROADCAST_LINK_PREFIX,
  JUKEBOX_RADIUS,
  MAX_RADIUS,
  PLAYLIST_SEQUENCE,
  PLAYLIST_SHUFFLE,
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
 * カタログ（`catalog.js` の出力の形）を作る。連続再生の対象はカテゴリから引くので、
 * **`categories` も曲の `categoryId` と噛み合う形で作る**（`songsById` だけでは足りない）。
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

/** エリア標を置いて台に繋ぐ。 */
function placeArea(location, jukeboxKey = JUKEBOX_KEY, dimensionId = DIM_ID) {
  setBlockLink(DP_AREA_LINK_PREFIX, dimensionId, location, jukeboxKey);
}

/** エリア標を壊した状態（繋ぎ元のブロックが消えれば記録も一緒に消える）。 */
function breakArea(location, dimensionId = DIM_ID) {
  setBlockLink(DP_AREA_LINK_PREFIX, dimensionId, location, undefined);
}

/**
 * 箱の隅。この 2 点で x:0..21 / y:60..71 / z:-20..11 の直方体になり、
 * 中心から角までは 20 ブロック（＝球の 16 と見分けがつく）。
 */
const AREA_A = { x: 0, y: 60, z: -20 };
const AREA_B = { x: 20, y: 70, z: 10 };
const BOX_RADIUS = 20;

/** 箱の中だが、球（16 ブロック）の外。範囲の種類が変わったことが見える場所。 */
const FAR_IN_BOX = { x: 10.5, y: 64.5, z: -19 };
const NEAR = { x: 12, y: 64, z: -3 };

function placeBox() {
  placeArea(AREA_A);
  placeArea(AREA_B);
}

function commandsFor(playerId) {
  return commandLog.filter((e) => e.target === `player:${playerId}`).map((e) => e.command);
}

function stopsoundsFor(playerId) {
  return commandsFor(playerId).filter((c) => c.startsWith("stopsound"));
}

function playsoundsFor(playerId) {
  return commandsFor(playerId).filter((c) => c.startsWith("playsound"));
}

/** 一括で撃った停止コマンドの `r=` の値（半径がどう更新されたかを見る）。 */
function broadcastStopRadii() {
  return commandLog
    .map((e) => e.command)
    .filter((c) => c.startsWith("stopsound @a["))
    .map((c) => Number(/r=([0-9.]+)/.exec(c)[1]));
}

// --- 鳴る範囲を引き直す ---------------------------------------------------------

group("鳴る範囲を引き直す");

await test("止める半径は箱の広さで撃つ（引き直す前の基準）", () => {
  const block = setupBlock();
  addPlayer("near", NEAR);
  const song = makeSong({ durationSeconds: 60 });
  useCatalog(song);
  placeBox();
  assert.equal(resolveRange(dim(), LOC).kind, "box", "箱になっていない");

  requestJukeboxPlay(block, song);
  advanceTicks(20);
  commandLog.length = 0;
  stopJukebox(dim(), LOC);

  assert.deepEqual(broadcastStopRadii(), [BOX_RADIUS]);
});

await test("エリア標を壊すと、止める半径も球のものへ戻る", () => {
  // 🔴 `entry.radius` を一緒に更新しないと「鳴る範囲は新しいのに、止める範囲は古い」
  // というちぐはぐが残る（停止コマンドの届く範囲はこちらで決まる）。
  const block = setupBlock();
  addPlayer("near", NEAR);
  const song = makeSong({ durationSeconds: 60 });
  useCatalog(song);
  placeBox();

  requestJukeboxPlay(block, song);
  breakArea(AREA_B); // 1 個まで壊したので球へ倒れる
  advanceTicks(20); // 見張りの巡回で引き直される
  commandLog.length = 0;
  stopJukebox(dim(), LOC);

  assert.deepEqual(broadcastStopRadii(), [JUKEBOX_RADIUS], "壊した標の箱の半径が残っている");
});

await test("拡声器を壊すと、止める半径も球のものへ戻る", () => {
  const block = setupBlock();
  addPlayer("near", NEAR);
  const song = makeSong({ durationSeconds: 60 });
  useCatalog(song);
  setBlockLink(DP_BROADCAST_LINK_PREFIX, DIM_ID, { x: 3, y: 64, z: 3 }, JUKEBOX_KEY);
  assert.equal(resolveRange(dim(), LOC).radius, MAX_RADIUS);

  requestJukeboxPlay(block, song);
  setBlockLink(DP_BROADCAST_LINK_PREFIX, DIM_ID, { x: 3, y: 64, z: 3 }, undefined);
  advanceTicks(20);
  commandLog.length = 0;
  stopJukebox(dim(), LOC);

  assert.deepEqual(broadcastStopRadii(), [JUKEBOX_RADIUS]);
});

await test("エリア標を足すと、鳴っている最中でも箱の広さで聞き手を数える", () => {
  // 球（16）の外に居る人は、箱になった時点で範囲内になる。
  const block = setupBlock();
  addPlayer("near", NEAR);
  addPlayer("far", FAR_IN_BOX);
  const song = makeSong({ durationSeconds: 60 });
  useCatalog(song);

  requestJukeboxPlay(block, song);
  advanceTicks(20);
  assert.equal(listenerCountOf(DIM_ID, LOC), 1, "まだ球なので遠い人は範囲外");

  placeBox();
  advanceTicks(20);

  assert.equal(listenerCountOf(DIM_ID, LOC), 2, "箱になったのに範囲が古いまま");
});

await test("範囲が狭くなって外れた人の音は止めない", () => {
  // ⚠ `/playsound` は撃ったら最後まで鳴る。ここで止めると「エリア標を 1 個
  // 動かしただけで曲が切れる」になるので、**範囲から外れただけでは止めない**
  // （消音標は明示的に黙らせる装置なので、あちらは止める）。
  const block = setupBlock();
  addPlayer("near", NEAR);
  addPlayer("far", FAR_IN_BOX);
  const song = makeSong({ durationSeconds: 60 });
  useCatalog(song);
  placeBox();

  requestJukeboxPlay(block, song);
  assert.equal(playsoundsFor("far").length, 1, "箱の中なので鳴っているはず");

  breakArea(AREA_B);
  advanceTicks(20 * 3);

  assert.deepEqual(stopsoundsFor("far"), [], "範囲から外れただけの人の曲を切っている");
  assert.equal(getActiveSongId(DIM_ID, LOC), "s1", "台の再生まで畳まれている");
});

await test("鳴らし方（距離減衰なしか）は途中で書き換えない", () => {
  // すでに撃った音の鳴り方は変えられず、覚えているイベント名もそちらで選んでいる。
  // ここを書き換えると記録だけが実際とずれる。
  const block = setupBlock();
  addPlayer("near", NEAR);
  const song = makeSong({ durationSeconds: 60 });
  useCatalog(song);
  placeBox();

  requestJukeboxPlay(block, song);
  assert.equal(listActiveJukeboxes()[0].area, true);

  breakArea(AREA_B);
  advanceTicks(20 * 2);

  assert.equal(listActiveJukeboxes()[0].area, true, "鳴っている最中に鳴らし方が変わっている");
});

await test("次の曲は新しい範囲で鳴る", () => {
  const block = setupBlock();
  addPlayer("near", NEAR);
  const far = addPlayer("far", FAR_IN_BOX);
  const song = makeSong({ durationSeconds: 10, loop: true });
  useCatalog(song);
  placeBox();

  requestJukeboxPlay(block, song);
  breakArea(AREA_B);
  advanceTicks(201); // 曲が終わってループが掛かり直る

  assert.equal(playsoundsFor(far.id).length, 1, "球に戻ったのに範囲外の人へ鳴らし直している");
});

// --- 連続再生の対象をカテゴリから引く ---------------------------------------------

group("連続再生の対象");

await test("曲一覧を渡されなくても、曲のカテゴリから次へ進む", () => {
  // 🔴 ワールドを読み込み直した後の形。再生状態はメモリ上だけなので空から始まり、
  // レッドストーン・感知・コマンドブロックの経路は曲一覧を渡してこない。
  const block = setupBlock();
  const songA = makeSong({ id: "s1" });
  const songB = makeSong({ id: "s2" });
  useCatalog(songA, songB);
  setPlaylistMode(DIM_ID, LOC, PLAYLIST_SEQUENCE);

  requestJukeboxPlay(block, songA); // 第 4 引数（曲一覧）を渡さない
  advanceTicks(201);

  assert.equal(getActiveSongId(DIM_ID, LOC), "s2", "単曲に戻っている");
});

await test("ランダムでも曲一覧を渡されなくてもカテゴリから引く", () => {
  const block = setupBlock();
  const songA = makeSong({ id: "s1" });
  const songB = makeSong({ id: "s2" });
  useCatalog(songA, songB);
  setPlaylistMode(DIM_ID, LOC, PLAYLIST_SHUFFLE);

  requestJukeboxPlay(block, songA);
  advanceTicks(201);

  // 2 曲しか無いので、今の曲を候補から外せば残りは 1 曲に決まる。
  assert.equal(getActiveSongId(DIM_ID, LOC), "s2");
});

await test("別のカテゴリを予約で挟んでも、連続再生は元のカテゴリのまま", () => {
  // 🔴 README の予約の節が「予約を使い切ったら、それまでどおりの連続再生に戻る」と
  // 約束している。今かかっている曲のカテゴリを先に見ると、別カテゴリの曲を 1 曲
  // 挟んだだけで以後ずっとそちらへ移ってしまい、この約束が破れる。
  // **渡された曲一覧（曲を選んだときのカテゴリ）が先**でなければならない。
  const songA1 = makeSong({ id: "a1", categoryId: "A" });
  const songA2 = makeSong({ id: "a2", categoryId: "A" });
  const songB1 = makeSong({ id: "b1", categoryId: "B" });
  useCatalog(songA1, songA2, songB1);

  const categoryA = [songA1, songA2];
  // 予約から鳴った B の曲のあとでも、進み先は A の一覧のまま。
  assert.equal(
    playlistFor(DIM_ID, LOC, PLAYLIST_SEQUENCE, categoryA, songB1),
    categoryA,
    "予約した曲のカテゴリへ移ってしまっている"
  );
});

await test("カテゴリが見つからなければ今までどおり単曲に倒す", () => {
  // パックを差し替えてカテゴリが消えた形。鳴らし続けるより止まるほうが説明できる。
  const block = setupBlock();
  const song = makeSong({ id: "s1", categoryId: "消えたカテゴリ" });
  useCatalog(song);
  setPlaylistMode(DIM_ID, LOC, PLAYLIST_SEQUENCE);

  requestJukeboxPlay(block, song);
  advanceTicks(201);

  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
});

await test("渡された曲一覧はカタログが無いときの倒し先として残る", () => {
  // カタログが差し込まれていない環境（ゲーム外から純関数だけを叩く形）。
  setCatalog(undefined);
  const fallback = [makeSong({ id: "s1" }), makeSong({ id: "s2" })];

  assert.equal(
    playlistFor(DIM_ID, LOC, PLAYLIST_SEQUENCE, fallback, fallback[0]),
    fallback
  );
});

await test("カテゴリの曲一覧は呼ばれるたびに引き直す", () => {
  // 曲を入れ替えた直後でも、次の曲から新しい並びが効く。
  const songA = makeSong({ id: "s1" });
  const songB = makeSong({ id: "s2" });
  useCatalog(songA);
  assert.deepEqual(playlistFor(DIM_ID, LOC, PLAYLIST_SEQUENCE, undefined, songA), [songA]);

  useCatalog(songA, songB);
  assert.deepEqual(playlistFor(DIM_ID, LOC, PLAYLIST_SEQUENCE, undefined, songA), [songA, songB]);
});

await test("連続再生を切っている台では曲一覧を引かない", () => {
  const songA = makeSong({ id: "s1" });
  useCatalog(songA);

  assert.equal(playlistFor(DIM_ID, LOC, "off", undefined, songA), undefined);
});

// --- 最近かけた曲 ---------------------------------------------------------------

group("最近かけた曲");

await test("台で人が鳴らすと履歴に入る", () => {
  const block = setupBlock();
  const player = addPlayer("p1", NEAR);
  const song = makeSong();
  useCatalog(song);

  requestJukeboxPlay(block, song, player);

  assert.deepEqual(getHistorySongIds(player), ["s1"]);
});

await test("個人BGM も履歴に入る", () => {
  const player = addPlayer("p1", NEAR);
  const song = makeSong();
  useCatalog(song);

  playSolo(player, song);

  assert.deepEqual(getHistorySongIds(player), ["s1"]);
});

await test("人が分からない経路（選曲装置・コマンドブロック）では記録しない", () => {
  // 誰の履歴か決まらないので、書かない。近くに居るだけの人の履歴を汚さない。
  const block = setupBlock();
  const bystander = addPlayer("p1", NEAR);
  const song = makeSong();
  useCatalog(song);

  requestJukeboxPlay(block, song); // player 無し

  assert.deepEqual(getHistorySongIds(bystander), []);
});

await test("連続再生で勝手に進んだ曲は履歴に入れない", () => {
  // 履歴は「その人がかけた曲」。自動で進んだぶんまで入れると、
  // 1 曲選んだだけでカテゴリの曲全部で埋まる。
  const block = setupBlock();
  const player = addPlayer("p1", NEAR);
  const songA = makeSong({ id: "s1" });
  const songB = makeSong({ id: "s2" });
  useCatalog(songA, songB);
  setPlaylistMode(DIM_ID, LOC, PLAYLIST_SEQUENCE);

  requestJukeboxPlay(block, songA, player);
  advanceTicks(201);

  assert.equal(getActiveSongId(DIM_ID, LOC), "s2", "次の曲へ進んでいない");
  assert.deepEqual(getHistorySongIds(player), ["s1"]);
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
