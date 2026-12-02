// ゲーム外テスト（追加機能ぶん・担当 C）。
//
// イントロ→ループ / 歌詞・字幕 / 鳴っている台の一覧 / 範囲の枠。
// `test.mjs` は 5,000 行の単一ファイルで全員が衝突するので、こちらは自己完結させてある
// （ヘルパは必要なぶんだけ写した）。
//
// 実行: node tools/harness/test_playback_extras.mjs

import assert from "node:assert/strict";
import {
  world,
  system,
  commandLog,
  particleLog,
  actionBarLog,
  advanceTicks,
  resetStub,
  nowMs,
  FakePlayer,
} from "./stubs/minecraft-server.mjs";

import {
  requestJukeboxPlay,
  playSolo,
  stopJukebox,
  onJukeboxRemoved,
  getActiveSongId,
  getActiveSoloSongId,
  resetPlaybackState,
  setCatalog,
  setWallClockForTesting,
  currentLyric,
  listActiveJukeboxes,
  stopAllJukeboxes,
  resolveRange,
} from "../../addon/BgmJukeboxBP/scripts/playback.js";
import {
  outlinePoints,
  showRange,
  resetRangeViewForTesting,
} from "../../addon/BgmJukeboxBP/scripts/rangeview.js";
import {
  BLOCK_ID,
  PHASE_INTRO,
  PHASE_MAIN,
  PLAYLIST_SEQUENCE,
  LYRIC_HOLD_SECONDS,
  RANGE_VIEW_PARTICLE,
  RANGE_VIEW_FALLBACK_PARTICLE,
  RANGE_VIEW_MAX_POINTS,
  RANGE_VIEW_RING_POINTS,
  RANGE_VIEW_TOTAL_TICKS,
  RANGE_VIEW_INTERVAL_TICKS,
} from "../../addon/BgmJukeboxBP/scripts/constants.js";
import {
  setLyricsEnabled,
  setProgressEnabled,
  setPlaylistMode,
  setSongGapSeconds,
  setSoloMode,
} from "../../addon/BgmJukeboxBP/scripts/settings.js";
import { getPlayCounts } from "../../addon/BgmJukeboxBP/scripts/memory.js";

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
  // パーティクルの切り替えはモジュール変数に残るので、毎回戻す
  // （残ると「一度だけ切り替える」の検証が前のテストの結果に左右される）。
  resetRangeViewForTesting();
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

function setupBlock(location = LOC) {
  const dimension = world.getDimension(DIM_ID);
  dimension.setBlockType(location, BLOCK_ID);
  return dimension.getBlock(location);
}

/**
 * カタログ（`catalog.js` の出力の形）を作る。
 *
 * **`buildCatalog` を通さずに曲オブジェクトを直に作る。** 再生側が要るのは
 * `songsById` だけなので、カタログの検証まで巻き込むとテストが 2 つの担当に跨ぐ。
 */
function useCatalog(...songs) {
  const catalog = {
    categories: [{ id: "c", displayName: "c", songs }],
    songsById: new Map(songs.map((s) => [s.id, s])),
    warnings: [],
    volumeStep: 10,
  };
  setCatalog(catalog);
  return catalog;
}

/** カタログが返す形の曲。段階ぶんのイベントは 100% だけ用意した素直なパック相当。 */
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

/** イントロを持つ曲。イベント名は契約 §2 のとおり `<base>.intro`。 */
function withIntro(song, introDurationSeconds = 2) {
  return {
    ...song,
    introSoundEvent: `${song.soundEvent}.intro`,
    introSoloSoundEvent: `${song.soundEvent}.solo.intro`,
    introVolumeEvents: { 100: `${song.soundEvent}.intro` },
    introSoloVolumeEvents: { 100: `${song.soundEvent}.solo.intro` },
    introDurationSeconds,
  };
}

function addPlayer(id, location = LOC) {
  return world.getDimension(DIM_ID).addPlayer(new FakePlayer(id), location);
}

