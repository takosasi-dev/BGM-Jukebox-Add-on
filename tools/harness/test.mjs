// ゲーム外テストハーネス。
// BP の実スクリプトを @minecraft スタブ越しにそのまま読み込み、
// 仕様書 9 章の受け入れ基準（AC-1〜AC-16）と 10 章のチェック項目を検証する。
//
// 実行: node tools/harness/test.mjs

import assert from "node:assert/strict";
import {
  world,
  system,
  commandLog,
  particleLog,
  actionBarLog,
  fakeEntities,
  advanceTicks,
  settle,
  resetStub,
  pendingTimerCount,
  nowMs,
} from "./stubs/minecraft-server.mjs";
import {
  formLog,
  setFormResponder,
  resetForms,
  FormCancelationReason,
  breakModalSliders,
  restoreModalSliders,
} from "./stubs/minecraft-server-ui.mjs";
import { FakePlayer, FakeItemStack } from "./stubs/minecraft-server.mjs";

import { buildCatalog, MAX_SONGS_PER_CATEGORY, MAX_CATEGORIES } from "../../addon/BgmJukeboxBP/scripts/catalog.js";
import {
  buildPlaySoundCommand,
  buildStopSoundCommand,
  buildMusicPlayCommand,
  buildMusicStopCommand,
  formatNumber,
  requestJukeboxPlay,
  playSolo,
  stopAll,
  onJukeboxRemoved,
  getActiveSongId,
  getActiveSoloSongId,
  resetPlaybackState,
  resolveVolumeEvent,
  setWallClockForTesting,
  pickNextSong,
  onPlayerLeft,
} from "../../addon/BgmJukeboxBP/scripts/playback.js";
import * as stopJukeboxModule from "../../addon/BgmJukeboxBP/scripts/playback.js";
import {
  buildMainMenuButtons,
  buildRemoteMenuButtons,
  findSongs,
  openMainMenu,
  openRemoteMenu,
  openSpeakerMenu,
  buildBulkFields,
  readBulkValues,
} from "../../addon/BgmJukeboxBP/scripts/ui.js";
import * as playbackModule from "../../addon/BgmJukeboxBP/scripts/playback.js";
import {
  BLOCK_ID,
  ITEM_REMOTE_ID,
  ITEM_DISC_ID,
  BLOCK_SPEAKER_ID,
  JUKEBOX_BLOCK_KEY_PREFIXES,
  MAX_PLAYLIST_LENGTH,
  MAX_QUEUE_LENGTH,
  MAX_FAVORITES,
  VOTE_WINDOW_TICKS,
  BLOCK_AREA_ID,
  BLOCK_BROADCAST_ID,
  BLOCK_JINGLE_ID,
  ENTITY_LABEL_ID,
  DP_AREA_LINK_PREFIX,
  DP_BROADCAST_LINK_PREFIX,
  CONDITION_COMBAT,
  CONDITION_UNDERGROUND,
  CONDITION_RAIN,
  CONDITION_NIGHT,
  CONDITION_DAY,
  CONDITION_KEYS,
  SOLO_CONDITION_KEYS,
  MONSTER_FAMILY,
} from "../../addon/BgmJukeboxBP/scripts/constants.js";
import { CATALOG, SOUND_EVENTS } from "../../addon/BgmJukeboxBP/scripts/data/catalog_data.js";
import * as favoritesModule from "../../addon/BgmJukeboxBP/scripts/favorites.js";
import * as votingModule from "../../addon/BgmJukeboxBP/scripts/voting.js";

// ループの再生し直しは実時刻を基準にするので、ハーネスの模擬時計に差し替える。
setWallClockForTesting(nowMs);

// --- 最小テストランナー -------------------------------------------------------

const results = [];
let currentGroup = "";

function group(name) {
  currentGroup = name;
}

/**
 * main.js の巡回が覚えている「直前の状態」を捨てる後始末。
 *
 * main.js は動的 import なので、ここまでのテストでは未読み込み。読み込んだ時点で
 * 差し替える（動的プロパティと違って `resetStub()` では消えないため、放っておくと
 * 前のテストの状態が次のテストの「初回観測」を初回でなくしてしまう）。
 */
let resetMainPollState = () => {};

async function test(name, fn) {
  resetStub();
  resetForms();
  resetPlaybackState();
  votingModule.resetVotingState();
  resetMainPollState();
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

function makeCatalog(categories, soundEvents) {
  return buildCatalog({ categories }, soundEvents);
}

function song(overrides = {}) {
  return {
    id: "s1",
    display_name: "曲1",
    sound_event: "bgmjb.s1",
    duration_seconds: 10,
    loop: false,
    volume: 1.0,
    ...overrides,
  };
}

function playSoundCommands() {
  return commandLog.filter((e) => e.command.startsWith("playsound"));
}

/** 指定した順にボタンを押すレスポンダ。ラベルの部分一致でも指定できる。 */
function pressSequence(selections) {
  let index = 0;
  setFormResponder((form) => {
    if (index >= selections.length) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    const target = selections[index++];
    const selection =
      typeof target === "number"
        ? target
        : form.buttons.findIndex((b) => b.label.includes(target));
    assert.ok(selection >= 0, `ボタンが見つかりません: ${target} / ${form.buttons.map((b) => b.label)}`);
    return { canceled: false, selection };
  });
}

// --- カタログ検証 -------------------------------------------------------------

group("カタログ検証 (5.1 / 7-2)");

await test("曲0件・カテゴリ0件でもクラッシュしない", () => {
  const catalog = makeCatalog([], []);
  assert.equal(catalog.categories.length, 0);
  assert.equal(catalog.songsById.size, 0);
});

await test("categories が無いデータでも空カタログとして扱う", () => {
  const catalog = buildCatalog({}, []);
  assert.equal(catalog.categories.length, 0);
  assert.ok(catalog.warnings.length > 0);
});

await test("20カテゴリ x 50曲の上限データを読み込める", () => {
  const events = [];
  const categories = [];
  for (let c = 0; c < MAX_CATEGORIES; c++) {
    const songs = [];
    for (let s = 0; s < MAX_SONGS_PER_CATEGORY; s++) {
      const event = `bgmjb.c${c}_s${s}`;
      events.push(event);
      songs.push(song({ id: `c${c}_s${s}`, sound_event: event }));
    }
    categories.push({ id: `c${c}`, display_name: `カテゴリ${c}`, songs });
  }
  const catalog = makeCatalog(categories, events);
  assert.equal(catalog.categories.length, MAX_CATEGORIES);
  assert.equal(catalog.songsById.size, MAX_CATEGORIES * MAX_SONGS_PER_CATEGORY);
  assert.deepEqual(catalog.warnings, []);
});

await test("上限を超えた分は切り捨てて警告する", () => {
  const events = [];
  const songs = [];
  for (let s = 0; s < MAX_SONGS_PER_CATEGORY + 3; s++) {
    const event = `bgmjb.s${s}`;
    events.push(event);
    songs.push(song({ id: `s${s}`, sound_event: event }));
  }
  const catalog = makeCatalog([{ id: "c", display_name: "c", songs }], events);
  assert.equal(catalog.categories[0].songs.length, MAX_SONGS_PER_CATEGORY);
  assert.ok(catalog.warnings.some((w) => w.includes("上限")));
});

await test("未定義の sound_event を参照する曲は警告して除外する (7-2)", () => {
  const catalog = makeCatalog(
    [{ id: "c", display_name: "c", songs: [song({ id: "ok" }), song({ id: "ng", sound_event: "bgmjb.missing" })] }],
    ["bgmjb.s1"]
  );
  assert.equal(catalog.categories[0].songs.length, 1);
  assert.equal(catalog.categories[0].songs[0].id, "ok");
  assert.ok(catalog.warnings.some((w) => w.includes("bgmjb.missing")));
});

await test("duration_seconds が0以下の曲は警告して除外する", () => {
  for (const bad of [0, -5, undefined, "10"]) {
    const catalog = makeCatalog(
      [{ id: "c", display_name: "c", songs: [song({ duration_seconds: bad })] }],
      ["bgmjb.s1"]
    );
    assert.equal(catalog.categories.length, 0, `duration=${bad}`);
    assert.ok(catalog.warnings.some((w) => w.includes("duration_seconds")));
  }
});

await test("volume が 0.0〜1.0 の範囲外の曲は警告して除外する", () => {
  for (const bad of [-0.1, 1.5]) {
    const catalog = makeCatalog(
      [{ id: "c", display_name: "c", songs: [song({ volume: bad })] }],
      ["bgmjb.s1"]
    );
    assert.equal(catalog.categories.length, 0, `volume=${bad}`);
    assert.ok(catalog.warnings.some((w) => w.includes("volume")));
  }
});

await test("volume 省略時は 1.0 になる", () => {
  const raw = song();
  delete raw.volume;
  const catalog = makeCatalog([{ id: "c", display_name: "c", songs: [raw] }], ["bgmjb.s1"]);
  assert.equal(catalog.categories[0].songs[0].volume, 1.0);
});

await test("id が重複する曲・カテゴリは除外する", () => {
  const catalog = makeCatalog(
    [
      { id: "c", display_name: "c1", songs: [song({ id: "dup" })] },
      { id: "c", display_name: "c2", songs: [song({ id: "other", sound_event: "bgmjb.s2" })] },
    ],
    ["bgmjb.s1", "bgmjb.s2"]
  );
  assert.equal(catalog.categories.length, 1);
  assert.ok(catalog.warnings.some((w) => w.includes("重複")));
});

await test("有効な曲が0のカテゴリはメニューに出さない (FR-9)", () => {
  const catalog = makeCatalog(
    [
      { id: "empty", display_name: "空", songs: [] },
      { id: "broken", display_name: "壊れ", songs: [song({ id: "x", sound_event: "bgmjb.missing" })] },
      { id: "ok", display_name: "OK", songs: [song()] },
    ],
    ["bgmjb.s1"]
  );
  assert.deepEqual(catalog.categories.map((c) => c.id), ["ok"]);
});

await test("カテゴリと曲は JSON の定義順を保つ (FR-2 / FR-3)", () => {
  const catalog = makeCatalog(
    [
      { id: "b", display_name: "B", songs: [song({ id: "b1" }), song({ id: "b2", sound_event: "bgmjb.s2" })] },
      { id: "a", display_name: "A", songs: [song({ id: "a1", sound_event: "bgmjb.s3" })] },
    ],
    ["bgmjb.s1", "bgmjb.s2", "bgmjb.s3"]
  );
  assert.deepEqual(catalog.categories.map((c) => c.id), ["b", "a"]);
  assert.deepEqual(catalog.categories[0].songs.map((s) => s.id), ["b1", "b2"]);
});

await test("同梱のサンプルカタログが警告なしで読める", () => {
  const catalog = buildCatalog(CATALOG, SOUND_EVENTS);
  assert.deepEqual(catalog.warnings, []);
  assert.ok(catalog.categories.length > 0);
});

// --- コマンド組み立て ---------------------------------------------------------

group("コマンド組み立て (FR-4 / FR-6)");

await test("数値整形は整数でも小数1桁を残す", () => {
  assert.equal(formatNumber(2), "2.0");
  assert.equal(formatNumber(0.5), "0.5");
  assert.equal(formatNumber(0.75), "0.75");
});

await test("AC-3: playsound の対象は半径16ブロック以内に限定される", () => {
  const command = buildPlaySoundCommand("bgmjb.s1", LOC, 1.0);
  assert.match(command, /@a\[x=10\.5,y=64\.5,z=-2\.5,r=16\]/);
  assert.match(command, /^playsound bgmjb\.s1 /);
  assert.match(command, / 10\.5 64\.5 -2\.5 /);
});

await test("AC-11: playsound の音量引数に曲データの volume が渡る", () => {
  assert.match(buildPlaySoundCommand("bgmjb.s1", LOC, 0.5), / 0\.5 1\.0 0\.0$/);
  assert.match(buildPlaySoundCommand("bgmjb.s1", LOC, 1.0), / 1\.0 1\.0 0\.0$/);
});

await test("AC-10: loop 曲の /music play は repeatMode に loop を渡す", () => {
  assert.equal(buildMusicPlayCommand("bgmjb.s1", 1.0, true), "music play bgmjb.s1 1.0 2.0 loop");
  assert.equal(
    buildMusicPlayCommand("bgmjb.s1", 1.0, false),
    "music play bgmjb.s1 1.0 2.0 play_once"
  );
});

await test("AC-12: /music の再生・停止に fadeSeconds 2.0 が渡る", () => {
  assert.match(buildMusicPlayCommand("bgmjb.s1", 0.5, false), / 2\.0 /);
  assert.equal(buildMusicStopCommand(), "music stop 2.0");
});

await test("stopsound の対象範囲は再生時と同じ", () => {
  assert.equal(buildStopSoundCommand("bgmjb.s1", LOC), "stopsound @a[x=10.5,y=64.5,z=-2.5,r=16] bgmjb.s1");
});

// --- 再生 --------------------------------------------------------------------

group("ジュークボックス型の再生 (FR-4 / FR-7 / FR-11)");

const oneSong = () =>
  makeCatalog([{ id: "c", display_name: "カテゴリ", songs: [song()] }], ["bgmjb.s1"]).categories[0]
    .songs[0];

const loopSong = () =>
  makeCatalog(
    [{ id: "c", display_name: "カテゴリ", songs: [song({ id: "loop1", loop: true, duration_seconds: 3 })] }],
    ["bgmjb.s1"]
  ).categories[0].songs[0];

await test("再生要求で playsound が1回実行される", () => {
  const block = setupBlock();
  const result = requestJukeboxPlay(block, oneSong());
  assert.equal(result.played, true);
  assert.equal(playSoundCommands().length, 1);
});

await test("AC-5: loop 曲は duration_seconds 経過後に自動で再生し直す", () => {
  const block = setupBlock();
  requestJukeboxPlay(block, loopSong());
  assert.equal(playSoundCommands().length, 1);
  advanceTicks(59);
  assert.equal(playSoundCommands().length, 1, "3秒前に鳴り直してはいけない");
  advanceTicks(1);
  assert.equal(playSoundCommands().length, 2);
  advanceTicks(60);
  assert.equal(playSoundCommands().length, 3);
});

await test("loop=false の曲は鳴り終わると見張りも状態も畳まれる", () => {
  const block = setupBlock();
  requestJukeboxPlay(block, oneSong()); // 10 秒の曲
  assert.equal(pendingTimerCount(), 1, "鳴っているあいだは見張っている");
  advanceTicks(400);
  assert.equal(playSoundCommands().length, 1, "ループしないので鳴り直さない");
  assert.equal(pendingTimerCount(), 0);
  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
});

await test("AC-6 / 7-3: ブロック破壊でループが止まり、鳴っている音も止まる", () => {
  const block = setupBlock();
  const dimension = block.dimension;
  requestJukeboxPlay(block, loopSong());
  commandLog.length = 0;

  dimension.removeBlock(LOC);
  onJukeboxRemoved(dimension, LOC);

  assert.equal(pendingTimerCount(), 0, "ループタイマーが止まること");
  assert.deepEqual(
    commandLog.map((e) => e.command),
    ["stopsound @a[x=10.5,y=64.5,z=-2.5,r=16] bgmjb.s1"],
    "鳴っている音も止めること"
  );
  advanceTicks(200);
  assert.equal(playSoundCommands().length, 0);
  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
});

await test("ループしない曲の再生中に壊しても、その場で音が止まる", () => {
  const block = setupBlock();
  const dimension = block.dimension;
  requestJukeboxPlay(block, oneSong());
  commandLog.length = 0;

  dimension.removeBlock(LOC);
  onJukeboxRemoved(dimension, LOC);

  assert.ok(
    commandLog.some((e) => e.command.startsWith("stopsound")),
    "loop でなくても止めること"
  );
});

await test("/setblock で消された場合も1秒以内に音が止まる", () => {
  const block = setupBlock();
  const dimension = block.dimension;
  requestJukeboxPlay(block, oneSong()); // 10 秒の曲・ループなし
  commandLog.length = 0;

  dimension.removeBlock(LOC); // 破壊イベントは飛ばない
  advanceTicks(20); // 見張りの間隔

  assert.ok(
    commandLog.some((e) => e.command.startsWith("stopsound")),
    "イベントが無くても見張りが気づいて止めること"
  );
  assert.equal(pendingTimerCount(), 0);
  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
});

await test("破壊イベントを取りこぼしてもループは止まる", () => {
  const block = setupBlock();
  const dimension = block.dimension;
  requestJukeboxPlay(block, loopSong());
  dimension.removeBlock(LOC); // イベントを発火させずに消す
  advanceTicks(60);
  assert.equal(playSoundCommands().length, 1);
  assert.equal(pendingTimerCount(), 0);
});

await test("破壊しても個人BGMは止まらない（プレイヤーに付いていく仕様）", () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  playSolo(player, oneSong());
  commandLog.length = 0;

  block.dimension.removeBlock(LOC);
  onJukeboxRemoved(block.dimension, LOC);

  assert.equal(
    commandLog.filter((e) => e.command.startsWith("music stop")).length,
    0,
    "個人BGM は探索中に流し続ける用途なので、ブロックの破壊では止めない"
  );
});

await test("チャンク未読み込みでもタイマーが例外を投げない", () => {
  const block = setupBlock();
  const dimension = block.dimension;
  requestJukeboxPlay(block, loopSong());
  dimension.markUnloaded(LOC);
  advanceTicks(60);
  assert.equal(playSoundCommands().length, 1);
});

await test("動作チャンクの外に出て戻ると再生が再開する（範囲外＝破壊ではない）", () => {
  const block = setupBlock();
  const dimension = block.dimension;
  requestJukeboxPlay(block, loopSong()); // 3 秒の曲・ループ
  assert.equal(getActiveSongId(DIM_ID, LOC), loopSong().id, "範囲外に出る前は再生中のまま");

  dimension.markUnloaded(LOC);
  advanceTicks(200); // 未読み込みのまま何周も見張りが空振りする
  assert.equal(
    getActiveSongId(DIM_ID, LOC),
    loopSong().id,
    "判定できないだけで壊れたわけではないので、再生状態を消してはいけない"
  );

  dimension.markLoaded(LOC); // チャンクへ戻ってきた
  advanceTicks(20); // 次の見張りで気づいて鳴らし直す
  assert.ok(
    playSoundCommands().length >= 2,
    "戻ってきたら曲の続き（ループの鳴らし直し）が再開すること"
  );
});

await test("ティックが実時間より遅れてもループの再生し直しが引きずられない", () => {
  const block = setupBlock();
  requestJukeboxPlay(block, loopSong()); // 3 秒の曲

  // 1 ティック 100ms = 実時間の半分の速さでしかティックが進まない状況。
  // 素直に 60 ティックの runTimeout を張っていると実時間で 6 秒後に鳴り直すことになる。
  advanceTicks(40, 100); // ティックは 40 だが実時間では 4 秒経過している
  assert.equal(playSoundCommands().length, 2, "実時間 3 秒を過ぎた時点で鳴り直すこと");
});

await test("実時間がまだ来ていなければ鳴り直さない", () => {
  const block = setupBlock();
  requestJukeboxPlay(block, loopSong());
  advanceTicks(40, 50); // 実時間 2 秒
  assert.equal(playSoundCommands().length, 1);
});

await test("AC-13: 1秒未満の連打は2回目以降を無視する (FR-11 / 6-8)", () => {
  const block = setupBlock();
  assert.equal(requestJukeboxPlay(block, oneSong()).played, true);
  advanceTicks(10); // 0.5 秒後
  const second = requestJukeboxPlay(block, oneSong());
  assert.equal(second.played, false);
  assert.equal(second.reason, "cooldown");
  assert.equal(playSoundCommands().length, 1);
});

await test("1秒以上あいた要求は後着優先で受け付け、前のループを止める", () => {
  const block = setupBlock();
  const first = loopSong();
  const second = {
    ...loopSong(),
    id: "loop2",
    soundEvent: "bgmjb.s2",
    volumeEvents: { 100: "bgmjb.s2" },
  };
  requestJukeboxPlay(block, first);
  advanceTicks(20);
  assert.equal(requestJukeboxPlay(block, second).played, true);
  assert.equal(getActiveSongId(DIM_ID, LOC), "loop2");
  advanceTicks(60);
  const events = playSoundCommands().map((e) => e.command.split(" ")[1]);
  assert.deepEqual(events, ["bgmjb.s1", "bgmjb.s2", "bgmjb.s2"]);
});

await test("別ブロックのクールダウンは互いに影響しない", () => {
  const blockA = setupBlock({ x: 0, y: 64, z: 0 });
  const blockB = setupBlock({ x: 50, y: 64, z: 0 });
  assert.equal(requestJukeboxPlay(blockA, oneSong()).played, true);
  assert.equal(requestJukeboxPlay(blockB, oneSong()).played, true);
});

group("個人BGM型の再生 (FR-4 / FR-8)");

await test("AC-4: 個人BGMは操作したプレイヤーのコンテキストでのみ実行される", () => {
  const player = new FakePlayer("p1");
  playSolo(player, oneSong());
  assert.ok(commandLog.length > 0);
  for (const entry of commandLog) {
    assert.equal(entry.target, "player:p1", entry.command);
  }
});

group("停止 (FR-6 / A-3)");

await test("AC-8: 停止は stopsound と music stop の両方を実行する", () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  requestJukeboxPlay(block, loopSong());
  commandLog.length = 0;
  stopAll(player, block.dimension, LOC);
  const commands = commandLog.map((e) => e.command);
  assert.ok(commands.some((c) => c.startsWith("stopsound")), commands.join(" / "));
  assert.ok(commands.some((c) => c.startsWith("music stop")), commands.join(" / "));
  assert.equal(pendingTimerCount(), 0);
});

await test("A-3: 未再生の状態で停止してもエラーにならない", () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  stopAll(player, block.dimension, LOC);
  assert.ok(commandLog.some((e) => e.command.startsWith("music stop")));
});

await test("ワールド再読み込み後でも停止するサウンドイベント名が分かる", () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  requestJukeboxPlay(block, loopSong());
  resetPlaybackState(); // スクリプト再起動でメモリ上の状態が消えた状況
  commandLog.length = 0;
  stopAll(player, block.dimension, LOC);
  assert.ok(commandLog.some((e) => e.command === "stopsound @a[x=10.5,y=64.5,z=-2.5,r=16] bgmjb.s1"));
});

// --- 曲の絞り込み --------------------------------------------------------------

group("曲の絞り込み");

const SEARCH_CATALOG = {
  categories: [
    {
      id: "battle",
      displayName: "戦闘",
      songs: [
        { id: "b1", displayName: "戦闘曲A" },
        { id: "b2", displayName: "Battle Theme" },
      ],
    },
    {
      id: "town",
      displayName: "街",
      songs: [
        { id: "t1", displayName: "静かな街" },
        { id: "t2", displayName: "戦闘の後で" },
      ],
    },
  ],
};

await test("カテゴリを跨いで名前で探せる", () => {
  const found = findSongs(SEARCH_CATALOG, "戦闘");
  assert.deepEqual(
    found.map((m) => m.song.id),
    ["b1", "t2"]
  );
  // 連続再生の対象を決めるため、どのカテゴリの曲かも一緒に返す
  assert.equal(found[1].category.id, "town");
});

await test("大文字小文字は無視する", () => {
  assert.deepEqual(
    findSongs(SEARCH_CATALOG, "battle").map((m) => m.song.id),
    ["b2"]
  );
  assert.deepEqual(
    findSongs(SEARCH_CATALOG, "BATTLE").map((m) => m.song.id),
    ["b2"]
  );
});

await test("空の入力では何も返さない（全曲を並べたりしない）", () => {
  assert.deepEqual(findSongs(SEARCH_CATALOG, ""), []);
  assert.deepEqual(findSongs(SEARCH_CATALOG, "   "), []);
  assert.deepEqual(findSongs(SEARCH_CATALOG, undefined), []);
});

await test("一致しなければ空", () => {
  assert.deepEqual(findSongs(SEARCH_CATALOG, "ボス"), []);
});

await test("結果は上限で打ち切る（ActionForm が実用にならなくなるため）", () => {
  const many = {
    categories: [
      {
        id: "all",
        displayName: "全部",
        songs: Array.from({ length: 200 }, (_v, i) => ({
          id: `s${i}`,
          displayName: `曲 ${i}`,
        })),
      },
    ],
  };
  assert.equal(findSongs(many, "曲").length, 40);
  assert.equal(findSongs(many, "曲", 5).length, 5);
});

// --- 「前回の曲」の記憶 --------------------------------------------------------

group("「前回の曲」の記憶 (FR-12 / 5.3)");

await test("AC-15: 一度も再生していなければ前回の曲ボタンは出ない", () => {
  assert.deepEqual(
    buildMainMenuButtons({}).map((b) => b.id),
    ["play_jukebox", "play_solo", "stop", "settings"]
  );
});

