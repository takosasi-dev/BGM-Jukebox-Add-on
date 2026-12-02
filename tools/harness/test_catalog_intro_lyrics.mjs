// イントロ（#5）と歌詞（#6）のカタログ側の検証・正規化のテスト。
//
// catalog.js は副作用の無い純関数なので、@minecraft のスタブは要らない
// （constants.js も定数だけ）。test.mjs とは独立して走る。
//
// 実行: node tools/harness/test_catalog_intro_lyrics.mjs

import assert from "node:assert/strict";
import { createRequire } from "node:module";

import { buildCatalog } from "../../addon/BgmJukeboxBP/scripts/catalog.js";
import {
  MAX_LYRIC_LINES,
  MAX_LYRIC_LENGTH,
} from "../../addon/BgmJukeboxBP/scripts/constants.js";
import { CATALOG, SOUND_EVENTS } from "../../addon/BgmJukeboxBP/scripts/data/catalog_data.js";

const require = createRequire(import.meta.url);
const { unsupportedGameChars, scriptConstant, checkSongForTest } = require("../validate.cjs");

// --- 最小テストランナー -------------------------------------------------------

const results = [];
let currentGroup = "";

function group(name) {
  currentGroup = name;
}

async function test(name, fn) {
  try {
    await fn();
    results.push({ ok: true, name: `${currentGroup} / ${name}` });
  } catch (err) {
    results.push({ ok: false, name: `${currentGroup} / ${name}`, err });
  }
}

// --- テスト用のヘルパー -------------------------------------------------------

/** 曲 1 曲だけのカタログを組む。定義済みイベントは events で渡す。 */
const EVENTS = [
  "bgmjb.s1",
  "bgmjb.s1.v50",
  "bgmjb.s1.solo",
  "bgmjb.s1.solo.v50",
  "bgmjb.s1.intro",
  "bgmjb.s1.intro.v50",
  "bgmjb.s1.solo.intro",
  "bgmjb.s1.solo.intro.v50",
];

function baseSong(extra = {}) {
  return {
    id: "s1",
    display_name: "曲その1",
    sound_event: "bgmjb.s1",
    solo_sound_event: "bgmjb.s1.solo",
    duration_seconds: 120,
    loop: true,
    volume: 1.0,
    ...extra,
  };
}

/** 1 曲を検証して { song, warnings } を返す。曲が落ちたら song は undefined。 */
function one(extra = {}, events = EVENTS) {
  const raw = {
    categories: [{ id: "c1", display_name: "カテゴリ", songs: [baseSong(extra)] }],
  };
  const { songsById, warnings } = buildCatalog(raw, events);
  return { song: songsById.get("s1"), warnings };
}

/** 警告の中に語が入っているか。 */
function warnedAbout(warnings, needle) {
  return warnings.some((w) => w.includes(needle));
}

// --- 同梱のサンプルカタログ ----------------------------------------------------

group("サンプルカタログ");

await test("今までどおり警告 0 件で読める", async () => {
  const { warnings, songsById } = buildCatalog(CATALOG, SOUND_EVENTS);
  assert.deepEqual(warnings, []);
  assert.ok(songsById.size > 0);
});

await test("イントロも歌詞も足されていない", async () => {
  // 参照先がバニラのサウンドイベント（record.cat 等）で `.intro` が無いため、
  // 同梱のサンプルにイントロを足すと「未定義のサウンドイベント」警告が出る。
  for (const category of CATALOG.categories || []) {
    for (const song of category.songs || []) {
      assert.equal(song.intro_sound_event, undefined, `${song.id} にイントロが入っています`);
      assert.equal(song.intro_duration_seconds, undefined, `${song.id} にイントロが入っています`);
      assert.equal(song.lyrics, undefined, `${song.id} に歌詞が入っています`);
    }
  }
});

await test("イントロも歌詞も無い曲は intro* が付かず lyrics は空配列", async () => {
  const { song, warnings } = one();
  assert.deepEqual(warnings, []);
  assert.equal(song.introSoundEvent, undefined);
  assert.equal(song.introSoloSoundEvent, undefined);
  assert.equal(song.introVolumeEvents, undefined);
  assert.equal(song.introDurationSeconds, undefined);
  assert.deepEqual(song.lyrics, []);
});

// --- イントロ ----------------------------------------------------------------