function playsounds() {
  return commandLog.filter((e) => e.command.startsWith("playsound")).map((e) => e.command);
}

function stopsounds() {
  return commandLog.filter((e) => e.command.startsWith("stopsound")).map((e) => e.command);
}

/** そのサウンドイベントで鳴らしたコマンドの数（イベント名は完全一致で見る）。 */
function playCountOfEvent(event) {
  return playsounds().filter((c) => c.split(" ")[1] === event).length;
}

function barsFor(playerId) {
  return actionBarLog.filter((e) => e.playerId === playerId).map((e) => e.text);
}

function phaseOf(key = `${DIM_ID}|10|64|-3`) {
  const found = listActiveJukeboxes().find((e) => e.key === key);
  return found ? found.phase : undefined;
}

// --- イントロ→ループ -----------------------------------------------------------

group("イントロ→ループ (#5)");

await test("イントロを持つ曲はイントロのイベントで鳴り始める", () => {
  const block = setupBlock();
  const player = addPlayer("p1");
  const song = withIntro(makeSong());
  useCatalog(song);

  requestJukeboxPlay(block, song, player);

  assert.equal(playCountOfEvent("bgmjb.s1.intro"), 1, playsounds().join("\n"));
  assert.equal(playCountOfEvent("bgmjb.s1"), 0, "本体はまだ鳴らない");
  assert.equal(phaseOf(), PHASE_INTRO);
});

await test("イントロを持たない曲は今までどおり本体で鳴り始める", () => {
  const block = setupBlock();
  const player = addPlayer("p1");
  const song = makeSong();
  useCatalog(song);

  requestJukeboxPlay(block, song, player);

  assert.equal(playCountOfEvent("bgmjb.s1"), 1);
  assert.equal(phaseOf(), PHASE_MAIN);
});

await test("introDurationSeconds 経過で本体へ移り、イントロを止める", () => {
  const block = setupBlock();
  const player = addPlayer("p1");
  const song = withIntro(makeSong(), 2);
  useCatalog(song);

  requestJukeboxPlay(block, song, player);
  advanceTicks(45); // 2 秒 = 40 ティック

  assert.equal(playCountOfEvent("bgmjb.s1"), 1, "本体が鳴る");
  assert.equal(playCountOfEvent("bgmjb.s1.intro"), 1, "イントロは 1 度だけ");
  assert.equal(phaseOf(), PHASE_MAIN);
  assert.equal(getActiveSongId(DIM_ID, LOC), "s1", "曲は変わらない");
  // 🔴 止める名前がイントロのイベントでなければ、イントロが本体に重なって鳴り続ける。
  assert.ok(
    stopsounds().some((c) => c.includes("bgmjb.s1.intro")),
    stopsounds().join("\n")
  );
});

await test("イントロから本体へ移るときに再生回数は増えない", () => {
  const block = setupBlock();
  const player = addPlayer("p1");
  const song = withIntro(makeSong(), 2);
  useCatalog(song);

  requestJukeboxPlay(block, song, player);
  assert.equal(getPlayCounts().get("s1"), 1);
  advanceTicks(45);
  assert.equal(getPlayCounts().get("s1"), 1, "本体へ移っただけで数え直さない");
});

await test("イントロから本体へ移るときに連続再生は進まない", () => {
  const block = setupBlock();
  const player = addPlayer("p1");
  const songA = withIntro(makeSong({ id: "s1" }), 2);
  const songB = makeSong({ id: "s2" });
  useCatalog(songA, songB);
  setPlaylistMode(DIM_ID, LOC, PLAYLIST_SEQUENCE);

  requestJukeboxPlay(block, songA, player, [songA, songB]);
  advanceTicks(45);

  assert.equal(getActiveSongId(DIM_ID, LOC), "s1", "次の曲へ進んでしまっている");
  assert.equal(playCountOfEvent("bgmjb.s2"), 0);
});