await test("AC-14: 再生済みなら前回の曲ボタンが出る", () => {
  const buttons = buildMainMenuButtons({ jukeboxLastSong: { id: "x", displayName: "X" } });
  assert.deepEqual(
    buttons.map((b) => b.id),
    ["play_jukebox", "play_solo", "stop", "again_jukebox", "fav_jukebox", "settings"]
  );
  assert.equal(buttons[3].label, "前回の曲をもう一度再生: X");
});

await test("ジュークボックス型と個人BGM型の前回の曲は独立して出る", () => {
  const buttons = buildMainMenuButtons({
    jukeboxLastSong: { id: "j", displayName: "J" },
    soloLastSong: { id: "s", displayName: "S" },
  });
  assert.deepEqual(
    buttons.map((b) => b.id),
    [
      "play_jukebox",
      "play_solo",
      "stop",
      "again_jukebox",
      "fav_jukebox",
      "again_solo",
      "fav_solo",
      "settings",
    ]
  );
  assert.ok(buttons[3].label.includes("[ジュークボックス]"));
  assert.ok(buttons[5].label.includes("[個人BGM]"));
});

await test("ジュークボックス型の前回の曲はブロックごとに独立している", async () => {
  const blockA = setupBlock({ x: 0, y: 64, z: 0 });
  const blockB = setupBlock({ x: 50, y: 64, z: 0 });
  const songA = oneSong();
  const songB = { ...oneSong(), id: "s2", soundEvent: "bgmjb.s2" };
  requestJukeboxPlay(blockA, songA);
  requestJukeboxPlay(blockB, songB);

  const { getJukeboxLastSong } = await import("../../addon/BgmJukeboxBP/scripts/memory.js");
  assert.equal(getJukeboxLastSong(DIM_ID, { x: 0, y: 64, z: 0 }), "s1");
  assert.equal(getJukeboxLastSong(DIM_ID, { x: 50, y: 64, z: 0 }), "s2");
});

await test("個人BGM型の前回の曲はプレイヤーごとに独立している", async () => {
  const p1 = new FakePlayer("p1");
  const p2 = new FakePlayer("p2");
  playSolo(p1, oneSong());
  playSolo(p2, { ...oneSong(), id: "s2" });

  const { getSoloLastSong } = await import("../../addon/BgmJukeboxBP/scripts/memory.js");
  assert.equal(getSoloLastSong(p1), "s1");
  assert.equal(getSoloLastSong(p2), "s2");
});

await test("ブロックを壊すと前回の曲の記録も消える", async () => {
  const block = setupBlock();
  requestJukeboxPlay(block, oneSong());
  onJukeboxRemoved(block.dimension, LOC);
  const { getJukeboxLastSong } = await import("../../addon/BgmJukeboxBP/scripts/memory.js");
  assert.equal(getJukeboxLastSong(DIM_ID, LOC), undefined);
  // **ブロック単位のキーが 1 つも残っていないこと。** 接頭辞の足し忘れを捕まえるのが
  // この検査の目的なので、座標を埋め込んだキー（`|` を含む）だけを数える。
  // 再生回数のようなワールド全体の記録は、台を壊しても残るのが正しい。
  const blockScoped = world.getDynamicPropertyIds().filter((id) => id.includes("|"));
  assert.deepEqual(blockScoped, []);
});

group("孤立した記録の回収");

/** 読み込み済みなら true/false、未読み込みなら undefined を返す判定関数。 */
function makeIsJukeboxAt() {
  return (dimensionId, location) => {
    const dimension = world.getDimension(dimensionId);
    let block;
    try {
      block = dimension.getBlock(location);
    } catch (err) {
      return undefined;
    }
    if (block === undefined) return undefined;
    return block.typeId === BLOCK_ID;
  };
}

await test("イベントを取りこぼした記録だけを消す（/setblock 等で消された場合）", async () => {
  const memory = await import("../../addon/BgmJukeboxBP/scripts/memory.js");
  const block = setupBlock();
  const ghost = { x: 99, y: 64, z: 99 };

  requestJukeboxPlay(block, oneSong()); // 生きているブロック
  memory.setJukeboxLastSong(DIM_ID, ghost, "s1", "bgmjb.s1"); // ブロックだけ消えた状態

  const result = memory.sweepOrphanedJukeboxMemory(makeIsJukeboxAt());
  assert.equal(result.removed, 1);
  assert.equal(memory.getJukeboxLastSong(DIM_ID, LOC), "s1", "生きている記録は消さない");
  assert.equal(memory.getJukeboxLastSong(DIM_ID, ghost), undefined);
});

await test("チャンク未読み込みの記録は判定できないので触らない", async () => {
  const memory = await import("../../addon/BgmJukeboxBP/scripts/memory.js");
  const far = { x: 5000, y: 64, z: 5000 };
  memory.setJukeboxLastSong(DIM_ID, far, "s1", "bgmjb.s1");
  world.getDimension(DIM_ID).markUnloaded(far);

  const result = memory.sweepOrphanedJukeboxMemory(makeIsJukeboxAt());
  assert.equal(result.removed, 0);
  assert.equal(result.skipped, 1);
  assert.equal(memory.getJukeboxLastSong(DIM_ID, far), "s1");
});

await test("1回の掃除で確認する件数に上限がある", async () => {
  const memory = await import("../../addon/BgmJukeboxBP/scripts/memory.js");
  for (let i = 0; i < 10; i++) {
    memory.setJukeboxLastSong(DIM_ID, { x: i, y: 64, z: 0 }, "s1", "bgmjb.s1");
  }
  const result = memory.sweepOrphanedJukeboxMemory(makeIsJukeboxAt(), 4);
  assert.equal(result.checked, 4);
  assert.equal(result.removed, 4);
});

await test("壊れたキーはその場で捨てる", async () => {
  const memory = await import("../../addon/BgmJukeboxBP/scripts/memory.js");
  world.setDynamicProperty("bgmjb:last|こわれた", "s1");
  memory.listJukeboxMemory();
  assert.equal(world.getDynamicProperty("bgmjb:last|こわれた"), undefined);
});

await test("一度も再生していないブロックの記録も回収される", async () => {
  const memory = await import("../../addon/BgmJukeboxBP/scripts/memory.js");
  const settings = await import("../../addon/BgmJukeboxBP/scripts/settings.js");
  const ghost = { x: 99, y: 64, z: 99 };

  // 名前を付けただけで一度も再生していないブロック。「前回の曲」しか見ないと
  // ここが永久に残る。
  settings.setJukeboxName(DIM_ID, ghost, "名前だけ");

  const result = memory.sweepOrphanedJukeboxMemory(makeIsJukeboxAt());
  assert.equal(result.removed, 1);
  assert.equal(settings.getJukeboxName(DIM_ID, ghost), undefined);
});

// --- UI ----------------------------------------------------------------------

group("メニュー (FR-1〜FR-3 / FR-5 / FR-10)");

const uiCatalog = () =>
  makeCatalog(
    [
      {
        id: "a",
        display_name: "カテゴリA",
        songs: [
          song({ id: "a1", display_name: "曲A1" }),
          song({ id: "a2", display_name: "曲A2", sound_event: "bgmjb.s2" }),
          song({ id: "a3", display_name: "曲A3", sound_event: "bgmjb.s3" }),
        ],
      },
    ],
    ["bgmjb.s1", "bgmjb.s2", "bgmjb.s3"]
  );

await test("AC-1: メインメニューに3ボタンが表示される", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  pressSequence([]); // 何も押さずに閉じる
  await settle(openMainMenu(player, block, uiCatalog()));
  assert.deepEqual(formLog[0].buttons, [
    "ジュークボックスとして再生",
    "個人BGMとして再生",
    "停止",
    "音量などの設定",
  ]);
});

await test("AC-2: カテゴリを選ぶと所属する3曲がボタンで表示される", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  pressSequence(["ジュークボックスとして再生", "カテゴリA"]);
  await settle(openMainMenu(player, block, uiCatalog()));
  assert.deepEqual(formLog[2].buttons, ["曲A1", "曲A2", "曲A3", "戻る"]);
});

await test("AC-9: 再生するとアクションバーに曲名が出る (FR-5)", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A2"]);
  await settle(openMainMenu(player, block, uiCatalog()));
  assert.equal(player.actionBar, "再生中: 曲A2");
  assert.equal(playSoundCommands().length, 1);
  assert.match(playSoundCommands()[0].command, /^playsound bgmjb\.s2 /);
});

await test("個人BGMとして再生を選ぶと本人にだけコマンドが飛ぶ", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  pressSequence(["個人BGMとして再生", "カテゴリA", "曲A1"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.ok(commandLog.length > 0);
  for (const entry of commandLog) {
    assert.equal(entry.target, "player:p1", entry.command);
  }
  assert.ok(
    commandLog.some((e) => e.command === "playsound bgmjb.s1 @s ~ ~ ~ 1.0 1.0 1.0"),
    commandLog.map((e) => e.command).join(" / ")
  );
});

await test("AC-7 / FR-10: カテゴリ0件ならメッセージだけ出して曲選択に進まない", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  pressSequence(["ジュークボックスとして再生"]);
  await settle(openMainMenu(player, block, makeCatalog([], [])));
  assert.equal(formLog.length, 1, "曲選択メニューを開いてはいけない");
  assert.ok(player.messages.some((m) => m.includes("曲が登録されていません")));
});

await test("AC-14: 再生後にメニューを開くと前回の曲ボタンが並ぶ", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  const catalog = uiCatalog();

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A2"]);
  await settle(openMainMenu(player, block, catalog));

  resetForms();
  pressSequence([]);
  await settle(openMainMenu(player, block, catalog));
  // 再生中なので「＋ 次に流す曲を予約」「お気に入りに追加」「次の曲へ」も並び、
  // 一度でも鳴らしたので「よく鳴っている曲」も出る。
  assert.equal(formLog[0].buttons.length, 9);
  assert.equal(formLog[0].buttons[3], "前回の曲をもう一度再生: 曲A2");
});

await test("前回の曲ボタンはカテゴリ選択を経由せずに再生する (FR-12)", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  const catalog = uiCatalog();

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A2"]);
  await settle(openMainMenu(player, block, catalog));

  advanceTicks(20); // FR-11 のクールダウンを明ける
  resetForms();
  commandLog.length = 0;
  pressSequence(["前回の曲"]);
  await settle(openMainMenu(player, block, catalog));
  assert.equal(formLog.length, 1, "カテゴリ選択を開いてはいけない");
  assert.equal(playSoundCommands().length, 1);
  assert.match(playSoundCommands()[0].command, /^playsound bgmjb\.s2 /);
});

await test("AC-16: カタログから消えた曲は前回の曲ボタンにしない", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A2"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  // 曲A2 を落としたカタログに差し替える
  const trimmed = makeCatalog(
    [{ id: "a", display_name: "カテゴリA", songs: [song({ id: "a1", display_name: "曲A1" })] }],
    ["bgmjb.s1"]
  );
  resetForms();
  pressSequence([]);
  await settle(openMainMenu(player, block, trimmed));
  // 曲は落ちたが、まだ鳴っているので予約・スキップは残る（お気に入りへの導線は消える）。
  assert.deepEqual(formLog[0].buttons, [
    "ジュークボックスとして再生",
    "個人BGMとして再生",
    "停止",
    "＋ 次に流す曲を予約 §7(0/10)",
    "次の曲へ",
    "よく鳴っている曲",
    "音量などの設定",
  ]);
});

await test("停止ボタンで両方の停止コマンドが飛ぶ", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  const catalog = uiCatalog();

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A1"]);
  await settle(openMainMenu(player, block, catalog));

  resetForms();
  commandLog.length = 0;
  pressSequence(["停止"]);
  await settle(openMainMenu(player, block, catalog));
  const commands = commandLog.map((e) => e.command);
  assert.ok(commands.some((c) => c.startsWith("stopsound")));
  assert.ok(commands.some((c) => c.startsWith("music stop")));
});

await test("戻るボタンでカテゴリ選択からメインメニューに戻れる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  pressSequence(["ジュークボックスとして再生", "戻る"]);
  await settle(openMainMenu(player, block, uiCatalog()));
  assert.equal(formLog.length, 3);
  assert.deepEqual(formLog[2].buttons, [
    "ジュークボックスとして再生",
    "個人BGMとして再生",
    "停止",
    "音量などの設定",
  ]);
});

await test("UserBusy で閉じられたときだけ開き直す", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  let shown = 0;
  setFormResponder(() => {
    shown += 1;
    if (shown === 1) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserBusy };
    }
    return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
  });
  await settle(openMainMenu(player, block, uiCatalog()));
  assert.equal(shown, 2, "UserBusy のあと1回だけ開き直す");
});

await test("フォーム表示中にブロックが壊れていたら再生せずメッセージを出す", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  const dimension = block.dimension;
  let step = 0;
  setFormResponder((form) => {
    const labels = form.buttons.map((b) => b.label);
    step += 1;
    if (step === 3) dimension.removeBlock(LOC); // 曲を選ぶ直前に壊される
    const targets = ["ジュークボックスとして再生", "カテゴリA", "曲A1"];
    return { canceled: false, selection: labels.indexOf(targets[step - 1]) };
  });
  await settle(openMainMenu(player, block, uiCatalog()));
  assert.equal(playSoundCommands().length, 0);
  assert.ok(player.messages.some((m) => m.includes("見つかりません")));
});

// --- ゲーム内の音量・再生方式 --------------------------------------------------

group("ゲーム内設定 (音量・個人BGMの再生方式)");

const settingsModule = await import("../../addon/BgmJukeboxBP/scripts/settings.js");

/** 音量段階ぶんのイベントが用意されたカタログ。 */
const leveledSong = () => {
  const events = ["bgmjb.s1", "bgmjb.s1.solo"];
  for (const percent of [90, 80, 70, 60, 50, 40, 30, 20, 10]) {
    events.push(`bgmjb.s1.v${percent}`, `bgmjb.s1.solo.v${percent}`);
  }
  return makeCatalog(
    [{ id: "c", display_name: "カテゴリ", songs: [song({ solo_sound_event: "bgmjb.s1.solo" })] }],
    events
  ).categories[0].songs[0];
};

await test("音量を下げても半径は 16 のまま、イベントの方を切り替える", () => {
  const block = setupBlock();
  settingsModule.setJukeboxVolume(DIM_ID, LOC, 0.5);
  requestJukeboxPlay(block, leveledSong());

  const command = playSoundCommands()[0].command;
  assert.match(command, /^playsound bgmjb\.s1\.v50 /, "50% 用のイベントを鳴らすこと");
  assert.match(command, /r=16\]/, "範囲は狭めないこと");
  assert.match(command, / 1\.0 1\.0 0\.0$/, "コマンドの音量引数は 1.0 のまま");
});

await test("100% のときは素のイベントを鳴らす", () => {
  const block = setupBlock();
  requestJukeboxPlay(block, leveledSong());
  assert.match(playSoundCommands()[0].command, /^playsound bgmjb\.s1 /);
});

await test("個人BGMも音量段階のイベントを使う", () => {
  const player = new FakePlayer("p1");
  settingsModule.setSoloVolume(player, 0.3);
  playSolo(player, leveledSong());
  const played = commandLog.filter((e) => e.command.startsWith("playsound"));
  assert.equal(played[0].command, "playsound bgmjb.s1.solo.v30 @s ~ ~ ~ 1.0 1.0 1.0");
});

await test("10% 刻みのどの段階でも専用イベントが選ばれる", () => {
  const song = leveledSong();
  for (const percent of [90, 80, 70, 60, 50, 40, 30, 20, 10]) {
    const resolved = resolveVolumeEvent(song.volumeEvents, song.soundEvent, percent / 100);
    assert.equal(resolved.soundEvent, `bgmjb.s1.v${percent}`);
    assert.equal(resolved.commandVolume, 1, "範囲を変えないこと");
  }
});

/** 1% 刻みでイベントが用意されたカタログ（生成ツールの既定）。 */
const fineCatalog = () => {
  const events = ["bgmjb.s1", "bgmjb.s1.solo"];
  for (let percent = 1; percent < 100; percent++) {
    events.push(`bgmjb.s1.v${percent}`, `bgmjb.s1.solo.v${percent}`);
  }
  return makeCatalog(
    [{ id: "c", display_name: "カテゴリ", songs: [song({ solo_sound_event: "bgmjb.s1.solo" })] }],
    events
  );
};

await test("1% 刻みのどの段階でも専用イベントが選ばれる", () => {
  const song = fineCatalog().categories[0].songs[0];
  for (const percent of [1, 7, 33, 47, 68, 99]) {
    const resolved = resolveVolumeEvent(song.volumeEvents, song.soundEvent, percent / 100);
    assert.equal(resolved.soundEvent, `bgmjb.s1.v${percent}`);
    assert.equal(resolved.commandVolume, 1, "範囲を変えないこと");
  }
});

await test("1% 刻みでも半径は変わらない", () => {
  const block = setupBlock();
  settingsModule.setJukeboxVolume(DIM_ID, LOC, 0.47);
  requestJukeboxPlay(block, fineCatalog().categories[0].songs[0]);

  const command = playSoundCommands()[0].command;
  assert.match(command, /^playsound bgmjb\.s1\.v47 /);
  assert.match(command, / 1\.0 1\.0 0\.0$/, "47% を引数で作らない（範囲が縮む）");
});

await test("スライダーの刻みはパックに用意された段階から割り出す", () => {
  assert.equal(fineCatalog().volumeStep, 1, "1% 刻みのパック");

  const tenPercent = makeCatalog(
    [{ id: "c", display_name: "カテゴリ", songs: [song()] }],
    ["bgmjb.s1", ...[90, 80, 70, 60, 50, 40, 30, 20, 10].map((p) => `bgmjb.s1.v${p}`)]
  );
  assert.equal(tenPercent.volumeStep, 10, "古い 10% 刻みのパックはそのまま動く");

  const none = makeCatalog([{ id: "c", display_name: "カテゴリ", songs: [song()] }], ["bgmjb.s1"]);
  assert.equal(none.volumeStep, 10, "段階が無いパックは既定に落とす");
});

await test("音量スライダーが 1% 刻みで動く", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  pressByLabelWithSlider(["音量などの設定", "1つずつ変える", "ジュークボックスの音量"], 47);
  await settle(openMainMenu(player, block, fineCatalog()));

  assert.equal(settingsModule.getJukeboxVolume(DIM_ID, LOC), 0.47);
  const slider = lastModal().controls[0];
  assert.equal(slider.valueStep, 1, "パックの刻みがそのままスライダーに出る");
});

await test("10% 刻みのパックではスライダーも 10% 刻み", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  const catalog = makeCatalog(
    [{ id: "c", display_name: "カテゴリ", songs: [song()] }],
    ["bgmjb.s1", ...[90, 80, 70, 60, 50, 40, 30, 20, 10].map((p) => `bgmjb.s1.v${p}`)]
  );

  // 「（自分だけ）」の行と取り違えないよう、コロンまで込みで指す。
  pressByLabelWithSlider(["音量などの設定", "1つずつ変える", "ジュークボックスの音量:"], 30);
  await settle(openMainMenu(player, block, catalog));

  assert.equal(lastModal().controls[0].valueStep, 10);
});

await test("段階が用意されていない古いパックではコマンドの音量引数に落とす", () => {
  const block = setupBlock();
  settingsModule.setJukeboxVolume(DIM_ID, LOC, 0.5);
  requestJukeboxPlay(block, { ...oneSong(), volume: 0.8 });
  // 0.8（曲データ）× 0.5（ゲーム内設定）= 0.4。該当する段階が無いので引数で下げる
  assert.match(playSoundCommands()[0].command, /^playsound bgmjb\.s1 /);
  assert.match(playSoundCommands()[0].command, / 0\.4 1\.0 0\.0$/);
});

await test("音量段階の解決規則", () => {
  const events = { 100: "e", 50: "e.v50" };
  assert.deepEqual(resolveVolumeEvent(events, "e", 1), { soundEvent: "e", commandVolume: 1 });
  assert.deepEqual(resolveVolumeEvent(events, "e", 0.5), {
    soundEvent: "e.v50",
    commandVolume: 1,
  });
  // 用意されていない段階は引数に落とす
  assert.deepEqual(resolveVolumeEvent(events, "e", 0.25), {
    soundEvent: "e",
    commandVolume: 0.25,
  });
  assert.deepEqual(resolveVolumeEvent(undefined, "e", 0.5), {
    soundEvent: "e",
    commandVolume: 0.5,
  });
});

await test("音量はブロックごとに独立している", () => {
  const blockA = setupBlock({ x: 0, y: 64, z: 0 });
  setupBlock({ x: 50, y: 64, z: 0 });
  settingsModule.setJukeboxVolume(DIM_ID, { x: 0, y: 64, z: 0 }, 0.25);
  assert.equal(settingsModule.getJukeboxVolume(DIM_ID, { x: 0, y: 64, z: 0 }), 0.25);
  assert.equal(settingsModule.getJukeboxVolume(DIM_ID, { x: 50, y: 64, z: 0 }), 1);
  assert.ok(blockA);
});

await test("既定値に戻すと動的プロパティを残さない", () => {
  settingsModule.setJukeboxVolume(DIM_ID, LOC, 0.5);
  assert.equal(world.getDynamicPropertyIds().length, 1);
  settingsModule.setJukeboxVolume(DIM_ID, LOC, 1);
  assert.equal(world.getDynamicPropertyIds().length, 0);
});

await test("ブロックを壊すと音量設定も消える", () => {
  const block = setupBlock();
  settingsModule.setJukeboxVolume(DIM_ID, LOC, 0.5);
  onJukeboxRemoved(block.dimension, LOC);
  assert.equal(settingsModule.getJukeboxVolume(DIM_ID, LOC), 1);
  assert.equal(world.getDynamicPropertyIds().length, 0);
});

await test("個人BGMの音量がプレイヤーごとに効く", () => {
  const p1 = new FakePlayer("p1");
  const p2 = new FakePlayer("p2");
  settingsModule.setSoloVolume(p1, 0.5);

  playSolo(p1, oneSong());
  playSolo(p2, oneSong());
  const commands = commandLog.filter((e) => e.command.startsWith("playsound"));
  assert.equal(commands[0].command, "playsound bgmjb.s1 @s ~ ~ ~ 0.5 1.0 0.5");
  assert.equal(commands[1].command, "playsound bgmjb.s1 @s ~ ~ ~ 1.0 1.0 1.0");
});

await test("音量は 0.0〜1.0 に丸められる", () => {
  assert.equal(settingsModule.clampVolume(-1), 0);
  assert.equal(settingsModule.clampVolume(5), 1);
  assert.equal(settingsModule.clampVolume("x"), 1);
  assert.equal(settingsModule.effectiveVolume(0.5, 0.5), 0.25);
});

const soloSong = () =>
  makeCatalog(
    [
      {
        id: "c",
        display_name: "カテゴリ",
        songs: [song({ solo_sound_event: "bgmjb.s1.solo" })],
      },
    ],
    ["bgmjb.s1", "bgmjb.s1.solo"]
  ).categories[0].songs[0];

await test("既定は playsound 方式（本人だけに鳴らす）", () => {
  const player = new FakePlayer("p1");
  const result = playSolo(player, oneSong());

  assert.equal(result.mode, "playsound");
  const played = commandLog.filter((e) => e.command.startsWith("playsound"));
  assert.equal(played.length, 1);
  assert.equal(played[0].target, "player:p1");
  assert.ok(
    commandLog.some((e) => e.command.startsWith("music stop")),
    "music 方式の残りを止めてから鳴らすこと"
  );
});

await test("個人BGMは非位置版のサウンドイベントを鳴らす", () => {
  const player = new FakePlayer("p1");
  playSolo(player, soloSong());
  const played = commandLog.filter((e) => e.command.startsWith("playsound"));
  assert.equal(played[0].command, "playsound bgmjb.s1.solo @s ~ ~ ~ 1.0 1.0 1.0");
});

await test("非位置版が無ければ位置ありで代用する", () => {
  const player = new FakePlayer("p1");
  playSolo(player, oneSong()); // solo_sound_event 無し
  const played = commandLog.filter((e) => e.command.startsWith("playsound"));
  assert.equal(played[0].command, "playsound bgmjb.s1 @s ~ ~ ~ 1.0 1.0 1.0");
});

await test("未定義の solo_sound_event は警告して位置ありに落とす", () => {
  const catalog = makeCatalog(
    [
      {
        id: "c",
        display_name: "カテゴリ",
        songs: [song({ solo_sound_event: "bgmjb.missing" })],
      },
    ],
    ["bgmjb.s1"]
  );
  assert.equal(catalog.categories[0].songs[0].soloSoundEvent, "bgmjb.s1");
  assert.ok(catalog.warnings.some((w) => w.includes("solo_sound_event")));
});

