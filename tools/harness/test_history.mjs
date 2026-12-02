// 担当 J（最近かけた曲＝履歴）のぶんのテスト。
//
// 実行: node tools/harness/test_history.mjs
//
// `tools/harness/test.mjs` は 1 枚で全員が衝突するので触らず、
// `test_ui_extras.mjs` と同じ書き方（スタブ越しに実スクリプトを読む・ミニランナー）
// で自己完結させる。

import assert from "node:assert/strict";
import { world, settle, resetStub, nowMs, FakePlayer } from "./stubs/minecraft-server.mjs";
import {
  formLog,
  setFormResponder,
  resetForms,
  FormCancelationReason,
} from "./stubs/minecraft-server-ui.mjs";

import { buildCatalog } from "../../addon/BgmJukeboxBP/scripts/catalog.js";
import {
  pushHistory,
  getHistorySongIds,
  resolveFavorites,
  toggleFavorite,
} from "../../addon/BgmJukeboxBP/scripts/favorites.js";
import { buildMainMenuButtons, openMainMenu } from "../../addon/BgmJukeboxBP/scripts/ui.js";
import {
  getActiveSongId,
  resetPlaybackState,
  setWallClockForTesting,
} from "../../addon/BgmJukeboxBP/scripts/playback.js";
import {
  BLOCK_ID,
  DP_PLAYER_HISTORY,
  MAX_HISTORY,
} from "../../addon/BgmJukeboxBP/scripts/constants.js";
import { CATALOG, SOUND_EVENTS } from "../../addon/BgmJukeboxBP/scripts/data/catalog_data.js";

setWallClockForTesting(nowMs);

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
  try {
    await fn();
    results.push({ ok: true, name: `${currentGroup} / ${name}` });
  } catch (err) {
    results.push({ ok: false, name: `${currentGroup} / ${name}`, err });
  }
}

// --- ヘルパー ----------------------------------------------------------------

const DIM_ID = "minecraft:overworld";
const LOC = { x: 12, y: 64, z: 7 };

function setupBlock(location = LOC) {
  const dimension = world.getDimension(DIM_ID);
  dimension.setBlockType(location, BLOCK_ID);
  return dimension.getBlock(location);
}

function sampleCatalog() {
  return buildCatalog(CATALOG, SOUND_EVENTS);
}

/** `MessageFormData` のボタンは文字列、`ActionFormData` は {label} なので両方読む。 */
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

/** 押した画面のうち最後のもの。 */
function lastForm() {
  return formLog[formLog.length - 1];
}

// --- 持ち方（favorites.js） ---------------------------------------------------

group("履歴の持ち方");

await test("空のときは空配列", async () => {
  const player = new FakePlayer("hist-empty");
  assert.deepEqual(getHistorySongIds(player), []);
});

await test("新しい順に並ぶ", async () => {
  const player = new FakePlayer("hist-order");
  pushHistory(player, "sample_cat");
  pushHistory(player, "sample_stal");
  pushHistory(player, "sample_13");
  assert.deepEqual(getHistorySongIds(player), ["sample_13", "sample_stal", "sample_cat"]);
});

await test("同じ曲は二度入らず先頭へ上がる", async () => {
  const player = new FakePlayer("hist-dedupe");
  pushHistory(player, "sample_cat");
  pushHistory(player, "sample_stal");
  pushHistory(player, "sample_cat");
  assert.deepEqual(getHistorySongIds(player), ["sample_cat", "sample_stal"]);
});

await test("1曲を繰り返しても埋まらない", async () => {
  const player = new FakePlayer("hist-repeat");
  for (let i = 0; i < 10; i += 1) pushHistory(player, "sample_far");
  assert.deepEqual(getHistorySongIds(player), ["sample_far"]);
});

await test(`MAX_HISTORY（${MAX_HISTORY}）を超えると古いものから落ちる`, async () => {
  const player = new FakePlayer("hist-cap");
  const ids = ["a", "b", "c", "d", "e", "f", "g"];
  for (const id of ids) pushHistory(player, id);
  const got = getHistorySongIds(player);
  assert.equal(got.length, MAX_HISTORY);
  assert.deepEqual(got, ids.slice(-MAX_HISTORY).reverse());
});

await test("空文字や文字列でない id は入れない", async () => {
  const player = new FakePlayer("hist-bad");
  pushHistory(player, "");
  pushHistory(player, undefined);
  pushHistory(player, 3);
  assert.deepEqual(getHistorySongIds(player), []);
});

await test("お気に入りとは別の入れ物（片方を触っても混ざらない）", async () => {
  const player = new FakePlayer("hist-separate");
  pushHistory(player, "sample_cat");
  toggleFavorite(player, "sample_stal");
  assert.deepEqual(getHistorySongIds(player), ["sample_cat"]);
  assert.equal(player.getDynamicProperty(DP_PLAYER_HISTORY), "sample_cat");
});

await test("パックから消えた曲は読むときに落ちる", async () => {
  const player = new FakePlayer("hist-missing");
  pushHistory(player, "sample_cat");
  pushHistory(player, "no_such_song");
  pushHistory(player, "sample_stal");
  const songs = resolveFavorites(sampleCatalog(), getHistorySongIds(player));
  assert.deepEqual(
    songs.map((s) => s.id),
    ["sample_stal", "sample_cat"]
  );
});

// --- 入口（ui.js） -----------------------------------------------------------

group("履歴の入口");