await test("イントロ中に壊すとイントロのイベント名で止まる", () => {
  const block = setupBlock();
  const player = addPlayer("p1");
  const song = withIntro(makeSong(), 5);
  useCatalog(song);

  requestJukeboxPlay(block, song, player);
  advanceTicks(20); // イントロの途中
  assert.equal(phaseOf(), PHASE_INTRO);

  commandLog.length = 0;
  onJukeboxRemoved(world.getDimension(DIM_ID), LOC);

  const stops = stopsounds();
  assert.ok(stops.length > 0, "止めるコマンドが出ていない");
  assert.ok(
    stops.every((c) => c.includes("bgmjb.s1.intro")),
    `本体の名前で止めている: ${stops.join("\n")}`
  );
  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
});

await test("ループの掛け直しではイントロが鳴らない", () => {
  const block = setupBlock();
  const player = addPlayer("p1");
  const song = withIntro(makeSong({ loop: true, durationSeconds: 3 }), 2);
  useCatalog(song);

  requestJukeboxPlay(block, song, player);
  advanceTicks(45); // イントロ（2 秒）が終わって本体へ
  advanceTicks(80); // 本体（3 秒）が終わってループの掛け直し

  assert.equal(playCountOfEvent("bgmjb.s1.intro"), 1, "ループでイントロが鳴り直している");
  assert.ok(playCountOfEvent("bgmjb.s1") >= 2, "本体が掛け直されていない");
  assert.equal(phaseOf(), PHASE_MAIN);
});

await test("連続再生で別の曲へ進んだら、その曲のイントロから鳴る", () => {
  const block = setupBlock();
  const player = addPlayer("p1");
  const songA = withIntro(makeSong({ id: "s1", durationSeconds: 3 }), 2);
  const songB = withIntro(makeSong({ id: "s2", durationSeconds: 30 }), 2);
  useCatalog(songA, songB);
  setPlaylistMode(DIM_ID, LOC, PLAYLIST_SEQUENCE);

  requestJukeboxPlay(block, songA, player, [songA, songB]);
  advanceTicks(45); // s1 のイントロが終わって本体へ
  advanceTicks(80); // s1 の本体が終わって s2 へ

  // **2 曲目以降だけイントロが消えるのでは、イントロを付けた意味が無い。**
  // 飛ばすのは「同じ曲が続くとき（＝ループの掛け直し）」だけ。
  assert.equal(getActiveSongId(DIM_ID, LOC), "s2", "次の曲へ進んでいない");
  assert.equal(playCountOfEvent("bgmjb.s2.intro"), 1, "2 曲目のイントロが飛ばされた");
  assert.equal(phaseOf(), PHASE_INTRO);
});

await test("同じ曲を選び直すとイントロから鳴る", () => {
  const block = setupBlock();
  const player = addPlayer("p1");
  const song = withIntro(makeSong({ durationSeconds: 30 }), 2);
  useCatalog(song);

  requestJukeboxPlay(block, song, player);
  advanceTicks(45); // 本体まで進む
  requestJukeboxPlay(block, song, player); // 同じ曲をもう一度選ぶ

  assert.equal(playCountOfEvent("bgmjb.s1.intro"), 2, "イントロから鳴っていない");
  assert.equal(phaseOf(), PHASE_INTRO);
});

await test("ループ OFF の曲はイントロ→本体→終わり", () => {
  const block = setupBlock();
  const player = addPlayer("p1");
  const song = withIntro(makeSong({ loop: false, durationSeconds: 3 }), 2);
  useCatalog(song);

  requestJukeboxPlay(block, song, player);
  advanceTicks(45);
  assert.equal(phaseOf(), PHASE_MAIN);
  advanceTicks(80);
  assert.equal(getActiveSongId(DIM_ID, LOC), undefined, "曲が終わったら畳む");
});

await test("個人BGM（playsound 方式）もイントロ→本体で鳴る", () => {
  const player = addPlayer("solo1");
  const song = withIntro(makeSong({ durationSeconds: 10 }), 2);
  useCatalog(song);

  playSolo(player, song);
  assert.equal(playCountOfEvent("bgmjb.s1.solo.intro"), 1, playsounds().join("\n"));

  advanceTicks(45);
  assert.equal(playCountOfEvent("bgmjb.s1.solo"), 1, "本体へ移らない");
  assert.equal(getActiveSoloSongId("solo1"), "s1");
  assert.equal(getPlayCounts().get("s1"), 1, "本体へ移るだけで数え直さない");
});