await test("停止は位置あり・非位置の両方を止める", () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  requestJukeboxPlay(block, oneSong());
  resetPlaybackState(); // 動的プロパティは残したまま、メモリ上の状態だけ消す
  commandLog.length = 0;

  stopAll(player, block.dimension, LOC);
  const commands = commandLog.map((e) => e.command);
  assert.ok(commands.includes("stopsound @s bgmjb.s1"), commands.join(" / "));
  assert.ok(commands.includes("stopsound @s bgmjb.s1.solo"), commands.join(" / "));
});

await test("/music 方式を選べば /music を1回だけ撃つ", () => {
  const player = new FakePlayer("p1");
  settingsModule.setSoloMode(player, "music");
  playSolo(player, oneSong());
  assert.deepEqual(
    commandLog.map((e) => e.command),
    ["music play bgmjb.s1 1.0 2.0 play_once"],
    "/music play は直前の再生を置き換えるので、余計な停止は撃たない"
  );
});

await test("playsound 方式でも loop 曲は鳴り直す", () => {
  const player = new FakePlayer("p1");
  playSolo(player, loopSong()); // 3 秒
  const before = commandLog.filter((e) => e.command.startsWith("playsound")).length;
  advanceTicks(60);
  const after = commandLog.filter((e) => e.command.startsWith("playsound")).length;
  assert.equal(after, before + 1);
});

await test("停止は両方式ぶんを撃つ", () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  settingsModule.setSoloMode(player, "playsound");
  playSolo(player, oneSong());
  commandLog.length = 0;

  stopAll(player, block.dimension, LOC);
  const commands = commandLog.map((e) => e.command);
  assert.ok(commands.some((c) => c === "stopsound @s bgmjb.s1"), commands.join(" / "));
  assert.ok(commands.some((c) => c.startsWith("music stop")), commands.join(" / "));
  assert.equal(getActiveSoloSongId("p1"), undefined);
});

/**
 * ラベルの部分一致でボタンを押していく応答器。
 * 一致するものが無ければ「閉じた」ことにする（見つからないまま
 * 選択し続けると、メニューの行き来が輪になって止まらなくなる）。
 */
function pressByLabel(sequence) {
  const state = { index: 0 };
  setFormResponder((form) => {
    if (isSettingsModal(form)) return replySettingsModal(form, sequence, state);
    if (state.index >= sequence.length) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    const wanted = sequence[state.index];
    const selection = form.buttons.findIndex((b) => b.label.includes(wanted));
    if (selection < 0) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    state.index += 1;
    return { canceled: false, selection };
  });
}

await test("設定メニューは現在値をボタンに出す", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  settingsModule.setJukeboxVolume(DIM_ID, LOC, 0.5);
  settingsModule.setSoloVolume(player, 0.25);

  // つまみとスイッチは「まとめて変える」画面に入っているので、そちらの初期値を見る。
  pressBulkSettings();
  await settle(openMainMenu(player, block, uiCatalog()));

  const byLabel = (part) => bulkControls().find((c) => c.label.includes(part));
  assert.equal(byLabel("この台の音量").defaultValue, 50);
  assert.equal(byLabel("個人BGMの音量").defaultValue, 25);
  assert.equal(byLabel("個人BGMを playsound").defaultValue, true);
  // 何も動かさずに送れば何も書かない。
  assert.ok(
    player.messages.some((m) => m.includes("変更はありません")),
    player.messages.join(" / ")
  );
});

/**
 * 設定 →「⚡ まとめて変える」まで進み、**指定した項目だけ**値を差し替えて送信する応答器。
 *
 * 触っていない項目は現在値のまま返すので、「変えていないものが書き換わらない」も
 * 同時に確かめられる（まとめて送る画面で一番怖いのがそこ）。
 */
function pressBulkSettings(changes = {}, sequence = ["音量などの設定"]) {
  let index = 0;
  setFormResponder((form) => {
    if (form.controls) {
      const values = form.controls.map((c) => c.defaultValue);
      for (const [labelPart, value] of Object.entries(changes)) {
        const at = form.controls.findIndex((c) => c.label.includes(labelPart));
        assert.ok(at >= 0, `まとめ画面に ${labelPart} が無い: ${form.controls.map((c) => c.label)}`);
        values[at] = value;
      }
      return { canceled: false, formValues: values };
    }
    if (index >= sequence.length) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    const selection = form.buttons.findIndex((b) => b.label.includes(sequence[index]));
    if (selection < 0) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    index += 1;
    return { canceled: false, selection };
  });
}

/**
 * 最後に開いたモーダル。設定を開くと必ずスイッチの画面が 1 枚先に出るので、
 * 半径や音量の単独スライダーを見たいときは「最初」ではなく「最後」を見る。
 */
function lastModal() {
  return [...formLog].reverse().find((f) => f.modal);
}

/** 直近に開いた設定画面（スイッチ・つまみ・選択）の行。 */
function bulkControls() {
  const form = formLog.find((f) => f.modal && f.title && f.title.includes("ボックス: 設定"));
  return form ? form.controls : [];
}

/**
 * 設定画面（スイッチ・つまみ・選択の 1 枚）かどうか。
 * 半径や名前の単独モーダルと取り違えないよう、移動用の行の有無で見る。
 */
function isSettingsModal(form) {
  return Boolean(form.controls && form.controls.some((c) => c.label === "ほかの設定を開く"));
}

/**
 * 設定画面をそのまま送る。ただし手順の次が「ほかの設定を開く」の行き先なら、
 * それを選んで送る（設定を開くと最初にこの画面が出るため、ボタンの手順を
 * 書いたテストはここを必ず 1 枚通る）。
 */
function replySettingsModal(form, sequence, state) {
  const values = form.controls.map((c) => c.defaultValue);
  const at = form.controls.findIndex((c) => c.label === "ほかの設定を開く");
  const want = sequence[state.index];
  const pick =
    want === undefined ? -1 : form.controls[at].items.findIndex((i) => i.includes(want));
  if (pick > 0) {
    values[at] = pick;
    state.index += 1;
  }
  return { canceled: false, formValues: values };
}

/**
 * 設定画面のドロップダウンで選択肢を 1 つ選んで送る応答器。
 * ラベルは完全一致で指す（「ループ」と「個人BGMのループ」を取り違えないため）。
 */
function pressBulkChoice(label, optionPart, sequence = ["音量などの設定"]) {
  let index = 0;
  setFormResponder((form) => {
    if (form.controls) {
      const values = form.controls.map((c) => c.defaultValue);
      const at = form.controls.findIndex((c) => c.label === label);
      assert.ok(at >= 0, `${label} が無い: ${form.controls.map((c) => c.label)}`);
      const pick = form.controls[at].items.findIndex((i) => i.includes(optionPart));
      assert.ok(pick >= 0, `${optionPart} が無い: ${form.controls[at].items}`);
      values[at] = pick;
      return { canceled: false, formValues: values };
    }
    if (index >= sequence.length) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    const selection = form.buttons.findIndex((b) => b.label.includes(sequence[index]));
    if (selection < 0) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    index += 1;
    return { canceled: false, selection };
  });
}

/** ボタンをラベルで押しつつ、スライダーが出たら指定の値を返す応答器。 */
function pressByLabelWithSlider(sequence, sliderValue) {
  const state = { index: 0 };
  setFormResponder((form) => {
    if (isSettingsModal(form)) return replySettingsModal(form, sequence, state);
    if (form.controls) {
      return { canceled: false, formValues: [sliderValue] };
    }
    if (state.index >= sequence.length) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    const selection = form.buttons.findIndex((b) => b.label.includes(sequence[state.index]));
    if (selection < 0) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    state.index += 1;
    return { canceled: false, selection };
  });
}

await test("音量はスライダーで変えられる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  // 「（自分だけ）」の行と取り違えないよう、コロンまで込みで指す。
  pressByLabelWithSlider(["音量などの設定", "1つずつ変える", "ジュークボックスの音量:"], 30);
  await settle(openMainMenu(player, block, uiCatalog()));

  const modal = lastModal();
  assert.ok(modal, "スライダーが出ること");
  assert.equal(modal.controls[0].type, "slider");
  assert.equal(modal.controls[0].valueStep, 10, "10% 刻み");
  assert.equal(modal.controls[0].defaultValue, 100, "現在値が初期値になる");

  assert.equal(settingsModule.getJukeboxVolume(DIM_ID, LOC), 0.3);
  assert.ok(player.messages.some((m) => m.includes("30%")));
});

await test("個人BGMの音量もスライダーで変えられる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  pressByLabelWithSlider(["音量などの設定", "1つずつ変える", "個人BGMの音量"], 70);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(settingsModule.getSoloVolume(player), 0.7);
});

await test("スライダーが使えない環境ではボタン選択に落ちる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  // server-ui の古い版（位置引数のスライダー）を模す
  breakModalSliders();
  try {
    pressByLabel(["音量などの設定", "ジュークボックスの音量", "50%"]);
    await settle(openMainMenu(player, block, uiCatalog()));
  } finally {
    restoreModalSliders();
  }

  assert.equal(settingsModule.getJukeboxVolume(DIM_ID, LOC), 0.5, "ボタンで設定できること");
  assert.ok(
    player.messages.some((m) => m.includes("50%")),
    "「開いても何も起きない」で終わらせない"
  );
});

await test("個人BGMの鳴らし方を切り替えられる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  pressByLabel(["音量などの設定", "1つずつ変える", "個人BGMの鳴らし方", "/music"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(settingsModule.getSoloMode(player), "music", "既定の playsound から切り替わる");
  assert.ok(player.messages.some((m) => m.includes("/music")));
});

await test("設定画面を閉じてもメニューが開き直され続けない", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  // 設定を開いたあと、次のフォームは閉じる
  pressByLabel(["音量などの設定"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.ok(formLog.length <= 3, `フォームが開き過ぎ: ${formLog.length} 回`);
});

await test("個人BGMのコマンドが失敗したらプレイヤーに理由を見せる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  player.runCommand = () => {
    throw new Error("command not allowed");
  };

  pressSequence(["個人BGMとして再生", "カテゴリA", "曲A1"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.ok(
    player.messages.some((m) => m.includes("個人BGMの再生に失敗")),
    "黙って無反応にしない"
  );
  assert.ok(player.messages.some((m) => m.includes("playsound")), "撃ったコマンドを見せる");
  assert.ok(player.messages.some((m) => m.includes("command not allowed")), "理由を見せる");
  assert.equal(player.actionBar, undefined, "失敗したのに再生中と表示しない");
});

// --- 混線とループ --------------------------------------------------------------

group("同一ブロックの取り合い（マルチ）");

function stopSoundCommands() {
  return commandLog.filter((e) => e.command.startsWith("stopsound"));
}

/** 別の曲。volumeEvents まで別物になるようカタログから組み直す。 */
const otherSong = () =>
  makeCatalog(
    [
      {
        id: "c",
        display_name: "カテゴリ",
        songs: [song({ id: "s2", display_name: "曲2", sound_event: "bgmjb.s2" })],
      },
    ],
    ["bgmjb.s2"]
  ).categories[0].songs[0];

await test("別の曲に差し替えると前の曲を必ず止める", () => {
  const block = setupBlock();
  requestJukeboxPlay(block, oneSong());
  advanceTicks(21); // 連打よけ（1秒）をまたぐ
  commandLog.length = 0;

  requestJukeboxPlay(block, otherSong());

  // 止めてから鳴らす順でなければ、新しい曲まで消える。
  assert.equal(commandLog.length, 2, commandLog.map((e) => e.command).join(" / "));
  assert.match(commandLog[0].command, /^stopsound @a\[.*\] bgmjb\.s1$/);
  assert.match(commandLog[1].command, /^playsound bgmjb\.s2 /);
});

await test("別のプレイヤーは1秒待たずに割り込める", () => {
  const block = setupBlock();
  const a = new FakePlayer("a");
  const b = new FakePlayer("b");

  assert.equal(requestJukeboxPlay(block, oneSong(), a).played, true);
  const second = requestJukeboxPlay(block, otherSong(), b);
  assert.equal(second.played, true, "後から押した人の操作を捨てない");
  assert.equal(getActiveSongId(DIM_ID, LOC), "s2");
  assert.ok(stopSoundCommands().length >= 1, "前の曲は止まっている");
});

await test("AC-13 は同じプレイヤーの連打には効いたまま", () => {
  const block = setupBlock();
  const a = new FakePlayer("a");

  assert.equal(requestJukeboxPlay(block, oneSong(), a).played, true);
  const second = requestJukeboxPlay(block, oneSong(), a);
  assert.equal(second.played, false);
  assert.equal(second.reason, "cooldown");
});

await test("ループの掛け直しでも前の音を止めてから鳴らす", () => {
  const block = setupBlock();
  requestJukeboxPlay(block, loopSong()); // 3 秒 = 60 ティック
  commandLog.length = 0;

  advanceTicks(61);

  assert.ok(stopSoundCommands().length >= 1, commandLog.map((e) => e.command).join(" / "));
  const first = commandLog.findIndex((e) => e.command.startsWith("stopsound"));
  const played = commandLog.findIndex((e) => e.command.startsWith("playsound"));
  assert.ok(first < played, "止める → 鳴らす の順");
});

await test("音量を下げていても、止めるのは実際に鳴らしたイベント名", async () => {
  const block = setupBlock();
  settingsModule.setJukeboxVolume(DIM_ID, LOC, 0.5);
  requestJukeboxPlay(block, leveledSong());

  const memory = await import("../../addon/BgmJukeboxBP/scripts/memory.js");
  assert.equal(
    memory.getJukeboxLastSoundEvent(DIM_ID, LOC),
    "bgmjb.s1.v50",
    "素の名前を覚えると再読み込み後に止められない"
  );
});

group("ループの上書き");

await test("既定は曲データの loop に従う", () => {
  const settings = settingsModule;
  assert.equal(settings.resolveLoop(true, settings.getJukeboxLoopMode(DIM_ID, LOC)), true);
  assert.equal(settings.resolveLoop(false, settings.getJukeboxLoopMode(DIM_ID, LOC)), false);
});

await test("ブロックごとにループを上書きできる", () => {
  const block = setupBlock();
  settingsModule.setJukeboxLoopMode(DIM_ID, LOC, "on");

  // loop=false の曲でも鳴り終わりで掛け直される（10 秒 = 200 ティック）。
  requestJukeboxPlay(block, oneSong());
  advanceTicks(201);

  assert.equal(playSoundCommands().length, 2, "1回で終わらずループする");
  assert.equal(getActiveSongId(DIM_ID, LOC), "s1");
});

await test("ループしない側にも上書きできる", () => {
  const block = setupBlock();
  settingsModule.setJukeboxLoopMode(DIM_ID, LOC, "off");

  requestJukeboxPlay(block, loopSong());
  advanceTicks(120);

  assert.equal(playSoundCommands().length, 1, "loop 曲でも1回で終わる");
  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
});

await test("ループ設定は曲の切れ目で読み直す", () => {
  const block = setupBlock();
  requestJukeboxPlay(block, loopSong());
  // 鳴っている最中に「1回だけ」へ変更する。
  settingsModule.setJukeboxLoopMode(DIM_ID, LOC, "off");
  advanceTicks(120);

  assert.equal(playSoundCommands().length, 1, "途中で切らず、切れ目から効く");
});

await test("ループ設定はブロックごとに独立している", () => {
  const other = { x: 20, y: 64, z: 5 };
  settingsModule.setJukeboxLoopMode(DIM_ID, LOC, "on");
  assert.equal(settingsModule.getJukeboxLoopMode(DIM_ID, LOC), "on");
  assert.equal(settingsModule.getJukeboxLoopMode(DIM_ID, other), "default");
});

await test("既定に戻すと動的プロパティを残さない", () => {
  settingsModule.setJukeboxLoopMode(DIM_ID, LOC, "on");
  settingsModule.setJukeboxLoopMode(DIM_ID, LOC, "default");
  assert.equal(world.getDynamicPropertyIds().length, 0);
});

await test("個人BGMのループはプレイヤーごとに効く", () => {
  const player = new FakePlayer("p1");
  settingsModule.setSoloLoopMode(player, "on");

  playSolo(player, soloSong()); // loop=false の 10 秒の曲
  advanceTicks(201);

  const played = commandLog.filter((e) => e.command.startsWith("playsound"));
  assert.equal(played.length, 2, commandLog.map((e) => e.command).join(" / "));
});

await test("ループの選択肢は 曲ごと / 1回だけ / 常に の順で並ぶ", () => {
  assert.deepEqual(
    settingsModule.LOOP_CHOICES.map((c) => c.label),
    ["曲ごと", "1回だけ", "常に"]
  );
});

await test("ループは一発で選べる（何度も押さなくてよい）", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  // 設定を開いて「ループ」を選んで送るだけ。画面は 1 枚。
  pressBulkChoice("ループ", "常に");
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(settingsModule.getJukeboxLoopMode(DIM_ID, LOC), "on");
  assert.ok(player.messages.some((m) => m.includes("常に")), player.messages.join(" / "));
});

await test("ループの選択画面には全部の選択肢と現在値の印が出る", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  settingsModule.setJukeboxLoopMode(DIM_ID, LOC, "off");

  pressBulkSettings();
  await settle(openMainMenu(player, block, uiCatalog()));

  const loop = bulkControls().find((c) => c.label === "ループ");
  assert.deepEqual(loop.items, ["曲ごと", "1回だけ", "常に"]);
  assert.equal(loop.defaultValue, 1, "現在値が最初から選ばれている");
});

await test("1回だけも直接選べる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  pressBulkChoice("ループ", "1回だけ");
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(settingsModule.getJukeboxLoopMode(DIM_ID, LOC), "off");
});

await test("設定メニューで個人BGMのループを切り替えられる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  pressBulkChoice("個人BGMのループ", "常に");
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(settingsModule.getSoloLoopMode(player), "on");
});

// --- 到達半径・連続再生・音量0 --------------------------------------------------

group("到達半径");

await test("既定は 16 ブロックで、コマンドの音量引数も 1.0", () => {
  const block = setupBlock();
  requestJukeboxPlay(block, oneSong());
  assert.match(playSoundCommands()[0].command, /r=16\] 10\.5 64\.5 -2\.5 1\.0 /);
});

await test("半径を広げるとセレクタと音量引数の両方が変わる", () => {
  const block = setupBlock();
  settingsModule.setJukeboxRadius(DIM_ID, LOC, 64);
  requestJukeboxPlay(block, oneSong());

  // セレクタだけ広げてもコマンドは届くが音は減衰しきって聞こえない。
  // 音量引数が「聞こえる距離」なので、両方そろえる必要がある。
  assert.match(playSoundCommands()[0].command, /r=64\] 10\.5 64\.5 -2\.5 4\.0 /);
});

await test("音量を下げても半径ぶんの倍率は保たれる", () => {
  const block = setupBlock();
  settingsModule.setJukeboxRadius(DIM_ID, LOC, 32);
  settingsModule.setJukeboxVolume(DIM_ID, LOC, 0.5);
  requestJukeboxPlay(block, leveledSong());

  // 音量は .v50 のイベント側で下げるので、コマンド引数は半径ぶんだけ。
  const command = playSoundCommands()[0].command;
  assert.match(command, /^playsound bgmjb\.s1\.v50 /);
  assert.match(command, /r=32\] 10\.5 64\.5 -2\.5 2\.0 /);
});

await test("停止も同じ半径で撃つ", () => {
  const block = setupBlock();
  settingsModule.setJukeboxRadius(DIM_ID, LOC, 32);
  requestJukeboxPlay(block, oneSong());
  commandLog.length = 0;

  stopJukeboxModule.stopJukebox(block.dimension, LOC);
  assert.ok(
    commandLog.some((e) => e.command.includes("r=32]") && e.command.startsWith("stopsound")),
    commandLog.map((e) => e.command).join(" / ")
  );
});

await test("半径はスライダーで 4 刻みに決められる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  pressByLabelWithSlider(["音量などの設定", "1つずつ変える", "聞こえる範囲"], 44);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(settingsModule.getJukeboxRadius(DIM_ID, LOC), 44);
  assert.ok(player.messages.some((m) => m.includes("44 ブロック")), player.messages.join(" / "));
});

await test("スライダーが使えない環境では代表値のボタンに落ちる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  breakModalSliders();
  try {
    pressByLabel(["音量などの設定", "聞こえる範囲", "32 ブロック"]);
    await settle(openMainMenu(player, block, uiCatalog()));
  } finally {
    restoreModalSliders();
  }
  assert.equal(settingsModule.getJukeboxRadius(DIM_ID, LOC), 32);
});

await test("範囲外や刻みからずれた値は丸める", () => {
  const clamp = settingsModule.clampRadius;
  assert.equal(clamp(0), 4, "下限に寄せる");
  assert.equal(clamp(999), 64, "上限に寄せる");
  assert.equal(clamp(30), 32, "刻みに合わせる");
  assert.equal(clamp("x"), 16, "数値でなければ既定");
});

await test("代表値以外からでもボタンで切り替えられる", () => {
  const next = settingsModule.nextRadius;
  assert.equal(next(8), 16);
  assert.equal(next(64), 8);
  assert.equal(next(44), 64, "スライダーで決めた値からは次に大きい代表値へ");
});

await test("ループなどの選択肢はドロップダウン（つまみにしない）", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  pressBulkSettings();
  await settle(openMainMenu(player, block, uiCatalog()));

  // 値の大小に意味が無い選択肢はつまみにしない。並びがそのまま選択肢になる。
  const loop = bulkControls().find((c) => c.label === "ループ");
  assert.equal(loop.type, "dropdown");
  assert.deepEqual(loop.items, ["曲ごと", "1回だけ", "常に"]);
  assert.ok(
    !bulkControls().some((c) => c.type === "slider" && c.label.includes("ループ")),
    "ループをつまみにしない"
  );
});

group("範囲外へ出た人にも停止を届ける");

await test("鳴っているあいだに範囲内にいた人へ個別に停止を撃つ", () => {
  const block = setupBlock();
  const dimension = block.dimension;
  const listener = new FakePlayer("listener");
  dimension.addPlayer(listener, { x: 10, y: 64, z: -3 }); // ブロックのすぐ横

  requestJukeboxPlay(block, oneSong());
  // 曲の途中で遠くへ移動する。@a[r=16] では届かなくなる位置。
  listener.location = { x: 500, y: 64, z: 500 };
  advanceTicks(40);

  commandLog.length = 0;
  stopJukeboxModule.stopJukebox(dimension, LOC);

  assert.ok(
    commandLog.some(
      (e) => e.target === "player:listener" && e.command === "stopsound @s bgmjb.s1"
    ),
    commandLog.map((e) => `${e.target}:${e.command}`).join(" / ")
  );
});

await test("聞き手が取れない環境でも半径での停止は撃つ", () => {
  const block = setupBlock();
  const dimension = block.dimension;
  dimension.getPlayers = () => {
    throw new Error("not supported");
  };

  requestJukeboxPlay(block, oneSong());
  commandLog.length = 0;
  stopJukeboxModule.stopJukebox(dimension, LOC);

  assert.ok(commandLog.some((e) => e.command.startsWith("stopsound @a[")));
});

group("音量 0%");

await test("ジュークボックスは音量 0% では鳴らさない", () => {
  const block = setupBlock();
  settingsModule.setJukeboxVolume(DIM_ID, LOC, 0);

  const result = requestJukeboxPlay(block, oneSong());
  assert.equal(result.played, false);
  assert.equal(result.reason, "muted");
  assert.equal(playSoundCommands().length, 0, "段階イベントの無い経路に落とさない");
  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
});

await test("個人BGMも音量 0% では鳴らさない", () => {
  const player = new FakePlayer("p1");
  settingsModule.setSoloVolume(player, 0);

  const result = playSolo(player, oneSong());
  assert.equal(result.played, false);
  assert.equal(result.reason, "muted");
  assert.equal(getActiveSoloSongId("p1"), undefined);
});

await test("0% で再生しようとすると理由を伝える", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  settingsModule.setJukeboxVolume(DIM_ID, LOC, 0);

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A1"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.ok(
    player.messages.some((m) => m.includes("音量が 0%")),
    player.messages.join(" / ")
  );
});

group("連続再生");

const playlistCatalog = () => uiCatalog().categories[0].songs;

await test("既定（選んだ曲だけ）では次の曲へ進まない", () => {
  assert.equal(pickNextSong(playlistCatalog(), "a1", "off"), undefined);
});

await test("順番モードは次の曲、最後なら先頭へ戻る", () => {
  const songs = playlistCatalog();
  assert.equal(pickNextSong(songs, "a1", "sequence").id, "a2");
  assert.equal(pickNextSong(songs, "a3", "sequence").id, "a1");
});

await test("ランダムモードは今の曲を選ばない", () => {
  const songs = playlistCatalog();
  for (const roll of [0, 0.5, 0.999]) {
    const next = pickNextSong(songs, "a2", "shuffle", () => roll);
    assert.notEqual(next.id, "a2", `roll=${roll}`);
  }
});