await test("履歴が無いとカテゴリ選択に出ない", async () => {
  const block = setupBlock();
  const player = new FakePlayer("hist-ui-none");
  pressLabels(["ジュークボックスとして再生"]);
  await settle(openMainMenu(player, block, sampleCatalog()));

  const labels = lastForm().buttons.map(labelOf);
  assert.ok(
    !labels.some((l) => l.includes("最近かけた曲")),
    labels.join(" / ")
  );
});

await test("1曲でもあればカテゴリ選択の先頭に出る", async () => {
  const block = setupBlock();
  const player = new FakePlayer("hist-ui-one");
  pushHistory(player, "sample_cat");
  pressLabels(["ジュークボックスとして再生"]);
  await settle(openMainMenu(player, block, sampleCatalog()));

  const labels = lastForm().buttons.map(labelOf);
  assert.equal(labels[0], "最近かけた曲", labels.join(" / "));
});

await test("お気に入りと並んでも履歴が先頭", async () => {
  const block = setupBlock();
  const player = new FakePlayer("hist-ui-both");
  pushHistory(player, "sample_cat");
  toggleFavorite(player, "sample_stal");
  pressLabels(["ジュークボックスとして再生"]);
  await settle(openMainMenu(player, block, sampleCatalog()));

  const labels = lastForm().buttons.map(labelOf);
  assert.deepEqual(labels.slice(0, 2), ["最近かけた曲", "お気に入りから選ぶ"], labels.join(" / "));
});

await test("メインメニューには足していない（ボタン列は変えない）", async () => {
  const player = new FakePlayer("hist-ui-main");
  pushHistory(player, "sample_cat");
  const buttons = buildMainMenuButtons({});
  assert.ok(
    !buttons.some((b) => b.label.includes("最近かけた曲")),
    buttons.map((b) => b.label).join(" / ")
  );
});

await test("ゲーム内に出す文字は日本語と ASCII だけ", async () => {
  const block = setupBlock();
  const player = new FakePlayer("hist-ui-ascii");
  pushHistory(player, "sample_cat");
  pressLabels(["ジュークボックスとして再生", "最近かけた曲"]);
  await settle(openMainMenu(player, block, sampleCatalog()));

  // 記号（★ ♪ ⚙ → 等）は実機で □ になるので使わない。
  const text = [lastForm().body || "", ...lastForm().buttons.map(labelOf)].join("\n");
  const bad = [...text].filter((ch) => /[ -⯿︀-️]/.test(ch));
  assert.deepEqual(bad, [], `使えない記号: ${bad.join(" ")}`);
});

// --- 一覧（ui.js） -----------------------------------------------------------

group("履歴の一覧");

await test("新しい順に並び、末尾は戻る", async () => {
  const block = setupBlock();
  const player = new FakePlayer("hist-list-order");
  pushHistory(player, "sample_cat");
  pushHistory(player, "sample_stal");
  pushHistory(player, "sample_13");
  pressLabels(["ジュークボックスとして再生", "最近かけた曲"]);
  await settle(openMainMenu(player, block, sampleCatalog()));

  const labels = lastForm().buttons.map(labelOf);
  assert.deepEqual(labels, ["13", "Stal", "Cat", "戻る"], labels.join(" / "));
  assert.ok(lastForm().body.includes("新しい順"), lastForm().body);
});

await test("選ぶと鳴る", async () => {
  const block = setupBlock();
  const player = new FakePlayer("hist-list-play");
  pushHistory(player, "sample_stal");
  pushHistory(player, "sample_13");
  pressLabels(["ジュークボックスとして再生", "最近かけた曲", "Stal"]);
  await settle(openMainMenu(player, block, sampleCatalog()));

  assert.equal(getActiveSongId(DIM_ID, LOC), "sample_stal");
});

await test("消えた曲は一覧に出ない（鳴らせない曲を押させない）", async () => {
  const block = setupBlock();
  const player = new FakePlayer("hist-list-missing");
  pushHistory(player, "sample_cat");
  pushHistory(player, "no_such_song");
  pressLabels(["ジュークボックスとして再生", "最近かけた曲"]);
  await settle(openMainMenu(player, block, sampleCatalog()));

  const labels = lastForm().buttons.map(labelOf);
  assert.deepEqual(labels, ["Cat", "戻る"], labels.join(" / "));
});

await test("消えた曲だけなら一覧を開かずメッセージ", async () => {
  const block = setupBlock();
  const player = new FakePlayer("hist-list-allmissing");
  pushHistory(player, "no_such_song");
  pressLabels(["ジュークボックスとして再生", "最近かけた曲"]);
  await settle(openMainMenu(player, block, sampleCatalog()));

  assert.ok(
    player.messages.some((m) => m.includes("最近かけた曲はまだありません")),
    player.messages.join(" / ")
  );
});

await test("戻るでメインメニューに帰る（お気に入り一覧と同じ）", async () => {
  const block = setupBlock();
  const player = new FakePlayer("hist-list-back");
  pushHistory(player, "sample_cat");
  pressLabels(["ジュークボックスとして再生", "最近かけた曲", "戻る"]);
  await settle(openMainMenu(player, block, sampleCatalog()));

  const labels = lastForm().buttons.map(labelOf);
  assert.ok(labels.includes("ジュークボックスとして再生"), labels.join(" / "));
  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
});

await test("個人BGMからも同じ入口で開ける", async () => {
  const block = setupBlock();
  const player = new FakePlayer("hist-list-solo");
  pushHistory(player, "sample_far");
  pressLabels(["個人BGMとして再生", "最近かけた曲"]);
  await settle(openMainMenu(player, block, sampleCatalog()));

  const labels = lastForm().buttons.map(labelOf);
  assert.deepEqual(labels, ["Far", "戻る"], labels.join(" / "));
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