group("イントロ");

await test("そろっていれば intro* 一式が入る", async () => {
  const { song, warnings } = one({
    intro_sound_event: "bgmjb.s1.intro",
    intro_solo_sound_event: "bgmjb.s1.solo.intro",
    intro_duration_seconds: 8.5,
  });
  assert.deepEqual(warnings, []);
  assert.equal(song.introSoundEvent, "bgmjb.s1.intro");
  assert.equal(song.introSoloSoundEvent, "bgmjb.s1.solo.intro");
  assert.equal(song.introDurationSeconds, 8.5);
  // 本体の項目は動かない。
  assert.equal(song.soundEvent, "bgmjb.s1");
  assert.equal(song.durationSeconds, 120);
});

await test("イントロの音量段階は本体と同じ形で入る", async () => {
  const { song } = one({
    intro_sound_event: "bgmjb.s1.intro",
    intro_solo_sound_event: "bgmjb.s1.solo.intro",
    intro_duration_seconds: 8,
  });
  assert.deepEqual(song.introVolumeEvents, {
    50: "bgmjb.s1.intro.v50",
    100: "bgmjb.s1.intro",
  });
  assert.deepEqual(song.introSoloVolumeEvents, {
    50: "bgmjb.s1.solo.intro.v50",
    100: "bgmjb.s1.solo.intro",
  });
});

await test("intro_solo_sound_event が無ければ位置ありのイントロに落ちる", async () => {
  const { song, warnings } = one({
    intro_sound_event: "bgmjb.s1.intro",
    intro_duration_seconds: 8,
  });
  assert.deepEqual(warnings, []);
  assert.equal(song.introSoloSoundEvent, "bgmjb.s1.intro");
  assert.deepEqual(song.introSoloVolumeEvents, song.introVolumeEvents);
});

await test("intro_solo_sound_event が未定義なら警告して位置ありで代用", async () => {
  const { song, warnings } = one({
    intro_sound_event: "bgmjb.s1.intro",
    intro_solo_sound_event: "bgmjb.s1.nope.intro",
    intro_duration_seconds: 8,
  });
  assert.ok(warnedAbout(warnings, "intro_solo_sound_event"));
  assert.equal(song.introSoundEvent, "bgmjb.s1.intro");
  assert.equal(song.introSoloSoundEvent, "bgmjb.s1.intro");
});

await test("片欠け（イベントだけ）は曲を除外せずイントロだけ落とす", async () => {
  const { song, warnings } = one({ intro_sound_event: "bgmjb.s1.intro" });
  assert.ok(song, "曲そのものは除外してはいけない");
  assert.equal(song.introSoundEvent, undefined);
  assert.ok(warnedAbout(warnings, "intro_duration_seconds"));
});

await test("片欠け（長さだけ）は曲を除外せずイントロだけ落とす", async () => {
  const { song, warnings } = one({ intro_duration_seconds: 8 });
  assert.ok(song);
  assert.equal(song.introSoundEvent, undefined);
  assert.ok(warnedAbout(warnings, "intro_sound_event"));
});

await test("長さが 0・負・非数ならイントロ無しに倒す", async () => {
  for (const bad of [0, -1, "8", Number.NaN, Number.POSITIVE_INFINITY]) {
    const { song, warnings } = one({
      intro_sound_event: "bgmjb.s1.intro",
      intro_duration_seconds: bad,
    });
    assert.ok(song, `${bad}: 曲は残ること`);
    assert.equal(song.introSoundEvent, undefined, `${bad}: イントロは落ちること`);
    assert.ok(warnedAbout(warnings, "intro_duration_seconds"), `${bad}: 警告が出ること`);
  }
});

await test("未定義のサウンドイベントを指したらイントロ無しに倒す", async () => {
  const { song, warnings } = one({
    intro_sound_event: "bgmjb.s1.nope",
    intro_duration_seconds: 8,
  });
  assert.ok(song);
  assert.equal(song.introSoundEvent, undefined);
  assert.ok(warnedAbout(warnings, "未定義のサウンドイベント"));
});

await test("intro_sound_event が空文字ならイントロ無しに倒す", async () => {
  const { song, warnings } = one({ intro_sound_event: "  ", intro_duration_seconds: 8 });
  assert.ok(song);
  assert.equal(song.introSoundEvent, undefined);
  assert.ok(warnedAbout(warnings, "intro_sound_event"));
});