await test("曲が1つしか無ければランダムでもそれを返す", () => {
  const songs = playlistCatalog().slice(0, 1);
  assert.equal(pickNextSong(songs, "a1", "shuffle").id, "a1");
});

await test("鳴り終わるとカテゴリの次の曲へ進む", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  settingsModule.setPlaylistMode(DIM_ID, LOC, "sequence");

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A1"]);
  await settle(openMainMenu(player, block, uiCatalog()));
  assert.equal(getActiveSongId(DIM_ID, LOC), "a1");

  advanceTicks(201); // 10 秒の曲
  assert.equal(getActiveSongId(DIM_ID, LOC), "a2", "次の曲へ進む");
  assert.match(playSoundCommands()[1].command, /^playsound bgmjb\.s2 /);
});

await test("連続再生はループ設定より優先する", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  settingsModule.setPlaylistMode(DIM_ID, LOC, "sequence");
  settingsModule.setJukeboxLoopMode(DIM_ID, LOC, "on");

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A1"]);
  await settle(openMainMenu(player, block, uiCatalog()));
  advanceTicks(201);

  assert.equal(getActiveSongId(DIM_ID, LOC), "a2", "同じ曲を繰り返さない");
});

await test("連続再生でも前の曲を止めてから次を鳴らす", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  settingsModule.setPlaylistMode(DIM_ID, LOC, "sequence");

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A1"]);
  await settle(openMainMenu(player, block, uiCatalog()));
  commandLog.length = 0;
  advanceTicks(201);

  const stopIndex = commandLog.findIndex((e) => e.command.startsWith("stopsound"));
  const playIndex = commandLog.findIndex((e) => e.command.startsWith("playsound"));
  assert.ok(stopIndex >= 0 && stopIndex < playIndex, commandLog.map((e) => e.command).join(" / "));
});

await test("連続再生も一発で選べる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  pressBulkChoice("連続再生", "カテゴリからランダム");
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(settingsModule.getPlaylistMode(DIM_ID, LOC), "shuffle");
});

group("プレイリスト（自分で組んだ曲順）");

// プレイリストの肝は**カテゴリを跨げる**ことなので、カテゴリ 2 つで試す
// （uiCatalog は 1 カテゴリしか無く、跨いだかどうかを確かめられない）。
const listCatalog = () =>
  makeCatalog(
    [
      {
        id: "a",
        display_name: "カテゴリA",
        songs: [
          song({ id: "a1", display_name: "曲A1" }),
          song({ id: "a2", display_name: "曲A2", sound_event: "bgmjb.s2" }),
          song({ id: "a3", display_name: "曲A3", sound_event: "bgmjb.s3" }),
        ],
      },
      {
        id: "b",
        display_name: "カテゴリB",
        songs: [song({ id: "b1", display_name: "曲B1", sound_event: "bgmjb.s4" })],
      },
    ],
    ["bgmjb.s1", "bgmjb.s2", "bgmjb.s3", "bgmjb.s4"]
  );

await test("曲 id を並べて保存し、読み出せる", () => {
  setupBlock();
  settingsModule.setPlaylistSongIds(DIM_ID, LOC, ["b1", "a3", "a1"]);
  assert.deepEqual(settingsModule.getPlaylistSongIds(DIM_ID, LOC), ["b1", "a3", "a1"]);
});

await test("同じ曲は二重に入らない", () => {
  // 入れても「次の曲」の探し方が最初の 1 つしか見ないので、
  // 入れた本人に説明できない動きになる。
  setupBlock();
  const saved = settingsModule.setPlaylistSongIds(DIM_ID, LOC, ["a1", "a2", "a1"]);
  assert.deepEqual(saved, ["a1", "a2"]);
});

await test("上限を超えたぶんは切り捨てる", () => {
  setupBlock();
  const many = Array.from({ length: MAX_PLAYLIST_LENGTH + 10 }, (_v, i) => `x${i}`);
  const saved = settingsModule.setPlaylistSongIds(DIM_ID, LOC, many);
  assert.equal(saved.length, MAX_PLAYLIST_LENGTH);
});

await test("空にすると記録そのものを消す", () => {
  setupBlock();
  settingsModule.setPlaylistSongIds(DIM_ID, LOC, ["a1"]);
  settingsModule.setPlaylistSongIds(DIM_ID, LOC, []);
  assert.deepEqual(settingsModule.getPlaylistSongIds(DIM_ID, LOC), []);
});

await test("パックから消えた曲は落として解決する", () => {
  // パックを作り直して曲が消えると id だけが残る。そのまま鳴らそうとすると
  // 「未定義のサウンドイベント」になる。
  const catalog = listCatalog();
  const resolved = settingsModule.resolvePlaylist(catalog, ["a2", "存在しない", "b1"]);
  assert.deepEqual(
    resolved.map((s) => s.id),
    ["a2", "b1"]
  );
});

await test("プレイリスト順は組んだ順に進む（カテゴリを跨ぐ）", () => {
  const catalog = listCatalog();
  const songs = settingsModule.resolvePlaylist(catalog, ["b1", "a1"]);
  assert.equal(pickNextSong(songs, "b1", "custom").id, "a1");
  assert.equal(pickNextSong(songs, "a1", "custom").id, "b1", "最後なら先頭へ戻る");
});

await test("プレイリストのランダムも今の曲を選ばない", () => {
  const catalog = listCatalog();
  const songs = settingsModule.resolvePlaylist(catalog, ["a1", "a2", "b1"]);
  for (const roll of [0, 0.5, 0.999]) {
    assert.notEqual(pickNextSong(songs, "a2", "custom_shuffle", () => roll).id, "a2");
  }
});

await test("プレイリストが空ならカテゴリ順に倒す", () => {
  // モードだけ変えて組み忘れた人が「鳴らして戻ってこない」状態にならないように。
  setupBlock();
  const fallback = playlistCatalog();
  playbackModule.setCatalog(listCatalog());
  const upcoming = playbackModule.playlistFor(DIM_ID, LOC, "custom", fallback);
  assert.equal(upcoming, fallback);
});

await test("プレイリストがあればそちらを使う", () => {
  setupBlock();
  playbackModule.setCatalog(listCatalog());
  settingsModule.setPlaylistSongIds(DIM_ID, LOC, ["b1", "a3"]);
  const upcoming = playbackModule.playlistFor(DIM_ID, LOC, "custom", playlistCatalog());
  assert.deepEqual(
    upcoming.map((s) => s.id),
    ["b1", "a3"]
  );
});

await test("連続再生が off ならプレイリストは見ない", () => {
  setupBlock();
  playbackModule.setCatalog(listCatalog());
  settingsModule.setPlaylistSongIds(DIM_ID, LOC, ["b1"]);
  const fallback = playlistCatalog();
  assert.equal(playbackModule.playlistFor(DIM_ID, LOC, "off", fallback), fallback);
});

await test("プレイリストの記録もブロック単位の一覧に入っている", () => {
  // 足し忘れると、ブロックを壊してもそのキーだけワールドに残り続ける。
  assert.ok(
    JUKEBOX_BLOCK_KEY_PREFIXES.includes("bgmjb:plst|"),
    JUKEBOX_BLOCK_KEY_PREFIXES.join(" / ")
  );
});

await test("ブロックを壊すとプレイリストも消える", () => {
  const block = setupBlock();
  settingsModule.setPlaylistSongIds(DIM_ID, LOC, ["a1", "a2"]);
  onJukeboxRemoved(block.dimension, LOC);
  assert.deepEqual(settingsModule.getPlaylistSongIds(DIM_ID, LOC), []);
});

await test("鳴り終わるとプレイリストの次の曲へ進む", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  playbackModule.setCatalog(listCatalog());
  settingsModule.setPlaylistSongIds(DIM_ID, LOC, ["a1", "b1"]);
  settingsModule.setPlaylistMode(DIM_ID, LOC, "custom");

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A1"]);
  await settle(openMainMenu(player, block, listCatalog()));
  assert.equal(getActiveSongId(DIM_ID, LOC), "a1");

  advanceTicks(201); // 10 秒の曲
  assert.equal(getActiveSongId(DIM_ID, LOC), "b1", "カテゴリを跨いで次へ進む");
});

group("プレイヤーの退出");

await test("抜けたプレイヤーの個人BGMのタイマーが残らない", () => {
  const player = new FakePlayer("gone");
  settingsModule.setSoloLoopMode(player, "on");
  playSolo(player, oneSong());
  assert.ok(pendingTimerCount() > 0);

  onPlayerLeft("gone");

  assert.equal(getActiveSoloSongId("gone"), undefined);
  assert.equal(pendingTimerCount(), 0, "タイマーが回り続けない");
});

await test("抜けたプレイヤーは聞き手の記録からも外れる", () => {
  const block = setupBlock();
  const dimension = block.dimension;
  const listener = new FakePlayer("gone");
  dimension.addPlayer(listener, LOC);

  requestJukeboxPlay(block, oneSong());
  onPlayerLeft("gone");

  commandLog.length = 0;
  stopJukeboxModule.stopJukebox(dimension, LOC);
  assert.ok(
    !commandLog.some((e) => e.target === "player:gone"),
    "居ない相手にコマンドを撃たない"
  );
});

// --- 名前 ----------------------------------------------------------------------

group("ジュークボックスの名前");

/** 入力欄（textField）が出たら指定の文字列を返す応答器。 */
function pressByLabelWithText(sequence, text) {
  const state = { index: 0 };
  setFormResponder((form) => {
    if (isSettingsModal(form)) return replySettingsModal(form, sequence, state);
    if (form.controls) {
      return { canceled: false, formValues: [text] };
    }
    if (state.index >= sequence.length) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    const selection = form.buttons.findIndex((b) => b.label.includes(sequence[state.index]));
    if (selection < 0) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    state.index += 1;
    return { canceled: false, selection };
  });
}

await test("フォーマットコード・改行・長すぎる名前は落とす", () => {
  const clean = settingsModule.sanitizeJukeboxName;
  assert.equal(clean("§c赤い名前"), "赤い名前", "§ は表示を壊すので通さない");
  assert.equal(clean("  余白  "), "余白");
  assert.equal(clean("改行\n入り"), "改行 入り");
  assert.equal(clean("あ".repeat(40)).length, 24);
  assert.equal(clean(undefined), "");
  assert.equal(clean("   "), "");
});

await test("設定から名前を付けられる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  pressByLabelWithText(["音量などの設定", "名前"], "酒場のBGM");
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(settingsModule.getJukeboxName(DIM_ID, LOC), "酒場のBGM");
  assert.ok(
    player.messages.some((m) => m.includes("酒場のBGM")),
    player.messages.join(" / ")
  );
});

await test("空のまま決定すると名前が消える", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  settingsModule.setJukeboxName(DIM_ID, LOC, "古い名前");

  pressByLabelWithText(["音量などの設定", "名前"], "   ");
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(settingsModule.getJukeboxName(DIM_ID, LOC), undefined);
});

await test("名前はメインメニューに出る", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  settingsModule.setJukeboxName(DIM_ID, LOC, "酒場のBGM");

  pressByLabel([]);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.ok(formLog[0].body.includes("酒場のBGM"), formLog[0].body);
});

await test("設定ボタンには現在の名前が出る", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  settingsModule.setJukeboxName(DIM_ID, LOC, "酒場のBGM");

  pressBulkSettings();
  await settle(openMainMenu(player, block, uiCatalog()));

  // 行の順番が変わっても壊れないよう、位置ではなく内容で確かめる。
  const targets = bulkControls().find((c) => c.label === "ほかの設定を開く").items;
  assert.ok(
    targets.some((i) => i.includes("名前: 酒場のBGM")),
    targets.join(" / ")
  );
});

await test("入力欄を開けなければコマンドの逃げ道を案内する", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  let index = 0;
  const sequence = ["音量などの設定", "名前"];
  setFormResponder((form) => {
    if (form.controls) throw new Error("form unavailable");
    if (index >= sequence.length) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    const selection = form.buttons.findIndex((b) => b.label.includes(sequence[index]));
    if (selection < 0) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    index += 1;
    return { canceled: false, selection };
  });
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.ok(
    player.messages.some((m) => m.includes("/scriptevent bgmjb:name")),
    player.messages.join(" / ")
  );
});

await test("ブロックを壊すと名前も消える", () => {
  const block = setupBlock();
  settingsModule.setJukeboxName(DIM_ID, LOC, "酒場のBGM");

  onJukeboxRemoved(block.dimension, LOC);
  assert.equal(settingsModule.getJukeboxName(DIM_ID, LOC), undefined);
  assert.equal(world.getDynamicPropertyIds().length, 0, "キーを残さない");
});

// --- リモコン ------------------------------------------------------------------

group("リモコン (bgmjb:bgm_remote)");

const remoteModule = await import("../../addon/BgmJukeboxBP/scripts/remote.js");

const OTHER_LOC = { x: -40, y: 70, z: 12 };

/** リモコンを持たせたプレイヤー。ロアの書き込み可否は判定状態ごと初期化する。 */
function playerWithRemote(id = "p1") {
  remoteModule.resetRemoteStateForTesting();
  const player = new FakePlayer(id);
  player.setHeldItem(new FakeItemStack(ITEM_REMOTE_ID));
  return player;
}

function linkTo(player, location = LOC) {
  return remoteModule.setRemoteLink(player, DIM_ID, location);
}

await test("登録するとリモコン自身（ロア）に書かれる", () => {
  const player = playerWithRemote();
  const result = linkTo(player);

  assert.equal(result.perItem, true, "アイテム単位で持てたこと");
  const lore = player.getHeldItem().getLore();
  assert.ok(lore.some((line) => line.includes("10, 64, -3")), lore.join(" / "));
  assert.deepEqual(remoteModule.getRemoteLink(player), {
    dimensionId: DIM_ID,
    location: { x: 10, y: 64, z: -3 },
  });
});

await test("リモコン2本はそれぞれ別のジュークボックスを覚える", () => {
  const player = playerWithRemote();
  linkTo(player, LOC);

  player.selectedSlotIndex = 1;
  player.setHeldItem(new FakeItemStack(ITEM_REMOTE_ID));
  linkTo(player, OTHER_LOC);
  assert.deepEqual(remoteModule.getRemoteLink(player).location, { x: -40, y: 70, z: 12 });

  player.selectedSlotIndex = 0;
  assert.deepEqual(remoteModule.getRemoteLink(player).location, { x: 10, y: 64, z: -3 });
});

await test("アイテムに書けない環境ではプレイヤー単位に落ちる", () => {
  const player = playerWithRemote();
  player.container.readOnly = true; // setItem が黙って無視される環境

  const result = linkTo(player);
  assert.equal(result.perItem, false, "落ちたことを呼び出し側に伝える");
  assert.deepEqual(remoteModule.getRemoteLink(player), {
    dimensionId: DIM_ID,
    location: { x: 10, y: 64, z: -3 },
  });
});

await test("setItem が例外になる環境でもリンクできる", () => {
  const player = playerWithRemote();
  player.container.throwOnSet = true;

  const result = linkTo(player);
  assert.equal(result.perItem, false);
  assert.ok(remoteModule.getRemoteLink(player), "動的プロパティ側で読める");
});

await test("リンク解除でロアも控えも消える", () => {
  const player = playerWithRemote();
  linkTo(player);
  remoteModule.clearRemoteLink(player);

  assert.equal(remoteModule.getRemoteLink(player), undefined);
  assert.deepEqual(player.getHeldItem().getLore(), []);
});

await test("リモコンを持っていなければリンクは読めない", () => {
  remoteModule.resetRemoteStateForTesting();
  const player = new FakePlayer("p1");
  assert.equal(remoteModule.isHoldingRemote(player), false);
  assert.equal(remoteModule.getRemoteLink(player), undefined);
});

await test("壊れたロアはリンク無しとして扱う", () => {
  remoteModule.resetRemoteStateForTesting();
  const player = new FakePlayer("p1");
  player.setHeldItem(new FakeItemStack(ITEM_REMOTE_ID, ["§8bgmjb:こわれた", "§7ただの飾り"]));
  assert.equal(remoteModule.getRemoteLink(player), undefined);
});

await test("未リンクのメニューには個人BGMの操作だけが出る", () => {
  assert.deepEqual(
    buildRemoteMenuButtons({}).map((b) => b.id),
    ["play_solo", "stop_solo", "settings"]
  );
});

await test("リンク済みならジュークボックスの操作と解除が出る", () => {
  const ids = buildRemoteMenuButtons({
    link: { dimensionId: DIM_ID, location: LOC },
    jukeboxLastSong: { id: "a1", displayName: "曲A1" },
  }).map((b) => b.id);
  assert.deepEqual(ids, [
    "play_jukebox",
    "stop_jukebox",
    "again_jukebox",
    "fav_jukebox",
    "play_solo",
    "stop_solo",
    "settings",
    "unlink",
  ]);
});

await test("リモコンから離れたジュークボックスを再生できる", async () => {
  setupBlock();
  const player = playerWithRemote();
  linkTo(player);

  pressByLabel(["ジュークボックスで再生", "カテゴリA", "曲A2"]);
  await settle(openRemoteMenu(player, uiCatalog()));

  const played = playSoundCommands();
  assert.equal(played.length, 1, commandLog.map((e) => e.command).join(" / "));
  assert.equal(played[0].target, `dimension:${DIM_ID}`, "ブロック側の経路で鳴らす");
  assert.match(played[0].command, /^playsound bgmjb\.s2 @a\[x=10\.5,y=64\.5,z=-2\.5,r=16\]/);
});

await test("リモコンの停止はジュークボックスだけを止める", async () => {
  setupBlock();
  const player = playerWithRemote();
  linkTo(player);
  const catalog = uiCatalog();

  pressByLabel(["個人BGMを再生", "カテゴリA", "曲A1"]);
  await settle(openRemoteMenu(player, catalog));
  pressByLabel(["ジュークボックスで再生", "カテゴリA", "曲A2"]);
  await settle(openRemoteMenu(player, catalog));

  commandLog.length = 0;
  pressByLabel(["ジュークボックスを停止"]);
  await settle(openRemoteMenu(player, catalog));

  assert.ok(
    commandLog.some((e) => e.command.startsWith("stopsound @a[")),
    "ジュークボックスは止める"
  );
  assert.ok(
    !commandLog.some((e) => e.command.startsWith("music stop")),
    "個人BGMの停止は撃たない"
  );
  assert.equal(getActiveSoloSongId("p1"), "a1", "個人BGMは鳴り続ける");
});

await test("リモコンから個人BGMだけを止められる", async () => {
  setupBlock();
  const player = playerWithRemote();
  linkTo(player);
  const catalog = uiCatalog();

  pressByLabel(["個人BGMを再生", "カテゴリA", "曲A1"]);
  await settle(openRemoteMenu(player, catalog));

  commandLog.length = 0;
  pressByLabel(["個人BGMを停止"]);
  await settle(openRemoteMenu(player, catalog));

  assert.ok(commandLog.some((e) => e.command.startsWith("music stop")));
  assert.equal(getActiveSoloSongId("p1"), undefined);
});

await test("リンク先が読み込まれていなければ理由を伝える", async () => {
  const player = playerWithRemote();
  linkTo(player);
  world.getDimension(DIM_ID).markUnloaded(LOC);

  pressByLabel(["ジュークボックスで再生"]);
  await settle(openRemoteMenu(player, uiCatalog()));

  assert.ok(
    player.messages.some((m) => m.includes("読み込まれていません")),
    player.messages.join(" / ")
  );
  assert.equal(playSoundCommands().length, 0);
});

await test("リンク先が壊されていれば理由を伝える", async () => {
  const player = playerWithRemote();
  linkTo(player); // ブロックは置かない

  pressByLabel(["ジュークボックスで再生"]);
  await settle(openRemoteMenu(player, uiCatalog()));

  assert.ok(
    player.messages.some((m) => m.includes("ジュークボックスがありません")),
    player.messages.join(" / ")
  );
});

await test("未リンクでも個人BGMは再生できる", async () => {
  const player = playerWithRemote();

  pressByLabel(["個人BGMを再生", "カテゴリA", "曲A1"]);
  await settle(openRemoteMenu(player, uiCatalog()));

  assert.ok(
    commandLog.some((e) => e.target === "player:p1" && e.command.startsWith("playsound")),
    commandLog.map((e) => e.command).join(" / ")
  );
});

await test("未リンクの設定画面にジュークボックスの音量は出ない", async () => {
  const player = playerWithRemote();

  pressBulkSettings();
  await settle(openRemoteMenu(player, uiCatalog()));

  const targets = bulkControls().find((c) => c.label === "ほかの設定を開く").items;
  assert.ok(!targets.some((i) => i.includes("名前")), targets.join(" / "));

  // **並びがずれると、台の設定に自分の音量が書き込まれる。** まとめ画面は値を
  // 「並び順の配列」で受け取るので、台の行が消えたときに確実に消えていることが要る。
  const labels = bulkControls().map((c) => c.label);
  assert.ok(labels.length > 0, "まとめ画面が開いていない");
  for (const blockOnly of ["この台の音量", "聞こえる範囲", "レッドストーン", "曲間の間"]) {
    assert.ok(!labels.some((l) => l.includes(blockOnly)), `${blockOnly} が出ている: ${labels}`);
  }
  assert.ok(labels.some((l) => l.includes("個人BGMの音量")));
});

await test("未リンクでも「自分だけ」の音量は出る", async () => {
  const player = playerWithRemote();

  pressBulkSettings();
  await settle(openRemoteMenu(player, uiCatalog()));

  // どの台の音にも掛かる本人の設定なので、台を 1 つも登録していなくても要る。
  assert.ok(bulkControls().some((c) => c.label.includes("ジュークボックスの音量・自分だけ")));
});

await test("リンク済みならリモコンの設定からブロックの音量も変えられる", async () => {
  setupBlock();
  const player = playerWithRemote();
  linkTo(player);

  // 「（自分だけ）」の行と取り違えないよう、コロンまで込みで指す。
  pressByLabelWithSlider(["音量などの設定", "1つずつ変える", "ジュークボックスの音量:"], 30);
  await settle(openRemoteMenu(player, uiCatalog()));

  assert.equal(settingsModule.getJukeboxVolume(DIM_ID, LOC), 0.3);
});

await test("戻るボタンでリモコンのメニューに戻る", async () => {
  const player = playerWithRemote();

  pressByLabel(["個人BGMを再生", "戻る"]);
  await settle(openRemoteMenu(player, uiCatalog()));

  assert.equal(formLog.length, 3);
  assert.equal(formLog[2].title, "BGMリモコン");
});

await test("名前が無ければリモコンの表示は今までどおり座標", async () => {
  setupBlock();
  const player = playerWithRemote();
  linkTo(player);

  pressByLabel([]);
  await settle(openRemoteMenu(player, uiCatalog()));

  assert.equal(formLog[0].body, "リンク先: §f10, 64, -3 (overworld)");
  assert.ok(player.getHeldItem().getLore()[0].includes("10, 64, -3"));
});

await test("名前を付けるとリモコンの表示もロアも名前になる", async () => {
  setupBlock();
  const player = playerWithRemote();
  linkTo(player);
  // 登録の後で名前を付ける（ロアに焼いた表示が古くなるのが問題になる順序）。
  settingsModule.setJukeboxName(DIM_ID, LOC, "酒場のBGM");

  pressByLabel([]);
  await settle(openRemoteMenu(player, uiCatalog()));

  assert.ok(formLog[0].body.includes("酒場のBGM"), formLog[0].body);
  assert.ok(formLog[0].body.includes("10, 64, -3"), "座標も補足として残す");

  const lore = player.getHeldItem().getLore();
  assert.ok(lore[0].includes("酒場のBGM"), lore.join(" / "));
  assert.ok(lore[1].startsWith("§8bgmjb:"), "リンク先の行は保つ");
  assert.deepEqual(remoteModule.getRemoteLink(player).location, { x: 10, y: 64, z: -3 });
});

await test("登録時に名前が付いていればロアに名前を書く", () => {
  setupBlock();
  const player = playerWithRemote();
  settingsModule.setJukeboxName(DIM_ID, LOC, "酒場のBGM");

  remoteModule.setRemoteLink(player, DIM_ID, LOC, "酒場のBGM");
  assert.ok(player.getHeldItem().getLore()[0].includes("酒場のBGM"));
});

await test("リモコン経由でも名前を変えられる", async () => {
  setupBlock();
  const player = playerWithRemote();
  linkTo(player);

  pressByLabelWithText(["音量などの設定", "名前"], "遠くの酒場");
  await settle(openRemoteMenu(player, uiCatalog()));

  assert.equal(settingsModule.getJukeboxName(DIM_ID, LOC), "遠くの酒場");
});

await test("1本のリモコンに複数台を登録できる", () => {
  const player = playerWithRemote();
  linkTo(player, LOC);
  linkTo(player, OTHER_LOC);

  const links = remoteModule.getRemoteLinks(player);
  assert.equal(links.length, 2);
  // 直近に登録した台が操作対象になる。
  assert.deepEqual(links[0].location, { x: -40, y: 70, z: 12 });
});