await test("個人BGM が /music 方式ならイントロを無視して警告する", () => {
  const player = addPlayer("solo2");
  const song = withIntro(makeSong(), 2);
  useCatalog(song);
  setSoloMode(player, "music");

  const warnings = [];
  const original = console.warn;
  console.warn = (message) => warnings.push(String(message));
  try {
    playSolo(player, song);
  } finally {
    console.warn = original;
  }

  const musicCommands = commandLog.filter((e) => e.command.startsWith("music play"));
  assert.equal(musicCommands.length, 1);
  assert.ok(!musicCommands[0].command.includes(".intro"), musicCommands[0].command);
  assert.ok(
    warnings.some((w) => w.includes("イントロ")),
    warnings.join("\n")
  );
});

// --- 歌詞・字幕 ---------------------------------------------------------------

group("歌詞・字幕 (#6)");

const LYRICS = [
  { at: 0.5, text: "いちぎょうめ" },
  { at: 4.25, text: "にぎょうめ" },
];

await test("currentLyric は行の時刻から LYRIC_HOLD_SECONDS のあいだ返す", () => {
  assert.equal(currentLyric(LYRICS, 0), undefined, "1 行目の直前");
  assert.equal(currentLyric(LYRICS, 0.49), undefined);
  assert.equal(currentLyric(LYRICS, 0.5), "いちぎょうめ", "時刻ちょうど");
  assert.equal(currentLyric(LYRICS, 4.24), "いちぎょうめ", "次の行の直前");
  assert.equal(currentLyric(LYRICS, 4.25), "にぎょうめ", "次の行に切り替わる");
  assert.equal(
    currentLyric(LYRICS, 4.25 + LYRIC_HOLD_SECONDS - 0.01),
    "にぎょうめ",
    "最後の行は保持時間まで残る"
  );
  assert.equal(
    currentLyric(LYRICS, 4.25 + LYRIC_HOLD_SECONDS),
    undefined,
    "保持時間を過ぎたら消える"
  );
});

await test("currentLyric は歌詞なし・おかしな経過秒でも落ちない", () => {
  assert.equal(currentLyric([], 1), undefined);
  assert.equal(currentLyric(undefined, 1), undefined);
  assert.equal(currentLyric(LYRICS, undefined), undefined);
  assert.equal(currentLyric(LYRICS, NaN), undefined);
  assert.equal(currentLyric(LYRICS, -3), undefined);
});

await test("次の行が保持時間より前なら、前の行は延びずに切り替わる", () => {
  const dense = [
    { at: 0, text: "あ" },
    { at: 1, text: "い" },
    { at: 2, text: "う" },
  ];
  assert.equal(currentLyric(dense, 0.9), "あ");
  assert.equal(currentLyric(dense, 1.0), "い");
  assert.equal(currentLyric(dense, 2.5), "う");
});

await test("歌詞は入れている人にだけ出る", () => {
  const block = setupBlock();
  const withLyrics = addPlayer("lyr");
  const without = addPlayer("plain");
  setLyricsEnabled(withLyrics, true);
  const song = makeSong({ durationSeconds: 30, lyrics: LYRICS });
  useCatalog(song);

  requestJukeboxPlay(block, song, withLyrics);
  advanceTicks(20); // 1 秒後の巡回

  assert.deepEqual(barsFor("lyr"), ["いちぎょうめ"]);
  assert.deepEqual(barsFor("plain"), [], "入れていない人には出さない");
});