await test("イントロの音量段階が無いパックでも 100% だけ入る", async () => {
  const { song, warnings } = one(
    { intro_sound_event: "bgmjb.s1.intro", intro_duration_seconds: 8 },
    ["bgmjb.s1", "bgmjb.s1.solo", "bgmjb.s1.intro"]
  );
  assert.deepEqual(warnings, []);
  assert.deepEqual(song.introVolumeEvents, { 100: "bgmjb.s1.intro" });
});

// --- 歌詞 --------------------------------------------------------------------

group("歌詞");

await test("時刻の昇順に並べ替える", async () => {
  const { song, warnings } = one({
    lyrics: [
      [4.25, "にぎょうめ"],
      [0.5, "いちぎょうめ"],
      [9, "さんぎょうめ"],
    ],
  });
  assert.deepEqual(warnings, []);
  assert.deepEqual(song.lyrics, [
    { at: 0.5, text: "いちぎょうめ" },
    { at: 4.25, text: "にぎょうめ" },
    { at: 9, text: "さんぎょうめ" },
  ]);
});

await test("同じ時刻の行は書いた順のまま", async () => {
  const { song } = one({
    lyrics: [
      [3, "さき"],
      [3, "あと"],
    ],
  });
  assert.deepEqual(song.lyrics.map((l) => l.text), ["さき", "あと"]);
});

await test("秒が負・非数・行が文字列でない行は落として警告", async () => {
  const { song, warnings } = one({
    lyrics: [
      [-1, "まえ"],
      ["3", "もじれつの秒"],
      [Number.NaN, "なん"],
      [5, 12345],
      [7],
      "行ではない",
      null,
      [2, "のこる"],
    ],
  });
  assert.deepEqual(song.lyrics, [{ at: 2, text: "のこる" }]);
  assert.ok(warnedAbout(warnings, "読めない行が 7 行"), warnings.join(" / "));
});

await test("行数の上限で切って警告する", async () => {
  const lyrics = [];
  for (let i = 0; i < MAX_LYRIC_LINES + 3; i++) lyrics.push([i, `行${i}`]);
  const { song, warnings } = one({ lyrics });
  assert.equal(song.lyrics.length, MAX_LYRIC_LINES);
  // 切るのは並べ替えた**あと**の末尾。
  assert.equal(song.lyrics[MAX_LYRIC_LINES - 1].at, MAX_LYRIC_LINES - 1);
  assert.ok(warnedAbout(warnings, `上限 ${MAX_LYRIC_LINES}`));
});

await test("1 行の長さの上限で切って警告する", async () => {
  const long = "あ".repeat(MAX_LYRIC_LENGTH + 5);
  const { song, warnings } = one({ lyrics: [[0, long]] });
  assert.equal(song.lyrics[0].text.length, MAX_LYRIC_LENGTH);
  assert.ok(warnedAbout(warnings, `${MAX_LYRIC_LENGTH} 文字`));
});

await test("lyrics が配列でなければ歌詞なしにして警告", async () => {
  const { song, warnings } = one({ lyrics: "[00:01.00]うた" });
  assert.ok(song);
  assert.deepEqual(song.lyrics, []);
  assert.ok(warnedAbout(warnings, "lyrics が配列ではありません"));
});

await test("歌詞の異常でも曲は除外しない", async () => {
  const { song } = one({ lyrics: [[-1, "だめ"]] });
  assert.ok(song, "歌詞が出ないだけで曲は聞けるべき");
  assert.equal(song.soundEvent, "bgmjb.s1");
});

// --- 実機で □ になる文字 ------------------------------------------------------

group("ゲーム内の文字");

await test("日本語と ASCII は通る", async () => {
  for (const text of [
    "ひらがなカタカナ漢字",
    "ABC abc 123 !?-.,:;'\"()[]{}/*+=",
    "「かぎかっこ」、。",
    "々〆〇",
    "ロングトーンー・ナカグロ",
  ]) {
    assert.deepEqual(unsupportedGameChars(text), [], text);
  }
});