await test("同じ台を登録し直しても増えない", () => {
  const player = playerWithRemote();
  linkTo(player, LOC);
  linkTo(player, OTHER_LOC);
  linkTo(player, LOC);

  const links = remoteModule.getRemoteLinks(player);
  assert.equal(links.length, 2);
  assert.deepEqual(links[0].location, { x: 10, y: 64, z: -3 }, "登録し直した台が先頭へ");
});

await test("登録は上限5台で、古いものから押し出される", () => {
  const player = playerWithRemote();
  let last;
  for (let i = 0; i < 6; i++) {
    last = remoteModule.setRemoteLink(player, DIM_ID, { x: i, y: 64, z: 0 });
  }
  assert.equal(last.replaced, true, "押し出したことを呼び出し側に伝える");
  const links = remoteModule.getRemoteLinks(player);
  assert.equal(links.length, 5);
  assert.equal(links.some((l) => l.location.x === 0), false, "一番古いものが消える");
});

await test("操作する台を選び直せる", async () => {
  setupBlock();
  const player = playerWithRemote();
  linkTo(player, LOC);
  linkTo(player, OTHER_LOC); // こちらが操作対象

  pressByLabel(["操作する台を選ぶ", "10, 64, -3"]);
  await settle(openRemoteMenu(player, uiCatalog()));

  assert.deepEqual(remoteModule.getRemoteLink(player).location, { x: 10, y: 64, z: -3 });
});

await test("1台だけなら選び直すボタンは出ない", () => {
  const ids = buildRemoteMenuButtons({
    link: { dimensionId: DIM_ID, location: LOC },
    linkCount: 1,
  }).map((b) => b.id);
  assert.equal(ids.indexOf("switch"), -1);
});

await test("複数登録しているときの解除は今の台だけ", async () => {
  const player = playerWithRemote();
  linkTo(player, LOC);
  linkTo(player, OTHER_LOC);

  pressByLabel(["この台のリンクを解除"]);
  await settle(openRemoteMenu(player, uiCatalog()));

  const links = remoteModule.getRemoteLinks(player);
  assert.equal(links.length, 1);
  assert.deepEqual(links[0].location, { x: 10, y: 64, z: -3 });
});

await test("リンクを解除するとメニューが未リンクの形に戻る", async () => {
  const player = playerWithRemote();
  linkTo(player);

  pressByLabel(["リンクを解除"]);
  await settle(openRemoteMenu(player, uiCatalog()));

  assert.equal(remoteModule.getRemoteLink(player), undefined);
  assert.ok(formLog[1].body.includes("未設定"), formLog[1].body);
});

// --- イベント配線 --------------------------------------------------------------

group("リモコンのイベント配線 (main.js)");

// main.js は読み込んだ時点でイベントを購読する。ここまでのテストが
// 二重に反応しないよう、購読はこのグループに入ってから行う。
const mainModule = await import("../../addon/BgmJukeboxBP/scripts/main.js");
resetMainPollState = mainModule.resetPollStateForTesting;

/** system.run で次ティックへ回された処理を消化する。 */
async function flush(ticks = 6) {
  for (let i = 0; i < ticks; i++) {
    await new Promise((resolve) => setImmediate(resolve));
    advanceTicks(1);
  }
  await new Promise((resolve) => setImmediate(resolve));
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

// main.js の連打よけはプレイヤー id で覚えるので、テストごとに別の id を使う。
await test("リモコンでジュークボックスを右クリックすると登録される", async () => {
  const block = setupBlock();
  const player = playerWithRemote("remote-link");
  pressByLabel([]); // 続けて開くメニューはそのまま閉じる

  const ev = interactEvent(block, player, ITEM_REMOTE_ID);
  world.beforeEvents.playerInteractWithBlock.emit(ev);
  assert.equal(ev.cancel, true, "手持ちのブロックを置いてしまわない");

  await flush();
  assert.ok(
    player.messages.some((m) => m.includes("リモコンを登録しました")),
    player.messages.join(" / ")
  );
  assert.deepEqual(remoteModule.getRemoteLink(player), {
    dimensionId: DIM_ID,
    location: { x: 10, y: 64, z: -3 },
  });
});

await test("リモコンを空中で使うとメニューが開く", async () => {
  const player = playerWithRemote("remote-air");
  pressByLabel([]);

  world.afterEvents.itemUse.emit({ itemStack: { typeId: ITEM_REMOTE_ID }, source: player });
  await flush();

  assert.ok(
    formLog.some((f) => f.title === "BGMリモコン"),
    formLog.map((f) => f.title).join(" / ")
  );
});

await test("しゃがんで足元を右クリックしてもメニューが開く", async () => {
  const player = playerWithRemote("remote-sneak");
  player.isSneaking = true;
  pressByLabel([]);

  const ground = world.getDimension(DIM_ID).getBlock({ x: 0, y: 60, z: 0 });
  const ev = interactEvent(ground, player, ITEM_REMOTE_ID);
  world.beforeEvents.playerInteractWithBlock.emit(ev);
  assert.equal(ev.cancel, true);

  await flush();
  assert.ok(formLog.some((f) => f.title === "BGMリモコン"));
});

await test("しゃがまずに他のブロックを触ってもリモコンは割り込まない", async () => {
  const player = playerWithRemote("remote-nosneak");
  pressByLabel([]);

  const ground = world.getDimension(DIM_ID).getBlock({ x: 0, y: 60, z: 0 });
  const ev = interactEvent(ground, player, ITEM_REMOTE_ID);
  world.beforeEvents.playerInteractWithBlock.emit(ev);

  await flush();
  assert.equal(ev.cancel, false, "チェストやドアを開けなくなってはいけない");
  assert.equal(formLog.length, 0);
});

await test("/scriptevent bgmjb:name でリモコンの登録先に名前を付けられる", async () => {
  setupBlock();
  const player = playerWithRemote("remote-name");
  linkTo(player);

  system.afterEvents.scriptEventReceive.emit({
    id: "bgmjb:name",
    message: "酒場のBGM",
    sourceEntity: player,
  });

  assert.equal(settingsModule.getJukeboxName(DIM_ID, LOC), "酒場のBGM");
  assert.ok(
    player.messages.some((m) => m.includes("リモコンの登録先")),
    player.messages.join(" / ")
  );
});

await test("/scriptevent bgmjb:name は引数なしで名前を消す", async () => {
  setupBlock();
  const player = playerWithRemote("remote-unname");
  linkTo(player);
  settingsModule.setJukeboxName(DIM_ID, LOC, "古い名前");

  system.afterEvents.scriptEventReceive.emit({
    id: "bgmjb:name",
    message: "",
    sourceEntity: player,
  });

  assert.equal(settingsModule.getJukeboxName(DIM_ID, LOC), undefined);
});

await test("対象が分からなければ名前の変更を断る", async () => {
  const player = new FakePlayer("remote-noname");

  system.afterEvents.scriptEventReceive.emit({
    id: "bgmjb:name",
    message: "どこの？",
    sourceEntity: player,
  });

  assert.ok(
    player.messages.some((m) => m.includes("対象が分かりません")),
    player.messages.join(" / ")
  );
});

// --- レッドストーン連動 --------------------------------------------------------
//
// main.js は runInterval で見張っているが、ハーネスはテストごとにタイマーを畳むので
// 見張り本体を直接呼ぶ。

/** 同梱サンプルカタログの最初の曲（main.js が読むのはこちら）。 */
const sampleSong = () => CATALOG.categories[0].songs[0];

async function rememberSong(location = LOC) {
  const memory = await import("../../addon/BgmJukeboxBP/scripts/memory.js");
  const s = sampleSong();
  memory.setJukeboxLastSong(DIM_ID, location, s.id, s.sound_event);
  return s;
}

await test("レッドストーン連動は既定で無効", async () => {
  const block = setupBlock();
  await rememberSong();
  block.dimension.setRedstonePower({ x: 11, y: 64, z: -3 }, 15);

  mainModule.pollRedstone();
  mainModule.pollRedstone();

  assert.equal(playSoundCommands().length, 0, "設置しただけで勝手に鳴らない");
});

await test("信号が入ると前回の曲を鳴らし、切れると止まる", async () => {
  const block = setupBlock();
  const dimension = block.dimension;
  const song = await rememberSong();
  settingsModule.setRedstoneEnabled(DIM_ID, LOC, true);

  // 初回は今の状態を覚えるだけ。いきなり鳴らさない。
  dimension.setRedstonePower({ x: 11, y: 64, z: -3 }, 0);
  mainModule.pollRedstone();
  assert.equal(playSoundCommands().length, 0);

  dimension.setRedstonePower({ x: 11, y: 64, z: -3 }, 15);
  mainModule.pollRedstone();
  assert.equal(playSoundCommands().length, 1);
  assert.match(playSoundCommands()[0].command, new RegExp(`^playsound ${song.sound_event} `));

  commandLog.length = 0;
  dimension.setRedstonePower({ x: 11, y: 64, z: -3 }, 0);
  mainModule.pollRedstone();
  assert.ok(
    commandLog.some((e) => e.command.startsWith("stopsound")),
    commandLog.map((e) => e.command).join(" / ")
  );
});

await test("信号が入りっぱなしでも鳴らし直さない", async () => {
  const block = setupBlock();
  const dimension = block.dimension;
  await rememberSong();
  settingsModule.setRedstoneEnabled(DIM_ID, LOC, true);

  dimension.setRedstonePower({ x: 11, y: 64, z: -3 }, 0);
  mainModule.pollRedstone();
  dimension.setRedstonePower({ x: 11, y: 64, z: -3 }, 15);
  mainModule.pollRedstone();
  mainModule.pollRedstone();
  mainModule.pollRedstone();

  assert.equal(playSoundCommands().length, 1, "立ち上がりの1回だけ");
});

await test("最初から信号が入っていても、いきなり鳴り出さない", async () => {
  const block = setupBlock();
  await rememberSong();
  settingsModule.setRedstoneEnabled(DIM_ID, LOC, true);
  // ワールドを読み込み直した直後は、既にレバーが入っている台がありうる。
  // 初回の巡回を「立ち上がり」と読むと、触っていないのに一斉に鳴り出す。
  block.dimension.setRedstonePower({ x: 11, y: 64, z: -3 }, 15);

  mainModule.pollRedstone();

  assert.equal(playSoundCommands().length, 0);
});

await test("一度も再生していないブロックは信号が来ても鳴らない", async () => {
  const block = setupBlock();
  const dimension = block.dimension;
  settingsModule.setRedstoneEnabled(DIM_ID, LOC, true); // 前回の曲は無い

  dimension.setRedstonePower({ x: 11, y: 64, z: -3 }, 0);
  mainModule.pollRedstone();
  dimension.setRedstonePower({ x: 11, y: 64, z: -3 }, 15);
  mainModule.pollRedstone();

  assert.equal(playSoundCommands().length, 0);
});

await test("チャンク未読み込みのブロックは判定しない", async () => {
  setupBlock();
  await rememberSong();
  settingsModule.setRedstoneEnabled(DIM_ID, LOC, true);
  world.getDimension(DIM_ID).markUnloaded(LOC);

  mainModule.pollRedstone();
  mainModule.pollRedstone();

  assert.equal(playSoundCommands().length, 0);
});

await test("最後まで鳴らす設定なら、信号が切れても曲が終わるまで止まらない", () => {
  const block = setupBlock();
  const dimension = block.dimension;
  const song = loopSong(); // 3秒 = 60ティック、ループあり
  requestJukeboxPlay(block, song);
  settingsModule.setRedstoneEnabled(DIM_ID, LOC, true);
  settingsModule.setRedstoneFinishEnabled(DIM_ID, LOC, true);

  dimension.setRedstonePower({ x: 11, y: 64, z: -3 }, 15);
  mainModule.pollRedstone(); // 初回は現状の記録だけ

  commandLog.length = 0;
  dimension.setRedstonePower({ x: 11, y: 64, z: -3 }, 0);
  mainModule.pollRedstone(); // 立ち下がり。最後まで鳴らす設定なので即座には止めない

  assert.equal(
    commandLog.filter((e) => e.command.startsWith("stopsound")).length,
    0,
    "最後まで鳴らす設定なので即座には止めない: " + commandLog.map((e) => e.command).join(" / ")
  );
  assert.equal(getActiveSongId(DIM_ID, LOC), song.id, "曲は鳴り続けている");

  advanceTicks(61); // 曲が終わる

  assert.equal(getActiveSongId(DIM_ID, LOC), undefined, "曲が終わったら止まる（ループしない）");
});

await test("最後まで鳴らす設定で曲の途中に信号が戻れば、鳴らし直さずそのまま続ける", () => {
  const block = setupBlock();
  const dimension = block.dimension;
  const song = loopSong();
  requestJukeboxPlay(block, song);
  settingsModule.setRedstoneEnabled(DIM_ID, LOC, true);
  settingsModule.setRedstoneFinishEnabled(DIM_ID, LOC, true);

  dimension.setRedstonePower({ x: 11, y: 64, z: -3 }, 15);
  mainModule.pollRedstone();
  dimension.setRedstonePower({ x: 11, y: 64, z: -3 }, 0);
  mainModule.pollRedstone();

  commandLog.length = 0;
  dimension.setRedstonePower({ x: 11, y: 64, z: -3 }, 15);
  mainModule.pollRedstone();

  assert.equal(
    commandLog.length,
    0,
    "鳴り続けているので鳴らし直さない: " + commandLog.map((e) => e.command).join(" / ")
  );
  assert.equal(getActiveSongId(DIM_ID, LOC), song.id);

  // 印を取り消しただけなので、そのあと曲が終われば普通どおりループする。
  advanceTicks(61);
  assert.equal(getActiveSongId(DIM_ID, LOC), song.id, "ループする曲なので鳴り続ける");
});

await test("リモコンを持っていなければ従来どおりブロックのメニューが開く", async () => {
  const block = setupBlock();
  const player = new FakePlayer("remote-none");
  pressByLabel([]);

  const ev = interactEvent(block, player, undefined);
  world.beforeEvents.playerInteractWithBlock.emit(ev);
  assert.equal(ev.cancel, true);

  await flush();
  assert.equal(formLog[0].title, "BGMジュークボックス");
});

// --- お気に入り ----------------------------------------------------------------

group("お気に入り");

await test("登録⇄解除が切り替わる", () => {
  const player = new FakePlayer("p1");
  assert.equal(favoritesModule.isFavorite(player, "a1"), false);

  const added = favoritesModule.toggleFavorite(player, "a1");
  assert.deepEqual(added, { favorited: true });
  assert.equal(favoritesModule.isFavorite(player, "a1"), true);

  const removed = favoritesModule.toggleFavorite(player, "a1");
  assert.deepEqual(removed, { favorited: false });
  assert.equal(favoritesModule.isFavorite(player, "a1"), false);
});

await test("登録順を保つ", () => {
  const player = new FakePlayer("p1");
  favoritesModule.toggleFavorite(player, "a2");
  favoritesModule.toggleFavorite(player, "a1");
  assert.deepEqual(favoritesModule.getFavoriteSongIds(player), ["a2", "a1"]);
});

await test(`上限 ${MAX_FAVORITES} 曲を超えると追加できない`, () => {
  const player = new FakePlayer("p1");
  for (let i = 0; i < MAX_FAVORITES; i++) favoritesModule.toggleFavorite(player, `s${i}`);
  const result = favoritesModule.toggleFavorite(player, "overflow");
  assert.deepEqual(result, { favorited: false, full: true });
  assert.equal(favoritesModule.getFavoriteSongIds(player).length, MAX_FAVORITES);
});

await test("消えた曲はお気に入り一覧から落ちる", () => {
  const player = new FakePlayer("p1");
  favoritesModule.toggleFavorite(player, "a1");
  favoritesModule.toggleFavorite(player, "ghost");
  const resolved = favoritesModule.resolveFavorites(uiCatalog(), favoritesModule.getFavoriteSongIds(player));
  assert.deepEqual(resolved.map((s) => s.id), ["a1"]);
});

await test("removeFavorite は無ければ何もしない", () => {
  const player = new FakePlayer("p1");
  favoritesModule.toggleFavorite(player, "a1");
  favoritesModule.removeFavorite(player, "a2");
  assert.deepEqual(favoritesModule.getFavoriteSongIds(player), ["a1"]);
  favoritesModule.removeFavorite(player, "a1");
  assert.deepEqual(favoritesModule.getFavoriteSongIds(player), []);
});

await test("お気に入りが無ければ選ぶ入口は出ない", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  pressByLabel(["ジュークボックスとして再生"]);
  await settle(openMainMenu(player, block, uiCatalog()));
  assert.ok(!formLog[1].buttons.some((b) => b.includes("お気に入り")));
});

await test("お気に入りに入れると選ぶ入口が出て、選ぶと再生できる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  favoritesModule.toggleFavorite(player, "a2");

  pressByLabel(["ジュークボックスとして再生", "お気に入りから選ぶ", "曲A2", "再生"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(getActiveSongId(DIM_ID, LOC), "a2");
});

await test("お気に入り一覧からも外せる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  favoritesModule.toggleFavorite(player, "a2");

  pressByLabel(["ジュークボックスとして再生", "お気に入りから選ぶ", "曲A2", "外す"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(favoritesModule.isFavorite(player, "a2"), false);
});

await test("メインメニューから前回の曲をお気に入りに追加できる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A2"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  resetForms();
  pressByLabel(["お気に入りに追加"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(favoritesModule.isFavorite(player, "a2"), true);
  assert.ok(player.messages.some((m) => m.includes("お気に入りに追加しました")));
});

await test("もう一度押すと外れる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  favoritesModule.toggleFavorite(player, "a2");

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A2"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  resetForms();
  pressByLabel(["お気に入りから外す"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(favoritesModule.isFavorite(player, "a2"), false);
});

// --- 次の曲リクエストキュー ------------------------------------------------------

group("次の曲リクエストキュー");

await test("予約を追加・重複は拒否・上限で断る", () => {
  const first = settingsModule.enqueueSong(DIM_ID, LOC, "a1");
  assert.deepEqual(first, { ok: true, position: 1 });

  const duplicate = settingsModule.enqueueSong(DIM_ID, LOC, "a1");
  assert.deepEqual(duplicate, { ok: false, reason: "duplicate" });

  for (let i = 0; i < MAX_QUEUE_LENGTH - 1; i++) {
    settingsModule.enqueueSong(DIM_ID, LOC, `s${i}`);
  }
  const overflow = settingsModule.enqueueSong(DIM_ID, LOC, "overflow");
  assert.deepEqual(overflow, { ok: false, reason: "full" });
  assert.equal(settingsModule.getQueueSongIds(DIM_ID, LOC).length, MAX_QUEUE_LENGTH);
});

await test("先頭から取り出すと1件減る", () => {
  settingsModule.setQueueSongIds(DIM_ID, LOC, ["a1", "a2", "a3"]);
  assert.equal(settingsModule.popQueueSongId(DIM_ID, LOC), "a1");
  assert.deepEqual(settingsModule.getQueueSongIds(DIM_ID, LOC), ["a2", "a3"]);
});

await test("空なら undefined", () => {
  assert.equal(settingsModule.popQueueSongId(DIM_ID, LOC), undefined);
});

await test("再生中でなければ予約ボタンは出ない", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  pressByLabel([]);
  await settle(openMainMenu(player, block, uiCatalog()));
  assert.ok(!formLog[0].buttons.some((b) => b.includes("次に流す曲を予約")));
});

await test("再生中の台では予約でき、鳴り終わると予約が優先される", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  // 曲の切れ目での解決（予約・連続再生とも）は playback.js の catalogRef を見るので、
  // このテストの曲順とかみ合うカタログを明示的に差し込む（本番のカタログのままだと
  // 「曲A3」の id (a3) が存在せず、予約が黙って読み飛ばされる）。
  playbackModule.setCatalog(uiCatalog());
  settingsModule.setPlaylistMode(DIM_ID, LOC, "sequence"); // 予約の優先を確かめるため、あえて連続再生も有効にする

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A1"]);
  await settle(openMainMenu(player, block, uiCatalog()));
  assert.equal(getActiveSongId(DIM_ID, LOC), "a1");

  resetForms();
  pressByLabel(["次に流す曲を予約", "カテゴリA", "曲A3"]);
  await settle(openMainMenu(player, block, uiCatalog()));
  assert.ok(player.messages.some((m) => m.includes("予約しました")));
  // 予約しただけでは曲は切り替わらない。
  assert.equal(getActiveSongId(DIM_ID, LOC), "a1");

  advanceTicks(201); // 10 秒の曲が鳴り終わる
  // 連続再生（カテゴリを順番に＝a2）より予約（a3）が優先される。
  assert.equal(getActiveSongId(DIM_ID, LOC), "a3");

  advanceTicks(201);
  // 予約を使い切ったので、連続再生に戻る（a3 の次＝a1）。
  assert.equal(getActiveSongId(DIM_ID, LOC), "a1");
});

await test("消えた曲の予約は読み飛ばして次の予約を試す", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  playbackModule.setCatalog(uiCatalog());
  settingsModule.setQueueSongIds(DIM_ID, LOC, ["ghost", "a3"]);

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A1"]);
  await settle(openMainMenu(player, block, uiCatalog()));
  advanceTicks(201);

  assert.equal(getActiveSongId(DIM_ID, LOC), "a3");
});

await test("設定から予約を取り除ける", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  settingsModule.setQueueSongIds(DIM_ID, LOC, ["a1", "a2"]);

  pressByLabel(["音量などの設定", "予約待ちの曲を編集", "1. 曲A1"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.deepEqual(settingsModule.getQueueSongIds(DIM_ID, LOC), ["a2"]);
});

await test("ブロックを壊すと予約も消える", async () => {
  settingsModule.setQueueSongIds(DIM_ID, LOC, ["a1"]);
  const dimension = world.getDimension(DIM_ID);
  dimension.setBlockType(LOC, "minecraft:air");
  onJukeboxRemoved(dimension, LOC);
  assert.deepEqual(settingsModule.getQueueSongIds(DIM_ID, LOC), []);
});

// --- 投票で次の曲を決める --------------------------------------------------------

group("投票で次の曲を決める");

// castVote は「解決済みの曲」（catalog.songsById が返す形 = displayName がキャメルケース）を
// 受け取る。song() ヘルパーはカタログの生入力（display_name）用なので、ここでは通さない。
const votingSongs = () => uiCatalog().songsById;

/**
 * 勝者ハンドラを差し替え、テストが終わったら**必ず元へ戻す**。
 *
 * main.js は読み込み時に本物のハンドラ（実際に鳴らす処理）を登録している。
 * 戻し忘れると、以降の結合テストで「投票は締まるのに何も鳴らない」になる
 * （実際そうなって 1 件落ちた）。
 */
function withVoteWinnerHandler(fn, body) {
  const previous = votingModule.setVoteWinnerHandler(fn);
  try {
    body();
  } finally {
    votingModule.setVoteWinnerHandler(previous);
  }
}

await test("最初の投票で締め切りが始まる", () => {
  const player = new FakePlayer("p1");
  const a1 = votingSongs().get("a1");
  const result = votingModule.castVote(DIM_ID, LOC, player, a1);
  assert.equal(result.started, true);
  assert.deepEqual(result.tally, [{ songId: "a1", songName: "曲A1", count: 1 }]);
  assert.equal(votingModule.isVotingOpen(DIM_ID, LOC), true);
});

await test("2人目からは締め切りを増やさない（票だけ足す）", () => {
  const p1 = new FakePlayer("p1");
  const p2 = new FakePlayer("p2");
  const a1 = votingSongs().get("a1");
  const r1 = votingModule.castVote(DIM_ID, LOC, p1, a1);
  const r2 = votingModule.castVote(DIM_ID, LOC, p2, a1);
  assert.equal(r1.started, true);
  assert.equal(r2.started, false);
  assert.deepEqual(votingModule.voteTally(DIM_ID, LOC), [{ songId: "a1", songName: "曲A1", count: 2 }]);
});

await test("同じ人が投票し直すと前の票を上書きする（票を割らせない）", () => {
  const player = new FakePlayer("p1");
  const songs = votingSongs();
  votingModule.castVote(DIM_ID, LOC, player, songs.get("a1"));
  votingModule.castVote(DIM_ID, LOC, player, songs.get("a2"));
  const tally = votingModule.voteTally(DIM_ID, LOC);
  assert.equal(tally.length, 1);
  assert.equal(tally[0].songId, "a2");
});

await test("締め切ると一番多い曲で勝者が決まる", () => {
  const winners = [];
  withVoteWinnerHandler(
    (dimensionId, location, songId, voters, ranked) => {
      winners.push({ songId, voterCount: voters.length, ranked });
    },
    () => {
      const p1 = new FakePlayer("p1");
      const p2 = new FakePlayer("p2");
      const p3 = new FakePlayer("p3");
      const songs = votingSongs();
      votingModule.castVote(DIM_ID, LOC, p1, songs.get("a1"));
      votingModule.castVote(DIM_ID, LOC, p2, songs.get("a1"));
      votingModule.castVote(DIM_ID, LOC, p3, songs.get("a2"));

      advanceTicks(VOTE_WINDOW_TICKS);
      assert.equal(winners.length, 1);
      assert.equal(winners[0].songId, "a1");
      assert.equal(winners[0].voterCount, 3);
      assert.equal(votingModule.isVotingOpen(DIM_ID, LOC), false);
    }
  );
});

await test("同数なら注入した乱数で決める", () => {
  let winner;
  withVoteWinnerHandler(
    (dimensionId, location, songId) => {
      winner = songId;
    },
    () => {
      const p1 = new FakePlayer("p1");
      const p2 = new FakePlayer("p2");
      const songs = votingSongs();
      votingModule.castVote(DIM_ID, LOC, p1, songs.get("a1"), () => 0);
      votingModule.castVote(DIM_ID, LOC, p2, songs.get("a2"), () => 0);

      advanceTicks(VOTE_WINDOW_TICKS);
      // 同数2つのうち、乱数0なら並びの先頭（得票の多い順で同数なら投票順）。
      assert.equal(winner, "a1");
    }
  );
});

await test("抜けたプレイヤーの票は集計から外れる", () => {
  const winners = [];
  withVoteWinnerHandler(
    (dimensionId, location, songId) => winners.push(songId),
    () => {
      const p1 = new FakePlayer("p1");
      const p2 = new FakePlayer("p2");
      const songs = votingSongs();
      votingModule.castVote(DIM_ID, LOC, p1, songs.get("a1"));
      votingModule.castVote(DIM_ID, LOC, p2, songs.get("a2"));
      votingModule.onVoterLeft(p1.id);

      advanceTicks(VOTE_WINDOW_TICKS);
      assert.deepEqual(winners, ["a2"]);
    }
  );
});

await test("cancelVote で締め切り前に捨てられる", () => {
  const winners = [];
  withVoteWinnerHandler(
    (dimensionId, location, songId) => winners.push(songId),
    () => {
      const player = new FakePlayer("p1");
      votingModule.castVote(DIM_ID, LOC, player, votingSongs().get("a1"));
      assert.equal(votingModule.cancelVote(DIM_ID, LOC), true);

      advanceTicks(VOTE_WINDOW_TICKS);
      assert.deepEqual(winners, []);
      assert.equal(votingModule.cancelVote(DIM_ID, LOC), false, "もう無いものは false");
    }
  );
});

await test("投票なしの投票は何も起こさない", () => {
  votingModule.castVote(DIM_ID, LOC, new FakePlayer("p1"), votingSongs().get("a1"));
  votingModule.resetVotingState(); // 締め切り前にリセットしても例外にならない
  assert.equal(votingModule.isVotingOpen(DIM_ID, LOC), false);
});

group("投票（main.js 経由の結合テスト）");

await test("投票を有効にすると、曲を選んでもすぐには鳴らない", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");
  settingsModule.setVotingEnabled(DIM_ID, LOC, true);

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A1"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(playSoundCommands().length, 0, "投票なので即再生しない");
  assert.ok(player.messages.some((m) => m.includes("投票を受け付けました")));
});

await test("締め切ると一番多い曲がジュークボックスで実際に鳴る", async () => {
  const block = setupBlock();
  const p1 = new FakePlayer("p1");
  const p2 = new FakePlayer("p2");
  settingsModule.setVotingEnabled(DIM_ID, LOC, true);

  // **勝者を鳴らす main.js のハンドラは、main.js 自身が持つカタログ（同梱サンプル）で
  // 曲 id を解決する。** UI に渡すカタログを別物にすると、投票では選べても
  // 締め切ったときに「曲が見つからず何も鳴らない」になる（本番のカタログと UI の
  // カタログが同じであることが前提なので、テストでも同じものを渡す）。
  const catalog = buildCatalog(CATALOG, SOUND_EVENTS);

  pressSequence(["ジュークボックスとして再生", "サンプル: レコード", "Cat"]);
  await settle(openMainMenu(p1, block, catalog));
  pressSequence(["ジュークボックスとして再生", "サンプル: レコード", "Cat"]);
  await settle(openMainMenu(p2, block, catalog));

  advanceTicks(VOTE_WINDOW_TICKS);
  await flush();

  assert.equal(getActiveSongId(DIM_ID, LOC), "sample_cat");
  assert.match(playSoundCommands()[0].command, /^playsound record\.cat /);
  assert.ok(p1.messages.some((m) => m.includes("投票の結果")));
  assert.ok(p2.messages.some((m) => m.includes("投票の結果")));
});

await test("投票が無効なら、選んだ曲はすぐ鳴る（従来どおり）", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A1"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(getActiveSongId(DIM_ID, LOC), "a1");
});