await test("歌詞の行が無い時間は、バーを入れている人にはバーが出る", () => {
  const block = setupBlock();
  const player = addPlayer("both");
  setLyricsEnabled(player, true);
  setProgressEnabled(player, true);
  const song = makeSong({ durationSeconds: 30, lyrics: [{ at: 0.5, text: "いちぎょうめ" }] });
  useCatalog(song);

  requestJukeboxPlay(block, song, player);
  advanceTicks(20);
  assert.equal(barsFor("both").at(-1), "いちぎょうめ", "歌詞が優先");

  // 保持時間を過ぎると行が無くなる（0.5 + 5 = 5.5 秒）。
  advanceTicks(100);
  const last = barsFor("both").at(-1);
  assert.ok(last && last.includes("["), `バーに戻っていない: ${last}`);
});

await test("イントロ中は歌詞を出さない", () => {
  const block = setupBlock();
  const player = addPlayer("lyr");
  setLyricsEnabled(player, true);
  setProgressEnabled(player, true);
  const song = withIntro(makeSong({ durationSeconds: 30, lyrics: LYRICS }), 5);
  useCatalog(song);

  requestJukeboxPlay(block, song, player);
  advanceTicks(20); // イントロの途中
  assert.equal(phaseOf(), PHASE_INTRO);

  const bars = barsFor("lyr");
  assert.ok(bars.length > 0, "バーは出る");
  assert.ok(
    bars.every((text) => !text.includes("いちぎょうめ")),
    bars.join(" / ")
  );
});

await test("歌詞の無い曲では今までどおりバーだけ", () => {
  const block = setupBlock();
  const player = addPlayer("both");
  setLyricsEnabled(player, true);
  setProgressEnabled(player, true);
  const song = makeSong({ durationSeconds: 30 });
  useCatalog(song);

  requestJukeboxPlay(block, song, player);
  advanceTicks(20);

  const last = barsFor("both").at(-1);
  assert.ok(last && last.includes("[") && last.includes("曲s1"), last);
});

// --- 鳴っている台の一覧・全部止める -------------------------------------------------

group("鳴っている台の一覧 (#3)");

await test("1 台も鳴っていなければ空・止めた数は 0", () => {
  assert.deepEqual(listActiveJukeboxes(), []);
  assert.equal(stopAllJukeboxes(), 0);
});

await test("鳴っている台が座標つきで並ぶ", () => {
  const other = { x: -20, y: 70, z: 5 };
  const blockA = setupBlock();
  const blockB = setupBlock(other);
  const player = addPlayer("p1");
  const songA = makeSong({ id: "s1", durationSeconds: 30 });
  const songB = makeSong({ id: "s2", durationSeconds: 30 });
  useCatalog(songA, songB);

  requestJukeboxPlay(blockA, songA, player);
  requestJukeboxPlay(blockB, songB, player);

  const list = listActiveJukeboxes();
  assert.equal(list.length, 2);
  const first = list.find((e) => e.songId === "s1");
  assert.equal(first.dimensionId, DIM_ID);
  assert.deepEqual(first.location, { x: 10, y: 64, z: -3 });
  assert.equal(first.phase, PHASE_MAIN);
  assert.equal(first.area, false);
  assert.equal(first.listenerCount, 1, "聞いている人数");
  assert.ok(list.some((e) => e.songId === "s2"));
});

await test("曲間の間で待っている台も一覧に出る", () => {
  const block = setupBlock();
  const player = addPlayer("p1");
  const song = makeSong({ loop: true, durationSeconds: 1 });
  useCatalog(song);
  setSongGapSeconds(DIM_ID, LOC, 5);

  requestJukeboxPlay(block, song, player);
  advanceTicks(25); // 曲が終わって「間」に入る

  const list = listActiveJukeboxes();
  assert.equal(list.length, 1, "間のあいだに一覧から消えている");
  assert.equal(list[0].songId, "s1", "次に鳴る曲が入っている");
  assert.equal(stopAllJukeboxes(), 1, "待っている台も止める対象");
  assert.deepEqual(listActiveJukeboxes(), []);
});

