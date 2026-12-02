// 担当 D（アドオンの UI とコマンド）で足した 5 つのぶんのテスト。
//
// 実行: node tools/harness/test_ui_extras.mjs
//
// `tools/harness/test.mjs` は 5000 行の 1 枚で全員が衝突するので触らず、
// 同じ書き方（スタブ越しに実スクリプトを読む・ミニランナー）で自己完結させる。

import assert from "node:assert/strict";
import {
  world,
  system,
  particleLog,
  settle,
  resetStub,
  nowMs,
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
import {
  buildMainMenuButtons,
  buildRemoteMenuButtons,
  buildBulkFields,
  readBulkValues,
  openMainMenu,
  openRemoteMenu,
  openAreaMenu,
  openActiveListMenu,
} from "../../addon/BgmJukeboxBP/scripts/ui.js";
import {
  requestJukeboxPlay,
  getActiveSongId,
  resetPlaybackState,
  setWallClockForTesting,
  listActiveJukeboxes,
} from "../../addon/BgmJukeboxBP/scripts/playback.js";
import * as settingsModule from "../../addon/BgmJukeboxBP/scripts/settings.js";
import * as remoteModule from "../../addon/BgmJukeboxBP/scripts/remote.js";
import * as votingModule from "../../addon/BgmJukeboxBP/scripts/voting.js";
import { resetRangeViewForTesting } from "../../addon/BgmJukeboxBP/scripts/rangeview.js";
import {
  BLOCK_ID,
  BLOCK_AREA_ID,
  DP_AREA_LINK_PREFIX,
  ITEM_REMOTE_ID,
  RANGE_VIEW_PARTICLE,
  MAX_ACTIVE_LIST,
  blockKey,
} from "../../addon/BgmJukeboxBP/scripts/constants.js";
import { CATALOG, SOUND_EVENTS } from "../../addon/BgmJukeboxBP/scripts/data/catalog_data.js";

// ループの再生し直しは実時刻を基準にするので、ハーネスの模擬時計に差し替える。
setWallClockForTesting(nowMs);

// main.js は読み込んだ時点でイベントを購読する。scriptevent を撃つために要る。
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
const OTHER_LOC = { x: 20, y: 64, z: 5 };

function setupBlock(location = LOC) {
  const dimension = world.getDimension(DIM_ID);
  dimension.setBlockType(location, BLOCK_ID);
  return dimension.getBlock(location);
}

/** 同梱サンプルカタログ。main.js が読むのもこれなので、コマンドの曲名はここから。 */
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

/**
 * 設定 → まとめ画面まで進み、**指定した行だけ**値を差し替えて送る。
 * `test.mjs` の同名ヘルパーと同じ考え方（必要なぶんだけ写した）。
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
    const selection = form.buttons.findIndex((b) => labelOf(b).includes(sequence[index]));
    if (selection < 0) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    index += 1;
    return { canceled: false, selection };
  });
}

/** 設定画面（スイッチ・つまみ・選択の 1 枚）かどうか。移動用の行の有無で見る。 */
function isSettingsModal(form) {
  return Boolean(form.controls && form.controls.some((c) => c.label === "ほかの設定を開く"));
}

/**
 * 設定画面をそのまま送る。ただし手順の次が「ほかの設定を開く」の行き先なら、
 * それを選んで送る（`test.mjs` の同名ヘルパーと同じ考え方）。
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

/** ボタンの手順を押す。途中に挟まる設定画面は `replySettingsModal` が通す。 */
function pressByLabel(sequence) {
  const state = { index: 0 };
  setFormResponder((form) => {
    if (isSettingsModal(form)) return replySettingsModal(form, sequence, state);
    if (state.index >= sequence.length) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    const selection = (form.buttons || []).findIndex((b) =>
      labelOf(b).includes(sequence[state.index])
    );
    if (selection < 0) {
      return { canceled: true, cancelationReason: FormCancelationReason.UserClosed };
    }
    state.index += 1;
    return { canceled: false, selection };
  });
}

function playerWithRemote(id) {
  remoteModule.resetRemoteStateForTesting();
  const player = new FakePlayer(id);
  player.setHeldItem(new FakeItemStack(ITEM_REMOTE_ID));
  return player;
}

function linkTo(player, location = LOC) {
  return remoteModule.setRemoteLink(player, DIM_ID, location);
}

function emit(id, message, sourceEntity, sourceBlock) {
  system.afterEvents.scriptEventReceive.emit({ id, message, sourceEntity, sourceBlock });
}

/** 枠に使うパーティクルだけを拾う（再生中の音符と混ざらないように）。 */
function rangeParticles() {
  return particleLog.filter((p) => p.id === RANGE_VIEW_PARTICLE);
}

// --- (a) /scriptevent bgmjb:play / stop ----------------------------------------

group("コマンドで鳴らす・止める");

await test("bgmjb:play で曲 id を指定して鳴る", () => {
  setupBlock();
  const player = playerWithRemote("cmd-play-id");
  linkTo(player);

  emit("bgmjb:play", "sample_cat", player);

  assert.equal(getActiveSongId(DIM_ID, LOC), "sample_cat");
  assert.ok(
    player.messages.some((m) => m.includes("再生:")),
    player.messages.join(" / ")
  );
});

await test("bgmjb:play は名前の一部でも 1 曲に絞れれば鳴る", () => {
  setupBlock();
  const player = playerWithRemote("cmd-play-name");
  linkTo(player);

  emit("bgmjb:play", "Mellohi", player);

  assert.equal(getActiveSongId(DIM_ID, LOC), "sample_mellohi");
});

await test("名前が 2 曲以上に当たったら鳴らさず候補を出す", () => {
  setupBlock();
  const player = playerWithRemote("cmd-play-ambiguous");
  linkTo(player);

  // "a" は Cat / Stal / Far / Wait に当たる。
  // 黙って 1 曲目を選ぶと、狙っていない曲が鳴るうえ理由も分からない。
  emit("bgmjb:play", "a", player);

  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
  const said = player.messages.join(" / ");
  assert.ok(said.includes("曲当たりました"), said);
  assert.ok(said.includes("sample_cat"), "候補の曲 id が出ること");
  assert.ok(said.includes("sample_stal"), said);
});

await test("当たる曲が無ければ理由を伝える", () => {
  setupBlock();
  const player = playerWithRemote("cmd-play-miss");
  linkTo(player);

  emit("bgmjb:play", "そんな曲はない", player);

  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
  assert.ok(
    player.messages.some((m) => m.includes("当たる曲がありません")),
    player.messages.join(" / ")
  );
});

await test("bgmjb:play は引数なしなら使い方を出す", () => {
  setupBlock();
  const player = playerWithRemote("cmd-play-empty");
  linkTo(player);

  emit("bgmjb:play", "", player);

  assert.ok(
    player.messages.some((m) => m.includes("使い方")),
    player.messages.join(" / ")
  );
});

await test("bgmjb:stop で見ている台 / リモコンの登録先が止まる", () => {
  const block = setupBlock();
  const player = playerWithRemote("cmd-stop");
  linkTo(player);
  requestJukeboxPlay(block, sampleCatalog().songsById.get("sample_cat"), player);
  assert.equal(getActiveSongId(DIM_ID, LOC), "sample_cat");

  emit("bgmjb:stop", "", player);

  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
});

await test("ロックされた台はコマンドでも断る", () => {
  setupBlock();
  const owner = new FakePlayer("cmd-lock-owner");
  settingsModule.setJukeboxOwner(DIM_ID, LOC, owner);
  const player = playerWithRemote("cmd-lock-other");
  linkTo(player);

  emit("bgmjb:play", "sample_cat", player);

  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
  assert.ok(
    player.messages.some((m) => m.includes("ロック")),
    player.messages.join(" / ")
  );
});

await test("bgmjb:playat は座標の台を鳴らす", () => {
  setupBlock(OTHER_LOC);
  const player = new FakePlayer("cmd-playat");
  world.getDimension(DIM_ID).addPlayer(player, { x: 0, y: 64, z: 0 });

  emit("bgmjb:playat", "20 64 5 sample_stal", player);

  assert.equal(getActiveSongId(DIM_ID, OTHER_LOC), "sample_stal");
  // 見ている台でもリモコンの登録先でもないので、座標を返事に出す。
  assert.ok(
    player.messages.some((m) => m.includes("20, 64, 5")),
    player.messages.join(" / ")
  );
});

await test("bgmjb:playat はコマンドブロックから（実行者なしで）も鳴る", () => {
  const block = setupBlock(OTHER_LOC);
  const dimension = world.getDimension(DIM_ID);

  // `ev.sourceEntity` が無い経路。落ちないことがまず大事。
  emit("bgmjb:playat", "20 64 5 sample_stal", undefined, { dimension });

  assert.equal(getActiveSongId(DIM_ID, OTHER_LOC), "sample_stal");
  assert.ok(block, "ブロックはそのまま");
});

await test("bgmjb:stopat はコマンドブロックからも止められる", () => {
  const block = setupBlock(OTHER_LOC);
  const dimension = world.getDimension(DIM_ID);
  requestJukeboxPlay(block, sampleCatalog().songsById.get("sample_cat"), undefined);
  assert.equal(getActiveSongId(DIM_ID, OTHER_LOC), "sample_cat");

  emit("bgmjb:stopat", "20 64 5", undefined, { dimension });

  assert.equal(getActiveSongId(DIM_ID, OTHER_LOC), undefined);
});

await test("台が無い座標では何も起きず理由が出る", () => {
  const player = new FakePlayer("cmd-nowhere");
  world.getDimension(DIM_ID).addPlayer(player, { x: 0, y: 64, z: 0 });

  emit("bgmjb:playat", "1 2 3 sample_cat", player);

  assert.equal(getActiveSongId(DIM_ID, { x: 1, y: 2, z: 3 }), undefined);
  assert.ok(
    player.messages.some((m) => m.includes("ジュークボックスがありません")),
    player.messages.join(" / ")
  );
});

await test("座標が読めなければ使い方を出す", () => {
  const player = new FakePlayer("cmd-badcoord");
  world.getDimension(DIM_ID).addPlayer(player, { x: 0, y: 64, z: 0 });

  emit("bgmjb:playat", "ここ sample_cat", player);

  assert.ok(
    player.messages.some((m) => m.includes("使い方")),
    player.messages.join(" / ")
  );
});

await test("bgmjb:playat もロックされた台は断る", () => {
  setupBlock(OTHER_LOC);
  settingsModule.setJukeboxOwner(DIM_ID, OTHER_LOC, new FakePlayer("at-owner"));
  const player = new FakePlayer("at-other");
  world.getDimension(DIM_ID).addPlayer(player, { x: 0, y: 64, z: 0 });

  emit("bgmjb:playat", "20 64 5 sample_cat", player);

  assert.equal(getActiveSongId(DIM_ID, OTHER_LOC), undefined);
  assert.ok(
    player.messages.some((m) => m.includes("ロック")),
    player.messages.join(" / ")
  );
});

// --- (b) 台の設定を別の台へ写す --------------------------------------------------

group("台の設定を別の台へ写す");

/** 写し元に「写る設定」と「写らない設定」を仕込む。 */
function prepareSource(player) {
  const block = setupBlock(LOC);
  settingsModule.setJukeboxRadius(DIM_ID, LOC, 32);
  settingsModule.setJukeboxVolume(DIM_ID, LOC, 0.5);
  settingsModule.setSongGapSeconds(DIM_ID, LOC, 5);
  // 写らないもの。
  settingsModule.setJukeboxName(DIM_ID, LOC, "写し元の台");
  settingsModule.setJukeboxOwner(DIM_ID, LOC, player);
  return block;
}

await test("覚えて貼ると設定が移る（名前と持ち主は写らない）", async () => {
  const player = new FakePlayer("copy-ok");
  const source = prepareSource(player);
  const target = setupBlock(OTHER_LOC);

  pressLabels(["この台の設定を覚える"]);
  await settle(openMainMenu(player, source, sampleCatalog()));
  assert.equal(settingsModule.getCopySource(player), blockKey(DIM_ID, LOC));

  pressLabels(["覚えた設定を貼る", "貼る"]);
  await settle(openMainMenu(player, target, sampleCatalog()));

  assert.equal(settingsModule.getJukeboxRadius(DIM_ID, OTHER_LOC), 32);
  assert.equal(settingsModule.getJukeboxVolume(DIM_ID, OTHER_LOC), 0.5);
  assert.equal(settingsModule.getSongGapSeconds(DIM_ID, OTHER_LOC), 5);
  // 名前・持ち主は写さない（同じ名前の台が並ぶ／他人の台を自分のものにできる）。
  assert.equal(settingsModule.getJukeboxName(DIM_ID, OTHER_LOC), undefined);
  assert.equal(settingsModule.getJukeboxOwner(DIM_ID, OTHER_LOC), undefined);
  assert.ok(
    player.messages.some((m) => m.includes("項目を写しました")),
    player.messages.join(" / ")
  );
});

await test("貼るボタンには写し元の呼び名が出る", async () => {
  const player = new FakePlayer("copy-label");
  const source = prepareSource(player);
  const target = setupBlock(OTHER_LOC);

  pressLabels(["この台の設定を覚える"]);
  await settle(openMainMenu(player, source, sampleCatalog()));

  pressLabels([]); // 開いて閉じるだけ
  await settle(openMainMenu(player, target, sampleCatalog()));

  const menu = formLog[formLog.length - 1];
  assert.ok(
    menu.buttons.some((b) => b.includes("覚えた設定を貼る: 写し元の台")),
    menu.buttons.join(" / ")
  );
});

await test("確認でやめたら何も変わらない", async () => {
  const player = new FakePlayer("copy-cancel");
  const source = prepareSource(player);
  const target = setupBlock(OTHER_LOC);

  pressLabels(["この台の設定を覚える"]);
  await settle(openMainMenu(player, source, sampleCatalog()));

  pressLabels(["覚えた設定を貼る", "やめる"]);
  await settle(openMainMenu(player, target, sampleCatalog()));

  assert.equal(settingsModule.getJukeboxRadius(DIM_ID, OTHER_LOC), 16);
  assert.ok(
    !player.messages.some((m) => m.includes("項目を写しました")),
    player.messages.join(" / ")
  );
});

await test("写し元が壊されていたら断って覚えを消す", async () => {
  const player = new FakePlayer("copy-gone");
  const target = setupBlock(OTHER_LOC);
  // 台が無い座標を覚えている状態。
  settingsModule.setCopySource(player, blockKey(DIM_ID, LOC));

  pressLabels(["覚えた設定を貼る"]);
  await settle(openMainMenu(player, target, sampleCatalog()));

  assert.equal(settingsModule.getCopySource(player), undefined);
  assert.ok(
    player.messages.some((m) => m.includes("覚えた台が見つかりません")),
    player.messages.join(" / ")
  );
});

await test("ロックされた貼り先は断る", async () => {
  const player = new FakePlayer("copy-locked");
  const source = prepareSource(player);
  const target = setupBlock(OTHER_LOC);
  settingsModule.setJukeboxOwner(DIM_ID, OTHER_LOC, new FakePlayer("someone-else"));

  pressLabels(["この台の設定を覚える"]);
  await settle(openMainMenu(player, source, sampleCatalog()));

  pressLabels(["覚えた設定を貼る", "貼る"]);
  await settle(openMainMenu(player, target, sampleCatalog()));

  assert.equal(settingsModule.getJukeboxRadius(DIM_ID, OTHER_LOC), 16);
  assert.ok(
    player.messages.some((m) => m.includes("ロック")),
    player.messages.join(" / ")
  );
});

await test("設定を 1 つも持たない台には「覚える」を出さない", () => {
  // 全部既定値の台を覚えて貼ると、貼り先の設定が既定値に戻るだけになる。
  const ids = buildMainMenuButtons({ copy: { canRemember: false } }).map((b) => b.id);
  assert.ok(!ids.includes("copy_remember"), ids.join(" / "));

  const withSettings = buildMainMenuButtons({ copy: { canRemember: true } }).map((b) => b.id);
  assert.ok(withSettings.includes("copy_remember"));
  assert.ok(!withSettings.includes("copy_paste"), "覚えていなければ貼る行は出さない");
});

// --- (c) 鳴っている台の一覧・全部止める ------------------------------------------

group("鳴っている台の一覧");

/** 2 台鳴らして、開いた一覧を返せる状態にする。 */
function playTwo(player) {
  const catalog = sampleCatalog();
  const a = setupBlock(LOC);
  const b = setupBlock(OTHER_LOC);
  requestJukeboxPlay(a, catalog.songsById.get("sample_cat"), player);
  requestJukeboxPlay(b, catalog.songsById.get("sample_stal"), player);
  assert.equal(listActiveJukeboxes().length, 2);
  return { catalog, a, b };
}

await test("鳴っている台が曲名と距離つきでボタンに出る", async () => {
  const player = new FakePlayer("list-show");
  world.getDimension(DIM_ID).addPlayer(player, { x: 10, y: 64, z: -3 });
  const { catalog } = playTwo(player);

  pressLabels([]); // 開いて閉じる
  await settle(openActiveListMenu(player, catalog, undefined));

  const menu = formLog[formLog.length - 1];
  assert.ok(menu.buttons.some((b) => b.includes("Cat")), menu.buttons.join(" / "));
  assert.ok(menu.buttons.some((b) => b.includes("Stal")), menu.buttons.join(" / "));
  assert.ok(menu.buttons.some((b) => b.includes("ブロック先")), "自分からの距離が出る");
  assert.ok(menu.buttons.some((b) => b.includes("全部止める")));
});

await test("押した台だけ止まる", async () => {
  const player = new FakePlayer("list-stop-one");
  world.getDimension(DIM_ID).addPlayer(player, { x: 10, y: 64, z: -3 });
  const { catalog } = playTwo(player);

  pressLabels(["Cat"]);
  await settle(openActiveListMenu(player, catalog, undefined));

  assert.equal(getActiveSongId(DIM_ID, LOC), undefined);
  assert.equal(getActiveSongId(DIM_ID, OTHER_LOC), "sample_stal");
});

await test("全部止めるは確認を経てから止める", async () => {
  const player = new FakePlayer("list-stop-all");
  world.getDimension(DIM_ID).addPlayer(player, { x: 10, y: 64, z: -3 });
  const { catalog } = playTwo(player);

  pressLabels(["全部止める", "全部止める"]);
  await settle(openActiveListMenu(player, catalog, undefined));

  assert.equal(listActiveJukeboxes().length, 0);
  assert.ok(
    player.messages.some((m) => m.includes("2 台を止めました")),
    player.messages.join(" / ")
  );
});

await test("確認でやめたら他人の曲は止まらない", async () => {
  const player = new FakePlayer("list-stop-all-cancel");
  world.getDimension(DIM_ID).addPlayer(player, { x: 10, y: 64, z: -3 });
  const { catalog } = playTwo(player);

  // 「全部止める」→「やめる」。そのあと一覧が開き直るので閉じる。
  pressLabels(["全部止める", "やめる"]);
  await settle(openActiveListMenu(player, catalog, undefined));

  assert.equal(listActiveJukeboxes().length, 2);
});

await test("1 台も鳴っていなければその旨を出して戻る", async () => {
  const player = new FakePlayer("list-empty");
  pressLabels([]);
  await settle(openActiveListMenu(player, sampleCatalog(), undefined));

  const menu = formLog[formLog.length - 1];
  assert.ok(menu.body.includes("鳴っていません"), menu.body);
});

await test("ディメンションが違う台は距離を出さない", async () => {
  const player = new FakePlayer("list-otherdim");
  world.getDimension("minecraft:the_nether").addPlayer(player, { x: 0, y: 64, z: 0 });
  const catalog = sampleCatalog();
  const block = setupBlock(LOC);
  requestJukeboxPlay(block, catalog.songsById.get("sample_cat"), player);

  pressLabels([]);
  await settle(openActiveListMenu(player, catalog, undefined));

  const menu = formLog[formLog.length - 1];
  assert.ok(menu.buttons.some((b) => b.includes("別のディメンション")), menu.buttons.join(" / "));
});

await test("入口は台のメニューとリモコンの両方に出る", () => {
  // 台のメニューは「この台以外に鳴っている台がある」ときだけ。
  // **数で見てはいけない** — 目の前の台が鳴っていないときに遠くの 1 台を
  // 探せなくなり、この一覧の主目的が失われる。
  const hasEntry = (opts) =>
    buildMainMenuButtons(opts).some((b) => b.id === "active_list");
  // 鳴っているのは目の前のこの台だけ → 出さない（「停止」で足りる）。
  assert.ok(!hasEntry({ activeCount: 1, activeElsewhere: false }));
  // 遠くの 1 台だけが鳴っている → 出す。これが探せないと意味が無い。
  assert.ok(hasEntry({ activeCount: 1, activeElsewhere: true }));
  // この台とほかの台が鳴っている → 出す。
  assert.ok(hasEntry({ activeCount: 2, activeElsewhere: true }));
  // 1 台も鳴っていない → 出さない。
  assert.ok(!hasEntry({ activeCount: 0, activeElsewhere: false }));
  // リモコンは離れた場所から開くので 1 台でも出す。
  assert.ok(buildRemoteMenuButtons({ activeCount: 1 }).some((b) => b.id === "active_list"));
  assert.ok(!buildRemoteMenuButtons({ activeCount: 0 }).some((b) => b.id === "active_list"));
});

await test("リモコンからも一覧を開いて止められる", async () => {
  const player = playerWithRemote("list-remote");
  world.getDimension(DIM_ID).addPlayer(player, { x: 0, y: 64, z: 0 });
  const { catalog } = playTwo(player);
  linkTo(player);

  pressLabels(["鳴っている台", "Stal"]);
  await settle(openRemoteMenu(player, catalog));

  assert.equal(getActiveSongId(DIM_ID, OTHER_LOC), undefined);
  assert.equal(getActiveSongId(DIM_ID, LOC), "sample_cat", "押した台だけ止まる");
});

await test("一覧に出す台は MAX_ACTIVE_LIST までに切る", async () => {
  const player = new FakePlayer("list-cap");
  world.getDimension(DIM_ID).addPlayer(player, { x: 0, y: 64, z: 0 });
  const catalog = sampleCatalog();
  const song = catalog.songsById.get("sample_cat");
  for (let i = 0; i < MAX_ACTIVE_LIST + 3; i++) {
    const block = setupBlock({ x: i * 2, y: 64, z: 40 });
    requestJukeboxPlay(block, song, player);
  }
  assert.equal(listActiveJukeboxes().length, MAX_ACTIVE_LIST + 3);

  pressLabels([]);
  await settle(openActiveListMenu(player, catalog, undefined));

  const menu = formLog[formLog.length - 1];
  // 台のぶん + 「全部止める」+ 「戻る」
  assert.equal(menu.buttons.length, MAX_ACTIVE_LIST + 2);
  assert.ok(menu.body.includes(`${MAX_ACTIVE_LIST} 台まで`), menu.body);
});

// --- (d) 範囲をパーティクルで見せる ---------------------------------------------

group("聞こえる範囲を枠で見せる");

await test("範囲を変えたときだけ枠が出る", async () => {
  const block = setupBlock();
  const player = new FakePlayer("range-changed");

  pressBulkSettings({ 聞こえる範囲: 32 });
  await settle(openMainMenu(player, block, sampleCatalog()));

  assert.ok(rangeParticles().length > 0, "範囲を変えたら枠が出る");
});

await test("範囲を触っていない人には枠が出ない", async () => {
  const block = setupBlock();
  const player = new FakePlayer("range-untouched");

  pressBulkSettings({ 音符を出す: false });
  await settle(openMainMenu(player, block, sampleCatalog()));

  assert.equal(settingsModule.getParticleEnabled(DIM_ID, LOC), false, "ほかの設定は入る");
  assert.equal(rangeParticles().length, 0, "毎回出すと枠が邪魔になる");
});

await test("何も変えずに送れば枠も出ない", async () => {
  const block = setupBlock();
  const player = new FakePlayer("range-nochange");

  pressBulkSettings({});
  await settle(openMainMenu(player, block, sampleCatalog()));

  assert.equal(rangeParticles().length, 0);
});

await test("エリア標のメニューを閉じると、その台の箱の枠が出る", async () => {
  // 標を何個置いたかは数だけでは分からない。箱になっているかは形で確かめる。
  const dimension = world.getDimension(DIM_ID);
  setupBlock();
  const key = blockKey(DIM_ID, LOC);
  for (const marker of [
    { x: 4, y: 60, z: -10 },
    { x: 16, y: 70, z: 4 },
  ]) {
    dimension.setBlockType(marker, BLOCK_AREA_ID);
    memoryModule.setBlockLink(DP_AREA_LINK_PREFIX, DIM_ID, marker, key);
  }
  const player = new FakePlayer("range-area");

  pressLabels([]); // 開いて閉じる
  await settle(openAreaMenu(player, dimension, { x: 4, y: 60, z: -10 }, sampleCatalog()));

  const points = rangeParticles();
  assert.ok(points.length > 0, "閉じた直後に枠が出る");
  // 箱の枠なので、球（台の周り 16 ブロック）には収まらない広がりになる。
  assert.ok(
    points.some((p) => p.location.x <= 5 && p.location.z <= -9),
    "標の側の角まで枠が届く"
  );
});

await test("リンクを解除したときは枠を出さない", async () => {
  const dimension = world.getDimension(DIM_ID);
  setupBlock();
  const marker = { x: 4, y: 60, z: -10 };
  dimension.setBlockType(marker, BLOCK_AREA_ID);
  memoryModule.setBlockLink(DP_AREA_LINK_PREFIX, DIM_ID, marker, blockKey(DIM_ID, LOC));
  const player = new FakePlayer("range-area-unlink");

  pressLabels(["リンクを解除"]);
  await settle(openAreaMenu(player, dimension, marker, sampleCatalog()));

  assert.equal(rangeParticles().length, 0, "繋ぎ先が無くなった台の範囲は出さない");
});

await test("枠が出せない環境でも設定は入る", async () => {
  const block = setupBlock();
  const player = new FakePlayer("range-broken");
  world.getDimension(DIM_ID).breakParticles(true);

  pressBulkSettings({ 聞こえる範囲: 48 });
  await settle(openMainMenu(player, block, sampleCatalog()));

  assert.equal(settingsModule.getJukeboxRadius(DIM_ID, LOC), 48);
});

// --- (e) 歌詞の ON/OFF ----------------------------------------------------------

group("歌詞のスイッチ");

/** まとめ設定の行を、値の配列と 1 本で往復させる。 */
function roundTrip(state) {
  const fields = buildBulkFields({ ...state, lyrics: false });
  const at = fields.findIndex((f) => f.id === "lyrics");
  assert.ok(at >= 0, `歌詞の行が無い: ${fields.map((f) => f.id).join(" / ")}`);
  const values = fields.map((f) => f.value);
  values[at] = true;
  const read = readBulkValues(fields, values);
  assert.equal(read.ok, true);
  assert.deepEqual(
    read.changed.map((c) => c.field.id),
    ["lyrics"],
    `並びがずれている: ${fields.map((f) => f.id).join(" / ")}`
  );
  return fields;
}

await test("行が消える条件でも歌詞のスイッチだけが読み取られる", () => {
  // 🔴 ここがずれると、台の設定に自分の歌詞のスイッチが書き込まれる。
  roundTrip({ hasJukebox: false });
  roundTrip({ hasJukebox: true });
  roundTrip({ hasJukebox: true, locked: true, lockedByOther: true });
  roundTrip({
    hasJukebox: true,
    openTargets: [
      { value: "", label: "開かない" },
      { value: "individual", label: "1つずつ変える" },
    ],
  });
});

await test("歌詞の行は再生中のバーの隣に置く", () => {
  const ids = buildBulkFields({ hasJukebox: false, lyrics: false }).map((f) => f.id);
  assert.equal(ids[ids.indexOf("lyrics") - 1], "progress");
});

await test("渡されなければ歌詞の行は出さない（既存の並びを変えない）", () => {
  const ids = buildBulkFields({ hasJukebox: false }).map((f) => f.id);
  assert.deepEqual(ids, ["solo_loop", "solo_volume", "my_jukebox_volume", "solo_mode", "progress"]);
});

await test("まとめ設定のスイッチで歌詞を出せる", async () => {
  const block = setupBlock();
  const player = new FakePlayer("lyrics-bulk");
  assert.equal(settingsModule.getLyricsEnabled(player), false, "既定は出さない");

  pressBulkSettings({ 歌詞を出す: true });
  await settle(openMainMenu(player, block, sampleCatalog()));

  assert.equal(settingsModule.getLyricsEnabled(player), true);
  assert.ok(
    player.messages.some((m) => m.includes("歌詞を出す")),
    player.messages.join(" / ")
  );
});

await test("1つずつ変える画面にも歌詞の行がある（退避経路）", async () => {
  const block = setupBlock();
  const player = new FakePlayer("lyrics-individual");

  // 設定を開くと必ずスイッチの画面が 1 枚出る。そこから「1つずつ変える」へ移る。
  pressByLabel(["音量などの設定", "1つずつ変える"]);
  await settle(openMainMenu(player, block, sampleCatalog()));

  const bulk = formLog.find((f) => f.modal && f.title && f.title.includes("設定"));
  assert.ok(
    bulk.controls.some((c) => c.label.includes("歌詞を出す")),
    "まとめ画面（スイッチ）に出る"
  );
  const list = formLog[formLog.length - 1];
  assert.ok(list.buttons.some((b) => b.includes("歌詞を出す:")), list.buttons.join(" / "));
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