await test("前回の曲をもう一度再生は投票を経由しない", async () => {
  const block = setupBlock();
  const player = new FakePlayer("p1");

  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A1"]);
  await settle(openMainMenu(player, block, uiCatalog()));
  settingsModule.setVotingEnabled(DIM_ID, LOC, true);

  advanceTicks(20); // FR-11 のクールダウンを明ける
  resetForms();
  commandLog.length = 0;
  pressSequence(["前回の曲"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(playSoundCommands().length, 1, "投票を挟まずすぐ鳴る");
});

await test("ブロックを壊すと進行中の投票も消える", async () => {
  const block = setupBlock();
  const dimension = block.dimension;
  const player = new FakePlayer("p1");
  settingsModule.setVotingEnabled(DIM_ID, LOC, true);

  // 投票中（=まだ何も鳴っていない）にする。既に鳴っている曲を選ぶと
  // chooseSong が投票へ回さないので、まずここで投票を1票入れておく。
  pressSequence(["ジュークボックスとして再生", "カテゴリA", "曲A1"]);
  await settle(openMainMenu(player, block, uiCatalog()));
  assert.equal(votingModule.isVotingOpen(DIM_ID, LOC), true);

  // main.js が購読している破壊イベントを実際に発火する
  // （playback.js の onJukeboxRemoved を直接呼ぶだけでは cancelVote まで届かない）。
  world.afterEvents.playerBreakBlock.emit({
    brokenBlockPermutation: { type: { id: BLOCK_ID } },
    dimension,
    block: { location: LOC },
  });
  assert.equal(votingModule.isVotingOpen(DIM_ID, LOC), false);
});

// --- 人ごとの発音・スピーカー・時刻天候・演出 --------------------------------------

group("人ごとの発音とスピーカー");

const memoryModule = await import("../../addon/BgmJukeboxBP/scripts/memory.js");
const SPEAKER_LOC = { x: 40, y: 64, z: -3 };

/** 音量段階つきの曲。人ごとに違うイベント名が選ばれることを見るのに要る。 */
function leveledCatalog() {
  return makeCatalog(
    [
      {
        id: "c",
        display_name: "カテゴリ",
        songs: [
          song({ id: "s1", display_name: "曲1" }),
          song({ id: "s2", display_name: "曲2", sound_event: "bgmjb.s2" }),
        ],
      },
    ],
    ["bgmjb.s1", "bgmjb.s1.v50", "bgmjb.s2"]
  );
}

function placePlayer(dimension, id, location) {
  return dimension.addPlayer(new FakePlayer(id), location);
}

await test("範囲内に人がいると、一括ではなく人ごとに撃つ", () => {
  const block = setupBlock();
  const catalog = leveledCatalog();
  placePlayer(block.dimension, "p1", { x: 11, y: 64, z: -3 });
  commandLog.length = 0;

  requestJukeboxPlay(block, catalog.categories[0].songs[0]);

  const plays = playSoundCommands();
  assert.equal(plays.length, 1, commandLog.map((e) => e.command).join(" / "));
  assert.equal(plays[0].target, "player:p1", "本人のコンテキストで撃つ");
  assert.match(plays[0].command, /^playsound bgmjb\.s1 @s 10\.5 64\.5 -2\.5 /);
});

await test("自分だけ音量を下げた人には別の音量段階で鳴る", () => {
  const block = setupBlock();
  const catalog = leveledCatalog();
  const loud = placePlayer(block.dimension, "loud", { x: 11, y: 64, z: -3 });
  const quiet = placePlayer(block.dimension, "quiet", { x: 12, y: 64, z: -3 });
  settingsModule.setPlayerJukeboxVolume(quiet, 0.5);
  commandLog.length = 0;

  requestJukeboxPlay(block, catalog.categories[0].songs[0]);

  const byTarget = new Map(playSoundCommands().map((e) => [e.target, e.command]));
  assert.match(byTarget.get(`player:${loud.id}`), /^playsound bgmjb\.s1 @s /);
  assert.match(byTarget.get(`player:${quiet.id}`), /^playsound bgmjb\.s1\.v50 @s /);
});

await test("自分だけ 0% にした人には鳴らず、他の人には鳴る", () => {
  const block = setupBlock();
  const catalog = leveledCatalog();
  placePlayer(block.dimension, "hearing", { x: 11, y: 64, z: -3 });
  const muted = placePlayer(block.dimension, "muted", { x: 12, y: 64, z: -3 });
  settingsModule.setPlayerJukeboxVolume(muted, 0);
  commandLog.length = 0;

  requestJukeboxPlay(block, catalog.categories[0].songs[0]);

  const targets = playSoundCommands().map((e) => e.target);
  assert.deepEqual(targets, ["player:hearing"]);
});

await test("止めるときは人ごとに、その人へ撃った名前で止める", () => {
  const block = setupBlock();
  const catalog = leveledCatalog();
  placePlayer(block.dimension, "loud", { x: 11, y: 64, z: -3 });
  const quiet = placePlayer(block.dimension, "quiet", { x: 12, y: 64, z: -3 });
  settingsModule.setPlayerJukeboxVolume(quiet, 0.5);
  requestJukeboxPlay(block, catalog.categories[0].songs[0]);
  commandLog.length = 0;

  stopJukeboxModule.stopJukebox(block.dimension, LOC);

  const stops = commandLog.filter((e) => e.command.startsWith("stopsound"));
  assert.ok(
    stops.some((e) => e.target === "player:quiet" && e.command.endsWith("bgmjb.s1.v50")),
    "素の名前で撃つと、下げていた人の音が止まらない: " + stops.map((e) => e.command).join(" / ")
  );
  assert.ok(stops.some((e) => e.target === "player:loud" && e.command.endsWith("bgmjb.s1")));
});

await test("スピーカーに繋ぐと、近いほうの座標から鳴る", () => {
  const block = setupBlock();
  const dimension = block.dimension;
  dimension.setBlockType(SPEAKER_LOC, "bgmjb:bgm_speaker");
  memoryModule.setSpeakerLink(DIM_ID, SPEAKER_LOC, `${DIM_ID}|10|64|-3`);
  settingsModule.setJukeboxRadius(DIM_ID, LOC, 64);

  const near = placePlayer(dimension, "near", { x: 11, y: 64, z: -3 });
  const far = placePlayer(dimension, "far", { x: 41, y: 64, z: -3 });
  commandLog.length = 0;

  requestJukeboxPlay(block, leveledCatalog().categories[0].songs[0]);

  const byTarget = new Map(playSoundCommands().map((e) => [e.target, e.command]));
  assert.match(byTarget.get(`player:${near.id}`), / @s 10\.5 64\.5 -2\.5 /, "本体から");
  assert.match(byTarget.get(`player:${far.id}`), / @s 40\.5 64\.5 -2\.5 /, "スピーカーから");
});

await test("別ディメンションのスピーカーは混ざらない", () => {
  const block = setupBlock();
  memoryModule.setSpeakerLink("minecraft:nether", SPEAKER_LOC, `${DIM_ID}|10|64|-3`);
  settingsModule.setJukeboxRadius(DIM_ID, LOC, 64);
  const player = placePlayer(block.dimension, "p1", { x: 41, y: 64, z: -3 });
  commandLog.length = 0;

  requestJukeboxPlay(block, leveledCatalog().categories[0].songs[0]);

  const command = playSoundCommands().find((e) => e.target === `player:${player.id}`).command;
  assert.match(command, / @s 10\.5 64\.5 -2\.5 /, "ネザーのスピーカーの座標から鳴ってはいけない");
});

await test("鳴っている最中にスピーカーを壊すと、そこの音符も音も止まる", () => {
  const block = setupBlock();
  const dimension = block.dimension;
  dimension.setBlockType(SPEAKER_LOC, "bgmjb:bgm_speaker");
  memoryModule.setSpeakerLink(DIM_ID, SPEAKER_LOC, `${DIM_ID}|10|64|-3`);
  settingsModule.setJukeboxRadius(DIM_ID, LOC, 64);

  const near = placePlayer(dimension, "near", { x: 11, y: 64, z: -3 });
  const far = placePlayer(dimension, "far", { x: 41, y: 64, z: -3 });
  requestJukeboxPlay(block, leveledCatalog().categories[0].songs[0]);

  // 壊す（破壊イベントの後始末と同じ）。
  dimension.setBlockType(SPEAKER_LOC, "minecraft:air");
  memoryModule.clearSpeakerMemory(DIM_ID, SPEAKER_LOC);
  particleLog.length = 0;
  commandLog.length = 0;

  advanceTicks(20); // 見張りの間隔

  assert.ok(
    !particleLog.some((p) => p.location.x === 40.5),
    "壊したスピーカーの位置に音符が出続けている"
  );
  const stops = commandLog.filter((e) => e.command.startsWith("stopsound"));
  assert.ok(
    stops.some((e) => e.target === `player:${far.id}`),
    "スピーカーから聞いていた人の音が止まっていない"
  );
  assert.ok(
    !stops.some((e) => e.target === `player:${near.id}`),
    "本体から聞いている人まで黙らせてはいけない"
  );
});

await test("スピーカーを壊しても、ジュークボックスの記録は消えない", () => {
  memoryModule.setSpeakerLink(DIM_ID, SPEAKER_LOC, `${DIM_ID}|10|64|-3`);
  settingsModule.setJukeboxVolume(DIM_ID, LOC, 0.5);

  memoryModule.clearSpeakerMemory(DIM_ID, SPEAKER_LOC);

  assert.equal(memoryModule.getSpeakerLink(DIM_ID, SPEAKER_LOC), undefined);
  assert.equal(settingsModule.getJukeboxVolume(DIM_ID, LOC), 0.5, "台の設定を巻き込まない");
});

await test("スピーカーの記録はジュークボックスの掃除で消されない", () => {
  memoryModule.setSpeakerLink(DIM_ID, SPEAKER_LOC, `${DIM_ID}|10|64|-3`);
  settingsModule.setJukeboxVolume(DIM_ID, LOC, 0.5);

  // 「どの座標にもジュークボックスが無い」状況で掃除を回す。
  memoryModule.sweepOrphanedJukeboxMemory(() => false, Number.MAX_SAFE_INTEGER);

  assert.equal(
    memoryModule.getSpeakerLink(DIM_ID, SPEAKER_LOC),
    `${DIM_ID}|10|64|-3`,
    "スピーカーの座標をジュークボックス用の一覧に混ぜると、ここで消える"
  );
});

await test("エリアBGM は距離減衰なしで鳴らし、止める名前もそちらで覚える", async () => {
  const block = setupBlock();
  const catalog = makeCatalog(
    [
      {
        id: "c",
        display_name: "カテゴリ",
        songs: [song({ id: "s1", solo_sound_event: "bgmjb.s1.solo" })],
      },
    ],
    ["bgmjb.s1", "bgmjb.s1.solo"]
  );
  settingsModule.setSensorMode(DIM_ID, LOC, "area");
  placePlayer(block.dimension, "p1", { x: 11, y: 64, z: -3 });
  commandLog.length = 0;

  requestJukeboxPlay(block, catalog.categories[0].songs[0]);

  const played = playSoundCommands()[0];
  assert.equal(played.target, "player:p1");
  // 最後の minimumVolume が音量と同値だと距離減衰が掛からない。
  assert.match(played.command, /^playsound bgmjb\.s1\.solo @s ~ ~ ~ 1\.0 1\.0 1\.0$/);

  const memory = await import("../../addon/BgmJukeboxBP/scripts/memory.js");
  assert.equal(
    memory.getJukeboxLastSoundEvent(DIM_ID, LOC),
    "bgmjb.s1.solo",
    "位置ありの名前を覚えると、再読み込み後に止められない"
  );
});

await test("getPlayers が使えない環境では従来どおり一括で撃つ", () => {
  const block = setupBlock();
  const dimension = block.dimension;
  const original = dimension.getPlayers;
  dimension.getPlayers = undefined;
  commandLog.length = 0;
  try {
    requestJukeboxPlay(block, leveledCatalog().categories[0].songs[0]);
  } finally {
    dimension.getPlayers = original;
  }

  const plays = playSoundCommands();
  assert.equal(plays.length, 1);
  assert.equal(plays[0].target, `dimension:${DIM_ID}`);
  assert.match(plays[0].command, /^playsound bgmjb\.s1 @a\[/);
});

group("時刻・天候で曲を変える");

await test("天気は時刻より優先される", () => {
  assert.equal(playbackModule.conditionFor(6000, false), "day");
  assert.equal(playbackModule.conditionFor(14000, false), "night");
  assert.equal(playbackModule.conditionFor(14000, true), "rain", "雨の夜は「雨」");
  assert.equal(playbackModule.conditionFor(6000, true), "rain");
});

await test("時刻が取れない環境では条件なしとして扱う", () => {
  assert.equal(playbackModule.conditionFor(undefined, false), undefined);
  // 天気だけ取れるなら、それは使える。
  assert.equal(playbackModule.conditionFor(undefined, true), "rain");
});

await test("曲の切れ目で、その時刻に割り当てた曲へ切り替わる", () => {
  const block = setupBlock();
  const catalog = leveledCatalog();
  playbackModule.setCatalog(catalog);
  settingsModule.setConditionSong(DIM_ID, LOC, "night", "s2");

  world.setTimeOfDay(6000); // 昼のうちに鳴らし始める
  requestJukeboxPlay(block, catalog.categories[0].songs[0]); // 10 秒 = 200 ティック
  assert.equal(getActiveSongId(DIM_ID, LOC), "s1");

  world.setTimeOfDay(14000); // 夜になった
  advanceTicks(201);

  assert.equal(getActiveSongId(DIM_ID, LOC), "s2", "切れ目で夜の曲へ移る");
});

await test("鳴っている曲は途中で切り替えない", () => {
  const block = setupBlock();
  const catalog = leveledCatalog();
  playbackModule.setCatalog(catalog);
  settingsModule.setConditionSong(DIM_ID, LOC, "night", "s2");

  world.setTimeOfDay(6000);
  requestJukeboxPlay(block, catalog.categories[0].songs[0]);
  world.setTimeOfDay(14000);
  advanceTicks(100); // まだ曲の途中

  assert.equal(getActiveSongId(DIM_ID, LOC), "s1", "夜になった瞬間に切ると「勝手に止まった」に見える");
});

await test("条件の曲が今の曲と同じなら、連続再生に奪われない", () => {
  const block = setupBlock();
  const catalog = leveledCatalog();
  playbackModule.setCatalog(catalog);
  settingsModule.setConditionSong(DIM_ID, LOC, "day", "s1");
  settingsModule.setPlaylistMode(DIM_ID, LOC, "sequence");
  settingsModule.setJukeboxLoopMode(DIM_ID, LOC, "on");

  world.setTimeOfDay(6000);
  requestJukeboxPlay(block, catalog.categories[0].songs[0], undefined, catalog.categories[0].songs);
  advanceTicks(201);

  assert.equal(getActiveSongId(DIM_ID, LOC), "s1", "昼はこの曲、と決めた台が勝手に次の曲へ進む");
});

await test("割り当てた曲がパックから消えていたら、従来どおりの動きに落ちる", () => {
  const block = setupBlock();
  const catalog = leveledCatalog();
  playbackModule.setCatalog(catalog);
  settingsModule.setConditionSong(DIM_ID, LOC, "day", "存在しない曲");
  settingsModule.setJukeboxLoopMode(DIM_ID, LOC, "on");

  world.setTimeOfDay(6000);
  requestJukeboxPlay(block, catalog.categories[0].songs[0]);
  advanceTicks(201);

  assert.equal(getActiveSongId(DIM_ID, LOC), "s1", "ループ設定どおりに鳴り続ける");
});

await test("条件は1つのキーにまとめて持ち、消すと消える", () => {
  settingsModule.setConditionSong(DIM_ID, LOC, "day", "s1");
  settingsModule.setConditionSong(DIM_ID, LOC, "night", "s2");
  assert.deepEqual(settingsModule.getConditionSongs(DIM_ID, LOC), { day: "s1", night: "s2" });

  settingsModule.setConditionSong(DIM_ID, LOC, "day", undefined);
  assert.deepEqual(settingsModule.getConditionSongs(DIM_ID, LOC), { night: "s2" });

  settingsModule.setConditionSong(DIM_ID, LOC, "night", undefined);
  assert.equal(settingsModule.hasConditionSongs(DIM_ID, LOC), false);
  // 既定に戻したらキーごと消えている（動的プロパティを太らせない規則）。
  assert.equal(
    world.getDynamicPropertyIds().some((id) => id.startsWith("bgmjb:cond|")),
    false
  );
});

group("演出（音符パーティクル）");

await test("鳴っているあいだ音符が出る", () => {
  const block = setupBlock();
  requestJukeboxPlay(block, leveledCatalog().categories[0].songs[0]);
  particleLog.length = 0;

  advanceTicks(20); // 見張りの間隔

  assert.ok(
    particleLog.some((p) => p.id === "minecraft:note_particle"),
    "音符が出ていない"
  );
});

await test("「出さない」にすると出ない", () => {
  const block = setupBlock();
  settingsModule.setParticleEnabled(DIM_ID, LOC, false);
  requestJukeboxPlay(block, leveledCatalog().categories[0].songs[0]);
  particleLog.length = 0;

  advanceTicks(20);

  assert.equal(particleLog.length, 0);
});

await test("パーティクルが出せない環境でも再生は続く", () => {
  const block = setupBlock();
  block.dimension.breakParticles(true);
  requestJukeboxPlay(block, leveledCatalog().categories[0].songs[0]);

  advanceTicks(20);

  assert.equal(getActiveSongId(DIM_ID, LOC), "s1", "演出の失敗で音を巻き込んではいけない");
});

// --- 人が近づいたら鳴らす（main.js の巡回） ----------------------------------------

group("人が近づいたら鳴らす");

/** 感知の巡回が見るのは「記録のあるブロック」なので、前回の曲を入れておく。 */
async function sensorBlock(mode = "near") {
  const block = setupBlock();
  const s = await rememberSong();
  settingsModule.setSensorMode(DIM_ID, LOC, mode);
  return { block, song: s };
}

await test("感知は既定で無効", async () => {
  const { block } = await sensorBlock("off");
  placePlayer(block.dimension, "sensor-off", { x: 11, y: 64, z: -3 });

  mainModule.pollSensors();
  mainModule.pollSensors();

  assert.equal(playSoundCommands().length, 0, "設置しただけで人影に反応してはいけない");
});

await test("人が入ると前回の曲が鳴り、離れると止まる", async () => {
  const { block, song: s } = await sensorBlock();
  const dimension = block.dimension;

  // 初回は今の状態を覚えるだけ。いきなり鳴らさない（レッドストーンと同じ作法）。
  mainModule.pollSensors();
  assert.equal(playSoundCommands().length, 0);

  const player = placePlayer(dimension, "sensor-in", { x: 11, y: 64, z: -3 });
  mainModule.pollSensors();
  assert.equal(playSoundCommands().length, 1);
  assert.match(playSoundCommands()[0].command, new RegExp(`playsound ${s.sound_event} `));

  commandLog.length = 0;
  dimension.removePlayer(player);
  mainModule.pollSensors();
  assert.ok(
    commandLog.some((e) => e.command.startsWith("stopsound")),
    commandLog.map((e) => e.command).join(" / ")
  );
});

await test("最初から人が中に居ても、いきなり鳴り出さない", async () => {
  const { block } = await sensorBlock();
  // ワールドを読み込み直した直後やスクリプト再起動直後は、既に人が範囲内に居る。
  // そこで初回の巡回をそのまま「入ってきた」と読むと、何もしていないのに
  // 全員の耳元で曲が鳴り出す。
  placePlayer(block.dimension, "sensor-already", { x: 11, y: 64, z: -3 });

  mainModule.pollSensors();

  assert.equal(playSoundCommands().length, 0);
});

await test("人が居続けても鳴らし直さない", async () => {
  const { block } = await sensorBlock();
  mainModule.pollSensors();
  placePlayer(block.dimension, "sensor-stay", { x: 11, y: 64, z: -3 });

  mainModule.pollSensors();
  mainModule.pollSensors();
  mainModule.pollSensors();

  assert.equal(playSoundCommands().length, 1, "入ってきた瞬間の1回だけ");
});

await test("一度も再生していない台は人が来ても鳴らない", () => {
  setupBlock();
  settingsModule.setSensorMode(DIM_ID, LOC, "near"); // 前回の曲は無い
  placePlayer(world.getDimension(DIM_ID), "sensor-nosong", { x: 11, y: 64, z: -3 });

  mainModule.pollSensors();
  mainModule.pollSensors();

  assert.equal(playSoundCommands().length, 0);
});

await test("「最後まで鳴らす」なら離れても即座には止めない", async () => {
  const { block } = await sensorBlock();
  const dimension = block.dimension;
  settingsModule.setRedstoneFinishEnabled(DIM_ID, LOC, true);

  mainModule.pollSensors();
  const player = placePlayer(dimension, "sensor-finish", { x: 11, y: 64, z: -3 });
  mainModule.pollSensors();
  commandLog.length = 0;

  dimension.removePlayer(player);
  mainModule.pollSensors();

  assert.equal(
    commandLog.filter((e) => e.command.startsWith("stopsound")).length,
    0,
    "レッドストーンと同じ設定を人の出入りにも効かせる"
  );
  assert.ok(getActiveSongId(DIM_ID, LOC) !== undefined, "曲はまだ鳴っている");
});

await test("チャンクが読み込まれていない台は判定しない", async () => {
  const { block } = await sensorBlock();
  placePlayer(block.dimension, "sensor-unloaded", { x: 11, y: 64, z: -3 });
  mainModule.pollSensors();
  commandLog.length = 0;

  block.dimension.markUnloaded(LOC);
  mainModule.pollSensors();
  block.dimension.markLoaded(LOC);

  assert.equal(playSoundCommands().length, 0, "読み込まれていないだけで鳴らしてはいけない");
});

// --- BGMディスク ----------------------------------------------------------------

group("BGMディスク");

const discModule = await import("../../addon/BgmJukeboxBP/scripts/disc.js");

function playerWithDisc(id, lore = []) {
  const player = new FakePlayer(id);
  player.setHeldItem(new FakeItemStack(ITEM_DISC_ID, lore));
  return player;
}

await test("鳴っている曲を空のディスクに焼ける", async () => {
  const block = setupBlock();
  const s = await rememberSong();
  const player = playerWithDisc("disc-burn");

  const ev = interactEvent(block, player, ITEM_DISC_ID);
  world.beforeEvents.playerInteractWithBlock.emit(ev);
  assert.equal(ev.cancel, true, "手持ちを置いてしまわない");
  await flush();

  assert.equal(discModule.getHeldDiscSongId(player), s.id, player.messages.join(" / "));
});

await test("曲入りのディスクでジュークボックスを右クリックするとその曲が鳴る", async () => {
  const block = setupBlock();
  const s = sampleSong();
  const player = playerWithDisc("disc-play", discModule.buildDiscLore(s.id, s.display_name));
  commandLog.length = 0;

  world.beforeEvents.playerInteractWithBlock.emit(interactEvent(block, player, ITEM_DISC_ID));
  await flush();

  assert.equal(playSoundCommands().length, 1, commandLog.map((e) => e.command).join(" / "));
  assert.match(playSoundCommands()[0].command, new RegExp(`playsound ${s.sound_event}`));
});

await test("空中で使うと個人BGMとして自分だけに鳴る", async () => {
  const s = sampleSong();
  const player = playerWithDisc("disc-air", discModule.buildDiscLore(s.id, s.display_name));
  commandLog.length = 0;

  world.afterEvents.itemUse.emit({ itemStack: { typeId: ITEM_DISC_ID }, source: player });
  await flush();

  assert.ok(
    commandLog.some((e) => e.target === "player:disc-air" && e.command.startsWith("playsound")),
    commandLog.map((e) => `${e.target} ${e.command}`).join(" / ")
  );
});

await test("しゃがんで空中で使うと曲が消えて空に戻る", async () => {
  const s = sampleSong();
  const player = playerWithDisc("disc-clear", discModule.buildDiscLore(s.id, s.display_name));
  player.isSneaking = true;

  world.afterEvents.itemUse.emit({ itemStack: { typeId: ITEM_DISC_ID }, source: player });
  await flush();

  assert.equal(discModule.getHeldDiscSongId(player), undefined);
});

await test("一度も再生していない台では焼くものが無いと案内する", async () => {
  const block = setupBlock();
  const player = playerWithDisc("disc-empty");

  world.beforeEvents.playerInteractWithBlock.emit(interactEvent(block, player, ITEM_DISC_ID));
  await flush();

  assert.equal(discModule.getHeldDiscSongId(player), undefined);
  assert.ok(player.messages.length > 0, "黙って何も起きないのが一番困る");
});

// --- 見た目とスピーカーの画面 -------------------------------------------------------

group("見た目とスピーカーの画面");

await test("見た目を選ぶとブロック状態が変わる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("style-1");

  pressBulkChoice("見た目", "黒");
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(block.dimension.getBlock(LOC).permutation.getState("bgmjb:style"), 1);
});

await test("見た目を変えられない環境では黙って戻らず知らせる", async () => {
  const block = setupBlock();
  block.throwOnSetPermutation = true;
  const player = new FakePlayer("style-fail");

  pressBulkChoice("見た目", "黒");
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.ok(
    player.messages.some((m) => m.includes("見た目")),
    player.messages.join(" / ")
  );
});

await test("スピーカーの画面に繋ぎ先が出て、解除できる", async () => {
  setupBlock();
  const dimension = world.getDimension(DIM_ID);
  dimension.setBlockType(SPEAKER_LOC, BLOCK_SPEAKER_ID);
  memoryModule.setSpeakerLink(DIM_ID, SPEAKER_LOC, `${DIM_ID}|10|64|-3`);
  const player = new FakePlayer("speaker-1");

  pressSequence(["リンクを解除"]);
  await settle(openSpeakerMenu(player, dimension, SPEAKER_LOC, uiCatalog()));

  assert.equal(memoryModule.getSpeakerLink(DIM_ID, SPEAKER_LOC), undefined);
});

await test("繋がっていないスピーカーには繋ぎ方が出る", async () => {
  const dimension = world.getDimension(DIM_ID);
  dimension.setBlockType(SPEAKER_LOC, BLOCK_SPEAKER_ID);
  const player = new FakePlayer("speaker-2");

  pressSequence([]); // そのまま閉じる
  await settle(openSpeakerMenu(player, dimension, SPEAKER_LOC, uiCatalog()));

  assert.ok(formLog[0].body.includes("リモコン"), formLog[0].body);
  assert.ok(!formLog[0].buttons.some((b) => b.includes("解除")));
});

await test("聞こえる範囲を変えると、その広さがパーティクルで出る", async () => {
  const block = setupBlock();
  const player = new FakePlayer("radius-preview");
  particleLog.length = 0;

  pressByLabelWithSlider(["音量などの設定", "1つずつ変える", "聞こえる範囲"], 32);
  await settle(openMainMenu(player, block, uiCatalog()));

  const ring = particleLog.filter((p) => p.id === "minecraft:villager_happy");
  assert.ok(ring.length > 0, "置いてから聴いて確かめるしかない状態を無くすための表示");
  // ブロック中心からちょうど半径ぶん離れたところに出ていること。
  const distance = Math.hypot(ring[0].location.x - 10.5, ring[0].location.z - -2.5);
  assert.ok(Math.abs(distance - 32) < 0.5, `半径 32 の円周に出ていない: ${distance}`);
});

// --- エリア標・拡声器（鳴る範囲） ---------------------------------------------------

group("エリア標と拡声器");

const JUKEBOX_KEY = `${DIM_ID}|10|64|-3`;

/** エリア標を置いて台に繋ぐ。 */
function placeMarker(dimension, location) {
  dimension.setBlockType(location, BLOCK_AREA_ID);
  memoryModule.setBlockLink(DP_AREA_LINK_PREFIX, dimension.id, location, JUKEBOX_KEY);
}

const areaSong = () =>
  makeCatalog(
    [
      {
        id: "c",
        display_name: "カテゴリ",
        songs: [song({ id: "s1", solo_sound_event: "bgmjb.s1.solo" })],
      },
    ],
    ["bgmjb.s1", "bgmjb.s1.solo"]
  ).categories[0].songs[0];

await test("エリア標を囲む直方体が範囲になる", () => {
  const dimension = world.getDimension(DIM_ID);
  setupBlock();
  placeMarker(dimension, { x: 4, y: 60, z: -10 });
  placeMarker(dimension, { x: 16, y: 70, z: 4 });

  const range = playbackModule.resolveRange(dimension, LOC);
  assert.equal(range.kind, "box");
  // 標そのものも範囲に含めたいので、ブロック中心から半ブロックぶん広げる。
  assert.deepEqual(range.min, { x: 4, y: 60, z: -10 });
  assert.deepEqual(range.max, { x: 17, y: 71, z: 5 });
});

await test("エリア標が1個だけなら従来どおりの球に倒す", () => {
  // 箱にならないので、置き途中で鳴らなくなってしまわないようにする。
  const dimension = world.getDimension(DIM_ID);
  setupBlock();
  placeMarker(dimension, { x: 4, y: 60, z: -10 });

  assert.equal(playbackModule.resolveRange(dimension, LOC).kind, "sphere");
});

await test("拡声器はエリア標より強い", () => {
  const dimension = world.getDimension(DIM_ID);
  setupBlock();
  placeMarker(dimension, { x: 4, y: 60, z: -10 });
  placeMarker(dimension, { x: 16, y: 70, z: 4 });
  dimension.setBlockType({ x: 12, y: 64, z: -3 }, BLOCK_BROADCAST_ID);
  memoryModule.setBlockLink(
    DP_BROADCAST_LINK_PREFIX,
    DIM_ID,
    { x: 12, y: 64, z: -3 },
    JUKEBOX_KEY
  );

  assert.equal(playbackModule.resolveRange(dimension, LOC).kind, "world");
});

await test("別ディメンションのエリア標は箱に混ぜない", () => {
  const dimension = world.getDimension(DIM_ID);
  setupBlock();
  placeMarker(dimension, { x: 4, y: 60, z: -10 });
  const nether = world.getDimension("minecraft:nether");
  nether.setBlockType({ x: 16, y: 70, z: 4 }, BLOCK_AREA_ID);
  memoryModule.setBlockLink(
    DP_AREA_LINK_PREFIX,
    "minecraft:nether",
    { x: 16, y: 70, z: 4 },
    JUKEBOX_KEY
  );

  // 同じディメンションの標が 1 個しか残らないので箱にならない。
  assert.equal(playbackModule.resolveRange(dimension, LOC).kind, "sphere");
});

await test("箱の中の人にだけ、距離減衰なしで鳴る", () => {
  const dimension = world.getDimension(DIM_ID);
  const block = setupBlock();
  placeMarker(dimension, { x: 8, y: 63, z: -6 });
  placeMarker(dimension, { x: 13, y: 66, z: 0 });
  placePlayer(dimension, "inside", { x: 12, y: 64, z: -2 });
  // **箱の外だが、箱の外接球の中**に置く。外接球で人を引いてから箱で絞っているので、
  // ここに置かないと「箱で絞る」処理を一度も通らない（変異テストで発覚）。
  // 台からは 5 ブロックしか離れていないので、半径 16 の球なら聞こえてしまう位置。
  placePlayer(dimension, "outside", { x: 11, y: 65, z: -8 });
  commandLog.length = 0;

  requestJukeboxPlay(block, areaSong());

  const targets = playSoundCommands().map((e) => e.target);
  assert.deepEqual(targets, ["player:inside"]);
  // 箱の隅まで同じ音量で届かないと「部屋の形に合わせる」目的を果たさない。
  assert.match(playSoundCommands()[0].command, /^playsound bgmjb\.s1\.solo @s ~ ~ ~ /);
});

await test("拡声器を繋ぐと別ディメンションの人にも鳴る", () => {
  const dimension = world.getDimension(DIM_ID);
  const block = setupBlock();
  dimension.setBlockType({ x: 12, y: 64, z: -3 }, BLOCK_BROADCAST_ID);
  memoryModule.setBlockLink(
    DP_BROADCAST_LINK_PREFIX,
    DIM_ID,
    { x: 12, y: 64, z: -3 },
    JUKEBOX_KEY
  );
  placePlayer(dimension, "near", { x: 11, y: 64, z: -3 });
  placePlayer(world.getDimension("minecraft:nether"), "far", { x: 900, y: 64, z: 900 });
  commandLog.length = 0;

  requestJukeboxPlay(block, areaSong());

  const targets = playSoundCommands().map((e) => e.target);
  assert.deepEqual(targets.sort(), ["player:far", "player:near"]);
});

await test("同じ場所に置き直したエリア標は、古い繋ぎ先を引き継がない", () => {
  // `/setblock` やワールド編集で消された標の記録は、破壊イベントが飛ばないぶん
  // 掃除が回るまで残る。その座標に置き直すと掃除は「ブロックがある」と見るので、
  // 置いたばかりの標が古い台に繋がったままになる。
  const dimension = world.getDimension(DIM_ID);
  const marker = { x: 4, y: 60, z: -10 };
  placeMarker(dimension, marker);

  world.afterEvents.playerPlaceBlock.emit({
    dimension,
    block: { typeId: BLOCK_AREA_ID, location: marker },
  });

  assert.equal(memoryModule.getBlockLink(DP_AREA_LINK_PREFIX, DIM_ID, marker), undefined);
});

await test("エリア標の記録はジュークボックスの掃除で消えない", () => {
  // スピーカーと同じ罠。同じ一覧に混ぜると、「この座標に台が無い」という判定で
  // 立っているそばから記録を消される。
  const dimension = world.getDimension(DIM_ID);
  placeMarker(dimension, { x: 4, y: 60, z: -10 });

  memoryModule.sweepOrphanedJukeboxMemory(() => false);

  assert.equal(
    memoryModule.getBlockLink(DP_AREA_LINK_PREFIX, DIM_ID, { x: 4, y: 60, z: -10 }),
    JUKEBOX_KEY
  );
});

// --- 次の曲へ（スキップ） -------------------------------------------------------

group("次の曲へ（スキップ）");

const skipCatalog = () =>
  makeCatalog(
    [
      {
        id: "c",
        display_name: "カテゴリ",
        songs: [
          song({ id: "s1", sound_event: "bgmjb.s1" }),
          song({ id: "s2", sound_event: "bgmjb.s2" }),
        ],
      },
    ],
    ["bgmjb.s1", "bgmjb.s2"]
  );

await test("スキップで連続再生の次の曲へ進む", () => {
  const catalog = skipCatalog();
  playbackModule.setCatalog(catalog);
  const block = setupBlock();
  settingsModule.setPlaylistMode(DIM_ID, LOC, "sequence");
  requestJukeboxPlay(block, catalog.categories[0].songs[0], undefined, catalog.categories[0].songs);

  const result = playbackModule.skipJukebox(block.dimension, LOC);

  assert.equal(result.skipped, true);
  assert.equal(result.songId, "s2");
  assert.equal(getActiveSongId(DIM_ID, LOC), "s2");
});

await test("スキップは予約を先に見る（曲が終わったときと同じ順序）", () => {
  const catalog = skipCatalog();
  playbackModule.setCatalog(catalog);
  const block = setupBlock();
  requestJukeboxPlay(block, catalog.categories[0].songs[0]);
  settingsModule.enqueueSong(DIM_ID, LOC, "s2");

  playbackModule.skipJukebox(block.dimension, LOC);

  assert.equal(getActiveSongId(DIM_ID, LOC), "s2");
  assert.deepEqual(settingsModule.getQueueSongIds(DIM_ID, LOC), [], "予約は使い切る");
});

await test("スキップはループを飛ばす（同じ曲に戻すのはスキップではない）", () => {
  const catalog = skipCatalog();
  playbackModule.setCatalog(catalog);
  const block = setupBlock();
  settingsModule.setJukeboxLoopMode(DIM_ID, LOC, "on");
  requestJukeboxPlay(block, catalog.categories[0].songs[0]);
  commandLog.length = 0;

  const result = playbackModule.skipJukebox(block.dimension, LOC);

  assert.equal(result.skipped, true);
  assert.equal(result.stopped, true, "次が無ければ止まる");
  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
  // 鳴り残さない。ここで止めないと、次が無い場合に音だけが残る。
  assert.ok(commandLog.some((e) => e.command.startsWith("stopsound")));
});

await test("鳴っていない台のスキップは何もしない", () => {
  playbackModule.setCatalog(skipCatalog());
  const block = setupBlock();
  const result = playbackModule.skipJukebox(block.dimension, LOC);
  assert.deepEqual(result, { skipped: false, reason: "idle" });
});

await test("スキップ投票は過半数で通る", () => {
  const dimension = world.getDimension(DIM_ID);
  const a = placePlayer(dimension, "v1", { x: 11, y: 64, z: -3 });
  const b = placePlayer(dimension, "v2", { x: 12, y: 64, z: -3 });
  placePlayer(dimension, "v3", { x: 13, y: 64, z: -3 });

  const first = votingModule.castSkipVote(DIM_ID, LOC, a, "s1", 3);
  assert.equal(first.passed, false);
  assert.equal(first.need, 2);
  // 同じ人が二度押しても増えない。
  assert.equal(votingModule.castSkipVote(DIM_ID, LOC, a, "s1", 3).have, 1);
  assert.equal(votingModule.castSkipVote(DIM_ID, LOC, b, "s1", 3).passed, true);
});

await test("曲が変わるとスキップ票は数え直す", () => {
  // 前の曲の票が残っていると、次の曲がいきなり飛ぶ。
  const dimension = world.getDimension(DIM_ID);
  const a = placePlayer(dimension, "v1", { x: 11, y: 64, z: -3 });
  const b = placePlayer(dimension, "v2", { x: 12, y: 64, z: -3 });
  // 4 人居るので 2 票で通る。s1 でそこまで溜めても、曲が変われば 0 からになる。
  votingModule.castSkipVote(DIM_ID, LOC, a, "s1", 4);
  assert.equal(votingModule.castSkipVote(DIM_ID, LOC, b, "s1", 4).passed, true);

  const next = votingModule.castSkipVote(DIM_ID, LOC, a, "s2", 4);
  assert.equal(next.have, 1);
  assert.equal(next.passed, false);
});

await test("聞いている人数を数えられる", () => {
  const dimension = world.getDimension(DIM_ID);
  const block = setupBlock();
  placePlayer(dimension, "l1", { x: 11, y: 64, z: -3 });
  placePlayer(dimension, "l2", { x: 12, y: 64, z: -3 });
  placePlayer(dimension, "far", { x: 200, y: 64, z: 200 });

  requestJukeboxPlay(block, oneSong());

  assert.equal(playbackModule.listenerCountOf(DIM_ID, LOC), 2);
});

// --- 曲間の間 -------------------------------------------------------------------

group("曲間の間");

await test("間を設定すると、その秒数だけ空けてから次の曲が鳴る", async () => {
  const catalog = skipCatalog();
  playbackModule.setCatalog(catalog);
  const block = setupBlock();
  settingsModule.setPlaylistMode(DIM_ID, LOC, "sequence");
  settingsModule.setSongGapSeconds(DIM_ID, LOC, 3);
  requestJukeboxPlay(block, catalog.categories[0].songs[0], undefined, catalog.categories[0].songs);

  playbackModule.skipJukebox(block.dimension, LOC);
  commandLog.length = 0;

  await advanceTicks(2 * 20);
  assert.equal(playSoundCommands().length, 0, "まだ間のあいだ");
  // 間のあいだも「この台は動いている」ことにしておかないと、感知や
  // レッドストーンの巡回が「止まっている」と見て頭から鳴らし直してしまう。
  assert.equal(getActiveSongId(DIM_ID, LOC), "s2");

  await advanceTicks(2 * 20);
  assert.equal(playSoundCommands().length, 1, "間が明けたら鳴る");
});

await test("間のあいだに止めたら次の曲は鳴らない", async () => {
  const catalog = skipCatalog();
  playbackModule.setCatalog(catalog);
  const block = setupBlock();
  settingsModule.setPlaylistMode(DIM_ID, LOC, "sequence");
  settingsModule.setSongGapSeconds(DIM_ID, LOC, 3);
  requestJukeboxPlay(block, catalog.categories[0].songs[0], undefined, catalog.categories[0].songs);
  playbackModule.skipJukebox(block.dimension, LOC);

  stopJukeboxModule.stopJukebox(block.dimension, LOC);
  commandLog.length = 0;
  await advanceTicks(5 * 20);

  assert.equal(playSoundCommands().length, 0);
  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
});

// --- 条件（戦闘・地下） ------------------------------------------------------------

group("戦闘と地下で曲を変える");

await test("条件の優先順位は 戦闘 → 雨 → 夜 → 昼", () => {
  const night = 15000;
  assert.equal(
    playbackModule.pickCondition({ combat: true, raining: true, timeOfDay: night }, CONDITION_KEYS),
    CONDITION_COMBAT
  );
  assert.equal(
    playbackModule.pickCondition({ raining: true, timeOfDay: night }, CONDITION_KEYS),
    CONDITION_RAIN
  );
  assert.equal(playbackModule.pickCondition({ timeOfDay: night }, CONDITION_KEYS), CONDITION_NIGHT);
  assert.equal(playbackModule.pickCondition({ timeOfDay: 6000 }, CONDITION_KEYS), CONDITION_DAY);
  assert.equal(playbackModule.pickCondition({}, CONDITION_KEYS), undefined, "何も取れなければ無し");
});

await test("地下は個人BGMの条件にしかない", () => {
  // 台は動かないので、その台にとって「地下かどうか」は常に同じ値になり条件にならない。
  assert.ok(!CONDITION_KEYS.includes(CONDITION_UNDERGROUND));
  assert.ok(SOLO_CONDITION_KEYS.includes(CONDITION_UNDERGROUND));
  assert.equal(
    playbackModule.pickCondition({ underground: true, timeOfDay: 6000 }, SOLO_CONDITION_KEYS),
    CONDITION_UNDERGROUND
  );
});

await test("敵が近くにいると台が戦闘の曲へ移る", () => {
  const dimension = world.getDimension(DIM_ID);
  const catalog = skipCatalog();
  playbackModule.setCatalog(catalog);
  setupBlock();
  settingsModule.setConditionSong(DIM_ID, LOC, CONDITION_COMBAT, "s2");

  assert.equal(playbackModule.conditionSongFor(dimension, LOC), undefined, "敵が居なければ移らない");

  const zombie = dimension.spawnEntity("minecraft:zombie", { x: 12, y: 64, z: -3 });
  zombie.families = [MONSTER_FAMILY];

  assert.equal(playbackModule.conditionSongFor(dimension, LOC).id, "s2");
});

await test("遠くの敵では戦闘の曲にならない", () => {
  const dimension = world.getDimension(DIM_ID);
  playbackModule.setCatalog(skipCatalog());
  setupBlock();
  settingsModule.setConditionSong(DIM_ID, LOC, CONDITION_COMBAT, "s2");
  const zombie = dimension.spawnEntity("minecraft:zombie", { x: 200, y: 64, z: 200 });
  zombie.families = [MONSTER_FAMILY];

  assert.equal(playbackModule.conditionSongFor(dimension, LOC), undefined);
});

await test("空が見えないと個人BGMが地下の曲へ移る", () => {
  const dimension = world.getDimension(DIM_ID);
  playbackModule.setCatalog(skipCatalog());
  const player = placePlayer(dimension, "spelunker", { x: 10, y: 30, z: -3 });
  settingsModule.setSoloConditionSong(player, CONDITION_UNDERGROUND, "s2");

  assert.equal(
    playbackModule.playerConditionSongFor(player),
    undefined,
    "既定のレイは何にも当たらない＝空が見えている"
  );

  // 真上に屋根がある状態。
  dimension.setBlockFromRay(() => ({ block: {} }));
  assert.equal(playbackModule.playerConditionSongFor(player).id, "s2");
});

await test("レイが使えない環境では高さで代用する", () => {
  const dimension = world.getDimension(DIM_ID);
  playbackModule.setCatalog(skipCatalog());
  const player = placePlayer(dimension, "spelunker", { x: 10, y: 30, z: -3 });
  settingsModule.setSoloConditionSong(player, CONDITION_UNDERGROUND, "s2");
  dimension.getBlockFromRay = undefined;

  assert.equal(playbackModule.playerConditionSongFor(player).id, "s2", "y=30 は代用の閾値より下");
});

await test("個人BGMは曲の切れ目で条件の曲へ移る", async () => {
  const dimension = world.getDimension(DIM_ID);
  const catalog = skipCatalog();
  playbackModule.setCatalog(catalog);
  const player = placePlayer(dimension, "solo-cond", { x: 10, y: 30, z: -3 });
  settingsModule.setSoloConditionSong(player, CONDITION_UNDERGROUND, "s2");
  dimension.setBlockFromRay(() => ({ block: {} }));

  playSolo(player, catalog.categories[0].songs[0]); // 10 秒・ループなし
  assert.equal(getActiveSoloSongId(player.id), "s1", "鳴っている曲は途中で切り替えない");

  await advanceTicks(11 * 20);
  assert.equal(getActiveSoloSongId(player.id), "s2");
});

// --- 再生中のバー ----------------------------------------------------------------

group("再生中のバー表示");

await test("バーは経過にしたがって伸びる", () => {
  assert.equal(
    playbackModule.buildProgressText("曲1", 0, 200, 10),
    "曲1 [----------] 0:00 / 3:20"
  );
  assert.equal(
    playbackModule.buildProgressText("曲1", 100, 200, 10),
    "曲1 [=====-----] 1:40 / 3:20"
  );
  assert.equal(
    playbackModule.buildProgressText("曲1", 200, 200, 10),
    "曲1 [==========] 3:20 / 3:20"
  );
});

await test("長さが 0 でも壊れない", () => {
  assert.equal(playbackModule.buildProgressText("曲1", 5, 0, 4), "曲1 [----] 0:00 / 0:00");
});

await test("バーは既定で出ない（入れた人にだけ出る）", async () => {
  const dimension = world.getDimension(DIM_ID);
  const block = setupBlock();
  const quiet = placePlayer(dimension, "quiet", { x: 11, y: 64, z: -3 });
  const wants = placePlayer(dimension, "wants", { x: 12, y: 64, z: -3 });
  settingsModule.setProgressEnabled(wants, true);
  actionBarLog.length = 0;

  requestJukeboxPlay(block, oneSong());
  await advanceTicks(20);

  const shown = actionBarLog.map((e) => e.playerId);
  assert.ok(shown.includes(wants.id));
  assert.ok(!shown.includes(quiet.id), "アクションバーは他のアドオンも使う場所なので勝手に書かない");
});

// --- 曲名表示 ------------------------------------------------------------------

group("曲名表示");

function labels() {
  return fakeEntities.filter((e) => e.typeId === ENTITY_LABEL_ID);
}

await test("曲名表示は既定で出ない", () => {
  const block = setupBlock();
  requestJukeboxPlay(block, oneSong());
  assert.equal(labels().length, 0);
});

await test("入れると台の上に曲名が浮かぶ", () => {
  const block = setupBlock();
  settingsModule.setLabelEnabled(DIM_ID, LOC, true);

  requestJukeboxPlay(block, oneSong());

  assert.equal(labels().length, 1);
  assert.ok(labels()[0].nameTag.includes("曲1"));
  assert.ok(labels()[0].location.y > 64.5, "台の上に出す");
});

await test("止めると曲名も消える", () => {
  const block = setupBlock();
  settingsModule.setLabelEnabled(DIM_ID, LOC, true);
  requestJukeboxPlay(block, oneSong());

  stopJukeboxModule.stopJukebox(block.dimension, LOC);

  assert.equal(labels().length, 0);
});

await test("台を壊すと曲名も消える", () => {
  const block = setupBlock();
  settingsModule.setLabelEnabled(DIM_ID, LOC, true);
  requestJukeboxPlay(block, oneSong());

  onJukeboxRemoved(block.dimension, LOC);

  assert.equal(labels().length, 0);
});

await test("札は 1 台につき 1 つしか出ない", () => {
  const block = setupBlock();
  settingsModule.setLabelEnabled(DIM_ID, LOC, true);
  // 連打よけはプレイヤーごとなので、別々の人として頼む。
  requestJukeboxPlay(block, oneSong(), new FakePlayer("a"));
  requestJukeboxPlay(block, { ...oneSong(), id: "s2", displayName: "曲2" }, new FakePlayer("b"));

  assert.equal(labels().length, 1);
  assert.ok(labels()[0].nameTag.includes("曲2"), "曲が変わったら書き換える");
});

await test("鳴っている最中に曲名表示を切ると、その場で札が消える", () => {
  // 札は曲を鳴らし始めるときにしか作り直さないので、出し直す手立てが無いと
  // 「切ったのに今の曲のあいだは浮いたまま」になる。
  playbackModule.setCatalog(skipCatalog());
  const block = setupBlock();
  settingsModule.setLabelEnabled(DIM_ID, LOC, true);
  requestJukeboxPlay(block, skipCatalog().categories[0].songs[0]);
  assert.equal(labels().length, 1);

  settingsModule.setLabelEnabled(DIM_ID, LOC, false);
  playbackModule.refreshLabel(block.dimension, LOC);

  assert.equal(labels().length, 0);
});

await test("/setblock で台を消しても札が残らない", async () => {
  const block = setupBlock();
  settingsModule.setLabelEnabled(DIM_ID, LOC, true);
  requestJukeboxPlay(block, oneSong());

  // 破壊イベントの飛ばない消え方。見張りが気づくまでが唯一のきっかけになる。
  block.dimension.setBlockType(LOC, "minecraft:air");
  await advanceTicks(20);

  assert.equal(labels().length, 0, "消えた台の上に文字だけ浮いたままにしない");
});

await test("迷子の札は掃除で消える", () => {
  // ワールドを読み込み直すと再生状態は空になるが、札はエンティティなので残る。
  const dimension = world.getDimension(DIM_ID);
  dimension.spawnEntity(ENTITY_LABEL_ID, { x: 10.5, y: 65.7, z: -2.5 });

  const result = playbackModule.sweepLabels(dimension);

  assert.equal(result.removed, 1);
  assert.equal(labels().length, 0);
});

await test("鳴っている台の札は掃除で消さない", () => {
  const block = setupBlock();
  settingsModule.setLabelEnabled(DIM_ID, LOC, true);
  requestJukeboxPlay(block, oneSong());

  playbackModule.sweepLabels(block.dimension);

  assert.equal(labels().length, 1);
});

// --- ジングル装置 ----------------------------------------------------------------

group("ジングル装置");

const JINGLE_LOC = { x: 20, y: 64, z: 0 };

await test("ジングルは鳴っている BGM を止めない", () => {
  const dimension = world.getDimension(DIM_ID);
  const block = setupBlock();
  dimension.setBlockType(JINGLE_LOC, BLOCK_JINGLE_ID);
  placePlayer(dimension, "shopper", { x: 20, y: 64, z: 1 });
  requestJukeboxPlay(block, oneSong());
  commandLog.length = 0;

  const result = playbackModule.playJingle(dimension, JINGLE_LOC, oneSong());

  assert.equal(result.played, true);
  // 後着優先で前の音を止めるのは BGM の話。ジングルは重なるのが目的。
  assert.equal(commandLog.filter((e) => e.command.startsWith("stopsound")).length, 0);
  assert.equal(getActiveSongId(DIM_ID, LOC), "s1", "BGM は鳴り続ける");
});

await test("ジングルは範囲の外には届かない", () => {
  const dimension = world.getDimension(DIM_ID);
  dimension.setBlockType(JINGLE_LOC, BLOCK_JINGLE_ID);
  settingsModule.setJingleRadius(DIM_ID, JINGLE_LOC, 2);
  placePlayer(dimension, "near", { x: 21, y: 64, z: 0 });
  placePlayer(dimension, "far", { x: 30, y: 64, z: 0 });
  commandLog.length = 0;

  playbackModule.playJingle(dimension, JINGLE_LOC, oneSong());

  assert.deepEqual(playSoundCommands().map((e) => e.target), ["player:near"]);
});

/** 巡回で鳴らせる状態のジングル装置を置く。 */
function setupJingle(dimension, trigger = "near") {
  dimension.setBlockType(JINGLE_LOC, BLOCK_JINGLE_ID);
  settingsModule.setJingleSongId(DIM_ID, JINGLE_LOC, sampleSong().id);
  settingsModule.setJingleTrigger(DIM_ID, JINGLE_LOC, trigger);
}

await test("最初から人が範囲に居ても、ジングルはいきなり鳴らない", () => {
  // ワールドを読み込み直した直後は、既に範囲に立っている装置がありうる。
  // 初回の巡回を「入ってきた」と読むと、誰も動いていないのに一斉に鳴り出す。
  const dimension = world.getDimension(DIM_ID);
  setupJingle(dimension);
  placePlayer(dimension, "standing", { x: 20, y: 64, z: 1 });
  commandLog.length = 0;

  mainModule.pollJingles();

  assert.equal(playSoundCommands().length, 0);
});

await test("ジングルは入った瞬間だけ鳴り、立っている間は鳴り続けない", () => {
  const dimension = world.getDimension(DIM_ID);
  setupJingle(dimension);
  commandLog.length = 0;

  mainModule.pollJingles(); // 誰も居ない状態を覚える
  placePlayer(dimension, "customer", { x: 20, y: 64, z: 1 });
  mainModule.pollJingles();
  assert.equal(playSoundCommands().length, 1);

  mainModule.pollJingles();
  mainModule.pollJingles();
  assert.equal(playSoundCommands().length, 1, "立っている間は鳴り続けない");
});

await test("信号の立ち上がりでジングルが鳴る", () => {
  const dimension = world.getDimension(DIM_ID);
  setupJingle(dimension, "redstone");
  placePlayer(dimension, "listener", { x: 20, y: 64, z: 1 });
  dimension.setRedstonePower({ x: 21, y: 64, z: 0 }, 0);
  commandLog.length = 0;

  mainModule.pollJingles();
  dimension.setRedstonePower({ x: 21, y: 64, z: 0 }, 15);
  mainModule.pollJingles();

  assert.equal(playSoundCommands().length, 1);
});

await test("発火を「しない」にした装置は鳴らない", () => {
  const dimension = world.getDimension(DIM_ID);
  setupJingle(dimension, "off");
  commandLog.length = 0;

  mainModule.pollJingles();
  placePlayer(dimension, "customer", { x: 20, y: 64, z: 1 });
  mainModule.pollJingles();

  assert.equal(playSoundCommands().length, 0, "置いただけの装置が鳴り出さない");
});

await test("曲を選んでいない装置は鳴らない", () => {
  const dimension = world.getDimension(DIM_ID);
  dimension.setBlockType(JINGLE_LOC, BLOCK_JINGLE_ID);
  settingsModule.setJingleTrigger(DIM_ID, JINGLE_LOC, "near");
  commandLog.length = 0;

  mainModule.pollJingles();
  placePlayer(dimension, "customer", { x: 20, y: 64, z: 1 });
  mainModule.pollJingles();

  assert.equal(playSoundCommands().length, 0);
});

await test("ジングル装置を壊すと設定も消える", () => {
  const dimension = world.getDimension(DIM_ID);
  setupJingle(dimension);

  world.afterEvents.playerBreakBlock.emit({
    brokenBlockPermutation: { type: { id: BLOCK_JINGLE_ID } },
    dimension,
    block: { location: JINGLE_LOC },
  });

  assert.equal(settingsModule.getJingleSongId(DIM_ID, JINGLE_LOC), undefined);
  assert.equal(settingsModule.getJingleTrigger(DIM_ID, JINGLE_LOC), "off");
});

await test("ジングルはループも停止の対象にもならない", async () => {
  const dimension = world.getDimension(DIM_ID);
  dimension.setBlockType(JINGLE_LOC, BLOCK_JINGLE_ID);
  placePlayer(dimension, "shopper", { x: 20, y: 64, z: 1 });

  playbackModule.playJingle(dimension, JINGLE_LOC, { ...oneSong(), loop: true });
  commandLog.length = 0;
  await advanceTicks(30 * 20);

  assert.equal(playSoundCommands().length, 0, "掛け直さない");
});

// --- 再生回数 ------------------------------------------------------------------

group("再生回数");

await test("曲が変わったときだけ数える", async () => {
  const catalog = skipCatalog();
  playbackModule.setCatalog(catalog);
  const block = setupBlock();
  settingsModule.setJukeboxLoopMode(DIM_ID, LOC, "on");

  requestJukeboxPlay(block, catalog.categories[0].songs[0]); // 10 秒・ループ
  await advanceTicks(25 * 20); // 2 周ぶん回す

  // ループの掛け直しで数えると、曲の長さの違いがそのまま回数の差になって
  // 「よく鳴っている曲」が「短い曲の一覧」になってしまう。
  assert.equal(memoryModule.getPlayCounts().get("s1"), 1);
});

await test("別の曲へ移ると数が増える", () => {
  const catalog = skipCatalog();
  playbackModule.setCatalog(catalog);
  const block = setupBlock();

  // 連打よけはプレイヤーごとなので、別々の人として頼む。
  requestJukeboxPlay(block, catalog.categories[0].songs[0], new FakePlayer("a"));
  requestJukeboxPlay(block, catalog.categories[0].songs[1], new FakePlayer("b"));

  assert.equal(memoryModule.getPlayCounts().get("s1"), 1);
  assert.equal(memoryModule.getPlayCounts().get("s2"), 1);
});

await test("再生回数は台を壊しても残る", () => {
  const catalog = skipCatalog();
  playbackModule.setCatalog(catalog);
  const block = setupBlock();
  requestJukeboxPlay(block, catalog.categories[0].songs[0]);

  onJukeboxRemoved(block.dimension, LOC);

  assert.equal(memoryModule.getPlayCounts().get("s1"), 1, "ワールド全体の記録なので消えない");
});

// --- 台のロック -----------------------------------------------------------------

group("台のロック");

await test("ロックしていない台は誰でも触れる", () => {
  const someone = new FakePlayer("anyone");
  assert.equal(settingsModule.canOperateJukebox(DIM_ID, LOC, someone), true);
});

await test("ロックすると本人しか触れない", () => {
  const owner = new FakePlayer("owner");
  const other = new FakePlayer("other");
  settingsModule.setJukeboxOwner(DIM_ID, LOC, owner);

  assert.equal(settingsModule.canOperateJukebox(DIM_ID, LOC, owner), true);
  assert.equal(settingsModule.canOperateJukebox(DIM_ID, LOC, other), false);
  assert.equal(settingsModule.getJukeboxOwner(DIM_ID, LOC).id, owner.id);
});

await test("ロックは外せる", () => {
  const owner = new FakePlayer("owner");
  settingsModule.setJukeboxOwner(DIM_ID, LOC, owner);
  settingsModule.setJukeboxOwner(DIM_ID, LOC, undefined);

  assert.equal(settingsModule.getJukeboxOwner(DIM_ID, LOC), undefined);
  assert.equal(settingsModule.canOperateJukebox(DIM_ID, LOC, new FakePlayer("other")), true);
});

await test("ロックした台は他人が右クリックしても開かない", async () => {
  const block = setupBlock();
  const owner = new FakePlayer("owner");
  const other = new FakePlayer("other");
  settingsModule.setJukeboxOwner(DIM_ID, LOC, owner);
  pressByLabel([]);

  world.beforeEvents.playerInteractWithBlock.emit(interactEvent(block, other));
  await flush();

  assert.equal(formLog.length, 0, "メニューが開かない");
  // 黙って無反応にすると、ロックなのかアドオンが壊れているのか区別できない。
  assert.ok(
    other.messages.some((m) => m.includes("ロックしています")),
    other.messages.join(" / ")
  );
});

await test("ロックした本人は今までどおり開ける", async () => {
  const block = setupBlock();
  const owner = new FakePlayer("owner");
  settingsModule.setJukeboxOwner(DIM_ID, LOC, owner);
  pressByLabel([]);

  world.beforeEvents.playerInteractWithBlock.emit(interactEvent(block, owner));
  await flush();

  assert.equal(formLog.length, 1);
});

await test("ロックされた台はリモコンからも操作できない", () => {
  // ブロックを右クリックする経路だけ塞いでも、登録済みのリモコンから
  // 触れてしまってはロックの意味が無い。
  const buttons = buildRemoteMenuButtons({
    link: { dimensionId: DIM_ID, location: LOC },
    locked: true,
    linkCount: 1,
  }).map((b) => b.label);

  assert.ok(!buttons.some((label) => label.includes("ジュークボックス")));
  assert.ok(buttons.includes("個人BGMを再生"), "自分のBGMまで巻き込まない");
  assert.ok(
    buttons.some((label) => label.includes("リンクを解除")),
    "自分のリモコンを自由にできなくなるのは筋が違う"
  );
});

await test("台を壊すとロックも消える", () => {
  const block = setupBlock();
  settingsModule.setJukeboxOwner(DIM_ID, LOC, new FakePlayer("owner"));

  onJukeboxRemoved(block.dimension, LOC);

  // 持ち主が二度と来なくなっても、壊せば記録ごと消えるので詰みはしない。
  assert.equal(settingsModule.getJukeboxOwner(DIM_ID, LOC), undefined);
});

// --- まとめて設定 ----------------------------------------------------------------

group("まとめて設定（スイッチとつまみ）");

await test("未リンクなら台の項目は並ばない", () => {
  // **ここがずれると、台の設定に自分の音量が書き込まれる。**
  // `ModalFormData` は値を並び順の配列で返すので、並びが正本になる。
  const ids = buildBulkFields({ hasJukebox: false }).map((f) => f.id);
  assert.deepEqual(ids, [
    "solo_loop",
    "solo_volume",
    "my_jukebox_volume",
    "solo_mode",
    "progress",
  ]);
});

await test("他人がロックした台ではロックのスイッチを出さない", () => {
  const ids = buildBulkFields({ hasJukebox: true, locked: true, lockedByOther: true }).map(
    (f) => f.id
  );
  assert.ok(!ids.includes("lock"), "押せるのに何も起きないスイッチは出さない");
  assert.ok(ids.includes("redstone"), "ほかの項目は残る");
});

await test("数か型が合わなければ読まない", () => {
  const fields = buildBulkFields({ hasJukebox: false });
  assert.equal(readBulkValues(fields, [0, 50, 50, true]).ok, false, "数が足りない");
  assert.equal(readBulkValues(fields, [0, 50, 50, true, false, 1]).ok, false, "数が多い");
  assert.equal(readBulkValues(fields, [0, 50, 50, "true", false]).ok, false, "型が違う");
  assert.equal(readBulkValues(fields, [3, 50, 50, true, false]).ok, false, "選択肢の外");
  assert.equal(readBulkValues(fields, [-1, 50, 50, true, false]).ok, false, "選択肢の外");
  assert.equal(readBulkValues(fields, undefined).ok, false, "そもそも返ってこない");
  assert.equal(readBulkValues(fields, [0, 50, 50, true, false]).ok, true);
});

await test("変わった項目だけ返す", () => {
  const fields = buildBulkFields({
    hasJukebox: false,
    soloVolume: 1,
    myJukeboxVolume: 1,
    usePlaysound: true,
    progress: false,
  });
  const read = readBulkValues(fields, [0, 100, 40, true, false]);
  assert.equal(read.ok, true);
  assert.deepEqual(
    read.changed.map((c) => c.field.id),
    ["my_jukebox_volume"]
  );
});

await test("スイッチとつまみを1回の送信でまとめて変えられる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("bulk-apply");

  pressBulkSettings({
    レッドストーンで操作: true,
    音符を出す: false,
    聞こえる範囲: 32,
  });
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(settingsModule.getRedstoneEnabled(DIM_ID, LOC), true);
  assert.equal(settingsModule.getParticleEnabled(DIM_ID, LOC), false);
  assert.equal(settingsModule.getJukeboxRadius(DIM_ID, LOC), 32);
  // 触っていないものは書き換わらない。
  assert.equal(settingsModule.getVotingEnabled(DIM_ID, LOC), false);
  assert.equal(settingsModule.getJukeboxVolume(DIM_ID, LOC), 1);
  // まとめて変えられる以上、「押した覚えのない項目が変わっていた」に気づける形が要る。
  assert.ok(
    player.messages.some((m) => m.includes("設定を変えました")),
    player.messages.join(" / ")
  );
});

await test("まとめ画面から台をロックできる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("bulk-lock");

  pressBulkSettings({ 自分だけが操作: true });
  await settle(openMainMenu(player, block, uiCatalog()));

  const owner = settingsModule.getJukeboxOwner(DIM_ID, LOC);
  assert.ok(owner, "ロックが掛かっていない");
  assert.equal(owner.id, player.id);
});