await test("stopAllJukeboxes は全部止めて数を返す", () => {
  const other = { x: -20, y: 70, z: 5 };
  const blockA = setupBlock();
  const blockB = setupBlock(other);
  const player = addPlayer("p1");
  const song = makeSong({ durationSeconds: 30 });
  useCatalog(song);

  requestJukeboxPlay(blockA, song, player);
  requestJukeboxPlay(blockB, song, player);
  commandLog.length = 0;

  assert.equal(stopAllJukeboxes(), 2);
  assert.deepEqual(listActiveJukeboxes(), []);
  assert.ok(stopsounds().length >= 2, stopsounds().join("\n"));
});

await test("stopJukebox を書き分けていない（1 台だけ止めても同じ形）", () => {
  const block = setupBlock();
  const player = addPlayer("p1");
  const song = makeSong({ durationSeconds: 30 });
  useCatalog(song);

  requestJukeboxPlay(block, song, player);
  commandLog.length = 0;
  stopJukebox(world.getDimension(DIM_ID), LOC);
  const single = stopsounds();

  advanceTicks(21); // 連打よけ（同じ人からの 1 秒未満の再要求）を越える
  requestJukeboxPlay(block, song, player);
  assert.equal(listActiveJukeboxes().length, 1, "鳴らし直せていない");
  commandLog.length = 0;
  stopAllJukeboxes();
  assert.deepEqual(stopsounds(), single);
});

// --- 範囲の枠 -----------------------------------------------------------------

group("範囲をパーティクルで見せる (#4)");

const CENTER = { x: 10.5, y: 64.5, z: -2.5 };

await test("球は輪 3 枚ぶんの点を、半径のところに返す", () => {
  const points = outlinePoints({ kind: "sphere", radius: 16 }, CENTER);
  assert.equal(points.length, RANGE_VIEW_RING_POINTS * 3);
  for (const point of points) {
    const distance = Math.sqrt(
      Math.pow(point.x - CENTER.x, 2) +
        Math.pow(point.y - CENTER.y, 2) +
        Math.pow(point.z - CENTER.z, 2)
    );
    assert.ok(Math.abs(distance - 16) < 0.001, `半径から外れている: ${distance}`);
  }
  // 水平の輪が 1 枚あること（高さが中心と同じ点がある）。
  assert.ok(points.some((p) => Math.abs(p.y - CENTER.y) < 0.001));
  // 縦の輪があること（高さが違う点がある）。
  assert.ok(points.some((p) => Math.abs(p.y - CENTER.y) > 1));
});

await test("箱は 12 辺の点を箱の中に返す（角を含む）", () => {
  const range = {
    kind: "box",
    min: { x: 0, y: 60, z: 0 },
    max: { x: 8, y: 66, z: 4 },
  };
  const points = outlinePoints(range, CENTER);
  assert.ok(points.length > 0);
  for (const point of points) {
    assert.ok(point.x >= range.min.x - 0.001 && point.x <= range.max.x + 0.001);
    assert.ok(point.y >= range.min.y - 0.001 && point.y <= range.max.y + 0.001);
    assert.ok(point.z >= range.min.z - 0.001 && point.z <= range.max.z + 0.001);
  }
  const corner = (x, y, z) =>
    points.some((p) => p.x === x && p.y === y && p.z === z);
  assert.ok(corner(0, 60, 0), "最小の角");
  assert.ok(corner(8, 66, 4), "最大の角");
});

await test("箱は `{box:{min,max}}` の形でも読める", () => {
  const nested = outlinePoints(
    { kind: "box", box: { min: { x: 0, y: 0, z: 0 }, max: { x: 4, y: 4, z: 4 } } },
    CENTER
  );
  const flat = outlinePoints(
    { kind: "box", min: { x: 0, y: 0, z: 0 }, max: { x: 4, y: 4, z: 4 } },
    CENTER
  );
  assert.deepEqual(nested, flat);
});

await test("大きい範囲は上限まで間引く", () => {
  const points = outlinePoints(
    { kind: "box", min: { x: -64, y: 0, z: -64 }, max: { x: 64, y: 40, z: 64 } },
    CENTER
  );
  assert.ok(points.length > 0);
  assert.ok(points.length <= RANGE_VIEW_MAX_POINTS, `${points.length} 点`);
});