await test("矢印・記号・絵文字は拾う", async () => {
  assert.deepEqual(unsupportedGameChars("つぎへ→"), ["→"]);
  assert.deepEqual(unsupportedGameChars("★☆"), ["★", "☆"]);
  assert.deepEqual(unsupportedGameChars("おんぷ♪おんぷ♪"), ["♪"]); // 同じ文字は 1 回だけ
  // 絵文字はサロゲートペア。半分に割らずに 1 文字として挙げる。
  assert.deepEqual(unsupportedGameChars("たのしい😀"), ["😀"]);
});

await test("全角の英数と全角スペースも拾う", async () => {
  // ASCII に同じ字があるので、実機で □ になる側を使っている取り違えを拾いたい。
  assert.deepEqual(unsupportedGameChars("ＡＢ"), ["Ａ", "Ｂ"]);
  assert.deepEqual(unsupportedGameChars("あ　い"), ["　"]);
});

// --- 静的検査（tools/validate.cjs） -------------------------------------------

group("静的検査");

/** validate.cjs の検査を 1 曲ぶん走らせて警告だけ受け取る。 */
function lint(extra = {}, events = EVENTS) {
  return checkSongForTest(baseSong(extra), events);
}

await test("上限は constants.js から読む（二重管理をしない）", async () => {
  assert.equal(scriptConstant("MAX_LYRIC_LINES"), MAX_LYRIC_LINES);
  assert.equal(scriptConstant("MAX_LYRIC_LENGTH"), MAX_LYRIC_LENGTH);
});

await test("イントロも歌詞も無い曲は警告 0 件", async () => {
  assert.deepEqual(lint(), []);
});

await test("そろったイントロと歌詞は警告 0 件", async () => {
  assert.deepEqual(
    lint({
      intro_sound_event: "bgmjb.s1.intro",
      intro_solo_sound_event: "bgmjb.s1.solo.intro",
      intro_duration_seconds: 8.5,
      lyrics: [[0.5, "いちぎょうめ"], [4.25, "にぎょうめ"]],
    }),
    []
  );
});

await test("イントロの片欠けを警告する", async () => {
  assert.ok(warnedAbout(lint({ intro_sound_event: "bgmjb.s1.intro" }), "intro_duration_seconds"));
  assert.ok(warnedAbout(lint({ intro_duration_seconds: 8 }), "intro_sound_event"));
  assert.ok(
    warnedAbout(
      lint({ intro_sound_event: "bgmjb.s1.intro", intro_duration_seconds: 0 }),
      "0 以下"
    )
  );
});

await test("sound_definitions.json に無いイントロを警告する", async () => {
  const warns = lint({ intro_sound_event: "bgmjb.s1.nope", intro_duration_seconds: 8 });
  assert.ok(warnedAbout(warns, "未定義のサウンドイベント"), warns.join(" / "));
  assert.ok(
    warnedAbout(
      lint({
        intro_sound_event: "bgmjb.s1.intro",
        intro_solo_sound_event: "bgmjb.s1.nope.intro",
        intro_duration_seconds: 8,
      }),
      "intro_solo_sound_event"
    )
  );
});

await test("歌詞の形の崩れを警告する", async () => {
  assert.ok(warnedAbout(lint({ lyrics: "うた" }), "配列ではありません"));
  assert.ok(warnedAbout(lint({ lyrics: [["0", "うた"]] }), "秒が不正"));
  assert.ok(warnedAbout(lint({ lyrics: [[0, 12345]] }), "文字列ではありません"));
  assert.ok(warnedAbout(lint({ lyrics: [[0]] }), '[秒, "行"] の形ではありません'));
  assert.ok(
    warnedAbout(lint({ lyrics: [[0, "あ".repeat(MAX_LYRIC_LENGTH + 1)]] }), "文字を超えています")
  );
  const many = [];
  for (let i = 0; i < MAX_LYRIC_LINES + 1; i++) many.push([i, "うた"]);
  assert.ok(warnedAbout(lint({ lyrics: many }), `上限 ${MAX_LYRIC_LINES}`));
});

await test("歌詞に実機で □ になる文字が入っていたら警告する", async () => {
  const warns = lint({ lyrics: [[0, "つぎへ→"], [1, "ほし★"]] });
  assert.ok(warnedAbout(warns, "□ になる文字"), warns.join(" / "));
  // 1 曲ぶんまとめて 1 件（行ごとに出すと長い歌詞で埋まる）。
  assert.equal(warns.length, 1);
  assert.ok(warns[0].includes("→") && warns[0].includes("★"));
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