await test("未リンクで送っても台の設定は書き換わらない", async () => {
  setupBlock();
  const player = playerWithRemote("bulk-unlinked");
  settingsModule.setJukeboxVolume(DIM_ID, LOC, 0.5);

  pressBulkSettings({ "個人BGMの音量": 20 });
  await settle(openRemoteMenu(player, uiCatalog()));

  assert.equal(settingsModule.getSoloVolume(player), 0.2);
  assert.equal(
    settingsModule.getJukeboxVolume(DIM_ID, LOC),
    0.5,
    "台の音量に自分の音量が書き込まれている"
  );
});

await test("まとめ画面を作れない環境では1つずつの画面に落ちる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("bulk-fallback");

  breakModalSliders();
  try {
    pressByLabel(["音量などの設定"]);
    await settle(openMainMenu(player, block, uiCatalog()));
  } finally {
    restoreModalSliders();
  }

  // 「開いても何も起きない」を作らない。
  assert.ok(
    player.messages.some((m) => m.includes("1 つずつ")),
    player.messages.join(" / ")
  );
  const last = formLog[formLog.length - 1];
  assert.ok(
    last.buttons.some((b) => b.includes("レッドストーンで操作")),
    last.buttons.join(" / ")
  );
});

await test("設定を開くと、いきなりスイッチの画面が出る", async () => {
  const block = setupBlock();
  const player = new FakePlayer("bulk-first");

  pressBulkSettings();
  await settle(openMainMenu(player, block, uiCatalog()));

  // メインメニュー（ボタン）の次が設定画面（モーダル）。間にボタンの一覧を挟まない。
  assert.equal(formLog[1].modal, true, formLog.map((f) => (f.modal ? "modal" : "buttons")));
  const kinds = bulkControls().map((c) => c.type);
  assert.ok(kinds.includes("toggle"), "スイッチが出ること");
  assert.ok(kinds.includes("slider"), "つまみが出ること");
  assert.ok(kinds.includes("dropdown"), "選択肢が出ること");
});