await test("全体放送・壊れた範囲では点を返さない", () => {
  assert.deepEqual(outlinePoints({ kind: "world", radius: 64 }, CENTER), []);
  assert.deepEqual(outlinePoints(undefined, CENTER), []);
  assert.deepEqual(outlinePoints({ kind: "sphere", radius: 0 }, CENTER), []);
  assert.deepEqual(outlinePoints({ kind: "sphere", radius: 16 }, undefined), []);
});

await test("showRange は枠をパーティクルで出し、やがて終わる", () => {
  const dimension = world.getDimension(DIM_ID);
  showRange(dimension, LOC, { kind: "sphere", radius: 16 });

  const firstDraw = particleLog.length;
  assert.ok(firstDraw > 0, "その場で 1 枚描かない");
  assert.ok(particleLog.every((e) => e.id === RANGE_VIEW_PARTICLE));

  advanceTicks(RANGE_VIEW_INTERVAL_TICKS + 1);
  assert.ok(particleLog.length > firstDraw, "描き直していない");

  advanceTicks(RANGE_VIEW_TOTAL_TICKS * 3);
  const afterEnd = particleLog.length;
  advanceTicks(RANGE_VIEW_TOTAL_TICKS);
  assert.equal(particleLog.length, afterEnd, "いつまでも出続けている");
});

await test("枠は台の位置ではなくブロックの中心から描く", () => {
  const dimension = world.getDimension(DIM_ID);
  showRange(dimension, LOC, { kind: "sphere", radius: 16 });
  const horizontal = particleLog.filter((e) => Math.abs(e.location.y - 64.5) < 0.001);
  assert.ok(horizontal.length > 0, particleLog.slice(0, 3).map((e) => e.location.y).join(","));
});

await test("パーティクルが出せない環境では黙って何もしない", () => {
  const dimension = world.getDimension(DIM_ID);
  dimension.breakParticles(true);
  showRange(dimension, LOC, { kind: "sphere", radius: 16 });
  assert.deepEqual(particleLog, []);

  // spawnParticle そのものが無い版。
  showRange({ id: DIM_ID }, LOC, { kind: "sphere", radius: 16 });
  assert.deepEqual(particleLog, []);
});

await test("投げられたら一度だけ音符に切り替えて、以後そちらを使う", () => {
  const dimension = world.getDimension(DIM_ID);
  const original = dimension.spawnParticle.bind(dimension);
  let thrown = 0;
  dimension.spawnParticle = (id, location) => {
    if (id === RANGE_VIEW_PARTICLE) {
      thrown += 1;
      throw new Error("particle unavailable");
    }
    original(id, location);
  };

  const warnings = [];
  const originalWarn = console.warn;
  console.warn = (message) => warnings.push(String(message));
  try {
    showRange(dimension, LOC, { kind: "sphere", radius: 16 });
    const afterFirst = particleLog.length;
    assert.ok(afterFirst > 0, "切り替えたのに描けていない");
    assert.ok(particleLog.every((e) => e.id === RANGE_VIEW_FALLBACK_PARTICLE));
    assert.equal(thrown, 1, "毎回試している");

    advanceTicks(RANGE_VIEW_INTERVAL_TICKS + 1);
    assert.ok(particleLog.length > afterFirst);
    assert.equal(thrown, 1, "2 枚目でまた元の識別子を試している");
  } finally {
    console.warn = originalWarn;
    dimension.spawnParticle = original;
  }
  assert.equal(warnings.length, 1, "切り替えを黙って済ませている／何度も言っている");
});

await test("resolveRange の結果をそのまま渡せる（循環 import なし）", () => {
  setupBlock();
  const dimension = world.getDimension(DIM_ID);
  const range = resolveRange(dimension, LOC);
  assert.equal(range.kind, "sphere");
  showRange(dimension, LOC, range);
  assert.ok(particleLog.length > 0);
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