await test("人が近づいたら鳴らす、も選択肢から選べる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("bulk-sensor");

  pressBulkChoice("人が近づいたら鳴らす", "近いほど大きい");
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(settingsModule.getSensorMode(DIM_ID, LOC), "near");
});

await test("「ほかの設定を開く」は設定として書き込まれない", async () => {
  const block = setupBlock();
  const player = new FakePlayer("bulk-open");

  // 行き先を選ぶだけ。設定は 1 つも触っていない。
  pressByLabelWithText(["音量などの設定", "名前"], "酒場のBGM");
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(settingsModule.getJukeboxName(DIM_ID, LOC), "酒場のBGM");
  assert.ok(
    !player.messages.some((m) => m.includes("設定を変えました")),
    player.messages.join(" / ")
  );
  // 画面を移るだけで「変更はありません」と言わない（移った先で何か失敗した
  // ように見える）。名前を付けたあとに設定画面へ戻るので、1 通目で見る。
  assert.ok(
    player.messages[0].includes("酒場のBGM"),
    player.messages.join(" / ")
  );
});

await test("設定を変えて、同じ送信で別の画面にも移れる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("bulk-open2");

  let index = 0;
  setFormResponder((form) => {
    if (form.controls) {
      const values = form.controls.map((c) => c.defaultValue);
      const volume = form.controls.findIndex((c) => c.label.includes("この台の音量"));
      values[volume] = 40;
      const at = form.controls.findIndex((c) => c.label === "ほかの設定を開く");
      values[at] = form.controls[at].items.findIndex((i) => i.includes("1つずつ変える"));
      return { canceled: false, formValues: values };
    }
    if (index >= 1) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    index += 1;
    return {
      canceled: false,
      selection: form.buttons.findIndex((b) => b.label.includes("音量などの設定")),
    };
  });
  await settle(openMainMenu(player, block, uiCatalog()));

  assert.equal(settingsModule.getJukeboxVolume(DIM_ID, LOC), 0.4, "設定は書かれる");
  const last = formLog[formLog.length - 1];
  assert.ok(last.buttons.some((b) => b.includes("ループ:")), "1つずつの画面へ移る");
});

await test("1つずつの画面には、まとめ画面の項目だけが並ぶ", async () => {
  const block = setupBlock();
  const player = new FakePlayer("bulk-individual");

  pressByLabel(["音量などの設定", "1つずつ変える"]);
  await settle(openMainMenu(player, block, uiCatalog()));

  const labels = formLog[formLog.length - 1].buttons;
  assert.ok(labels.some((b) => b.includes("ジュークボックスの音量:")));
  assert.ok(labels.some((b) => b.includes("ループ:")), labels.join(" / "));
  // 同じ設定への入口が 2 つ並ぶと、どちらが効くのか分からなくなる。
  // 説明つきの画面に出すのは設定そのものだけで、別画面への入口は出さない。
  assert.ok(!labels.some((b) => b.includes("プレイリストを編集")), labels.join(" / "));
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
