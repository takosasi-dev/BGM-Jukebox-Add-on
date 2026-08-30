// エントリポイント。カタログの検証とイベント購読だけを担当する。
//
// UI を開くきっかけはブロックの右クリックだけに限定している（禁止事項 7-1）。
// カスタムコンポーネントは使わず world イベントで拾う方式にしてあるので、
// スクリプトが落ちてもブロック定義そのものは読み込まれる。

import { world, system } from "@minecraft/server";
import {
  BLOCK_ID,
  ITEM_REMOTE_ID,
  INTERACT_COOLDOWN_TICKS,
  SWEEP_INTERVAL_TICKS,
  SOLO_MODE_MUSIC,
  SOLO_MODE_PLAYSOUND,
  LOOP_DEFAULT,
  LOOP_ON,
  LOOP_OFF,
  REDSTONE_POLL_TICKS,
  MIN_RADIUS,
  MAX_RADIUS,
  RADIUS_STEP,
  blockKey,
} from "./constants.js";
import {
  setSoloMode,
  setSoloVolume,
  setJukeboxVolume,
  setJukeboxName,
  setJukeboxLoopMode,
  setSoloLoopMode,
  setJukeboxRadius,
  getRedstoneEnabled,
  getRedstoneFinishEnabled,
  loopModeLabel,
} from "./settings.js";
import { CATALOG, SOUND_EVENTS } from "./data/catalog_data.js";
import { buildCatalog } from "./catalog.js";
import { openMainMenu, openRemoteMenu, jukeboxLabel } from "./ui.js";
import { setRemoteLink, getRemoteLink } from "./remote.js";
import {
  onJukeboxRemoved,
  onPlayerLeft,
  requestJukeboxPlay,
  stopJukebox,
  markStopAtEnd,
  cancelStopAtEnd,
  getActiveSongId,
  buildMusicPlayCommand,
  buildSoloPlaySoundCommand,
  setCatalog as setPlaybackCatalog,
} from "./playback.js";
import {
  sweepOrphanedJukeboxMemory,
  listJukeboxMemory,
  getJukeboxLastSong,
} from "./memory.js";
import { setVoteWinnerHandler, cancelVote, onVoterLeft } from "./voting.js";

let catalog = { categories: [], songsById: new Map(), warnings: [] };
try {
  catalog = buildCatalog(CATALOG, SOUND_EVENTS);
} catch (err) {
  console.error(`[bgmjb] カタログの読み込みに失敗しました: ${err}`);
}
// プレイリスト（自分で組んだ曲順）を曲の実体に直すのに要る。
// 曲の切れ目ごとに突き合わせるので、再生側にも渡しておく。
setPlaybackCatalog(catalog);

// 投票が締め切られたら、勝った曲をそのジュークボックスで鳴らす。
// voting.js は playback.js を知らない（依存を注入で断ち切ってある）ので、
// つなぐ役はここが持つ。
setVoteWinnerHandler((dimensionId, location, songId, voters, ranked) => {
  const song = catalog.songsById.get(songId);
  if (!song) return; // 投票中にパックを作り直して曲が消えた場合
  let dimension;
  try {
    dimension = world.getDimension(dimensionId);
  } catch (err) {
    return;
  }
  let block;
  try {
    block = dimension.getBlock(location);
  } catch (err) {
    return; // チャンク未読み込み。鳴らしようがない
  }
  if (!block || block.typeId !== BLOCK_ID) return; // 投票中に壊された

  requestJukeboxPlay(block, song);

  const summary = ranked.map((entry) => `${entry.songName} ${entry.count}票`).join(" / ");
  for (const voter of voters) {
    // 投票中に抜けた人は voters に残らないよう voting.js 側で外している。
    // それでも sendMessage は失敗しうる（ログアウト直後の取りこぼし）ので握る。
    try {
      voter.sendMessage(`§a投票の結果: 「${song.displayName}」に決まりました！\n§7${summary}`);
    } catch (err) {
      // 何もしない
    }
  }
});

/** 5.1: 検証結果は必ずコンソールへ出す。サイレントに握りつぶさない（7-2）。 */
function reportCatalog() {
  for (const warning of catalog.warnings) {
    console.warn(`[bgmjb] ${warning}`);
  }
  const songCount = catalog.categories.reduce((n, c) => n + c.songs.length, 0);
  console.log(
    `[bgmjb] カタログ読み込み完了: ${catalog.categories.length} カテゴリ / ${songCount} 曲` +
      (catalog.warnings.length > 0 ? ` (警告 ${catalog.warnings.length} 件)` : "")
  );
}

world.afterEvents.worldLoad.subscribe(() => {
  reportCatalog();
});

// --- ブロック右クリック -----------------------------------------------------

const lastInteractTick = new Map();

/** 連打・イベントの二重発火を吸収する。true なら今回は処理してよい。 */
function takeInteractSlot(player) {
  const now = system.currentTick;
  const last = lastInteractTick.get(player.id);
  if (last !== undefined && now - last < INTERACT_COOLDOWN_TICKS) return false;
  lastInteractTick.set(player.id, now);
  return true;
}

/** リモコンのメニューを開く。イベントハンドラは読み取り専用なので必ず次ティックへ回す。 */
function scheduleRemoteMenu(player) {
  system.run(() => {
    openRemoteMenu(player, catalog).catch((err) => {
      console.warn(`[bgmjb] リモコンのメニュー処理でエラー: ${err}`);
    });
  });
}

world.beforeEvents.playerInteractWithBlock.subscribe((ev) => {
  const block = ev.block;
  if (!block) return;
  // 押しっぱなしで何度も発火するので初回だけ拾う。
  if (ev.isFirstEvent === false) return;

  const player = ev.player;
  const holdingRemote = Boolean(ev.itemStack) && ev.itemStack.typeId === ITEM_REMOTE_ID;
  const isJukebox = block.typeId === BLOCK_ID;

  if (holdingRemote) {
    const dimensionId = block.dimension.id;
    const location = { x: block.location.x, y: block.location.y, z: block.location.z };

    if (isJukebox) {
      // リモコンをジュークボックスに向けて右クリック = 登録。
      ev.cancel = true;
      if (!takeInteractSlot(player)) return;
      system.run(() => {
        const label = jukeboxLabel(dimensionId, location);
        const result = setRemoteLink(player, dimensionId, location, label);
        player.sendMessage(`§aリモコンを登録しました: §f${label}`);
        if (!result.perItem) {
          // リモコン 1 本ごとに持たせられなかった場合だけ知らせる。
          // 黙って挙動が変わると「2 本目を登録したら 1 本目が変わった」で混乱する。
          player.sendMessage(
            "§7このリモコンには書き込めなかったため、登録はプレイヤー単位になります" +
              "（リモコンを複数持っても登録先は 1 つです）。"
          );
        } else if (result.replaced) {
          player.sendMessage("§7登録は最大 5 台までです。一番古い登録を外しました。");
        }
        scheduleRemoteMenu(player);
      });
      return;
    }

    // ジュークボックス以外に向けた場合は、しゃがんでいるときだけメニューを開く。
    // しゃがまずに拾うと、チェストやドアをリモコン片手に開けなくなってしまう。
    if (player.isSneaking) {
      ev.cancel = true;
      if (!takeInteractSlot(player)) return;
      scheduleRemoteMenu(player);
    }
    return;
  }

  if (!isJukebox) return;

  // 手に持ったブロックを設置してしまわないようにする。
  ev.cancel = true;
  if (!takeInteractSlot(player)) return;

  const dimension = block.dimension;
  const location = { x: block.location.x, y: block.location.y, z: block.location.z };

  // beforeEvents のハンドラ内は読み取り専用コンテキストで、
  // ここで form.show() を呼んでもフォームは開かない。必ず次ティックへ回す。
  system.run(() => {
    let current;
    try {
      current = dimension.getBlock(location);
    } catch (err) {
      return;
    }
    if (!current || current.typeId !== BLOCK_ID) return;
    openMainMenu(player, current, catalog).catch((err) => {
      console.warn(`[bgmjb] メニュー処理でエラー: ${err}`);
    });
  });
});

// --- リモコンの右クリック（空中） ---------------------------------------------

// 何も無いところへ向けて使った場合はこちらで拾う。ブロックへ向けた場合は
// playerInteractWithBlock も飛ぶが、takeInteractSlot が二重に開くのを防ぐ。
try {
  world.afterEvents.itemUse.subscribe((ev) => {
    const item = ev.itemStack;
    if (!item || item.typeId !== ITEM_REMOTE_ID) return;
    const player = ev.source;
    if (!player || typeof player.id !== "string") return;
    if (!takeInteractSlot(player)) return;
    scheduleRemoteMenu(player);
  });
} catch (err) {
  console.warn(`[bgmjb] itemUse の購読に失敗しました: ${err}`);
}

// --- ブロック破壊 -----------------------------------------------------------

world.afterEvents.playerBreakBlock.subscribe((ev) => {
  const broken = ev.brokenBlockPermutation;
  if (!broken || broken.type.id !== BLOCK_ID) return;
  onJukeboxRemoved(ev.dimension, ev.block.location);
  cancelVote(ev.dimension.id, ev.block.location);
});

// 爆発で消えた場合もループを止める（7-3）。版によってイベント名が異なる可能性が
// あるので、購読自体が失敗しても他の機能を巻き込まないようにしておく。
try {
  world.afterEvents.blockExplode.subscribe((ev) => {
    const exploded = ev.explodedBlockPermutation;
    if (!exploded || exploded.type.id !== BLOCK_ID) return;
    onJukeboxRemoved(ev.dimension, ev.block.location);
    cancelVote(ev.dimension.id, ev.block.location);
  });
} catch (err) {
  console.warn(`[bgmjb] blockExplode の購読に失敗しました: ${err}`);
}

// --- プレイヤーの退出 ---------------------------------------------------------

// ループ再生中に抜けられると、その人あてのタイマーが回り続ける。
// 相手が居ないのでコマンドは毎周失敗し、警告を出しながら永久に残る。
try {
  world.afterEvents.playerLeave.subscribe((ev) => {
    const playerId = ev && (ev.playerId || (ev.player && ev.player.id));
    if (playerId) {
      onPlayerLeft(playerId);
      onVoterLeft(playerId);
    }
  });
} catch (err) {
  console.warn(`[bgmjb] playerLeave の購読に失敗しました: ${err}`);
}

// --- レッドストーン連動 --------------------------------------------------------

/** ブロックが受けているレッドストーン信号の強さ。 */
function redstonePowerAt(dimension, location) {
  const offsets = [
    { x: 0, y: 0, z: 0 },
    { x: 1, y: 0, z: 0 },
    { x: -1, y: 0, z: 0 },
    { x: 0, y: 1, z: 0 },
    { x: 0, y: -1, z: 0 },
    { x: 0, y: 0, z: 1 },
    { x: 0, y: 0, z: -1 },
  ];
  let best = 0;
  for (const offset of offsets) {
    let block;
    try {
      block = dimension.getBlock({
        x: location.x + offset.x,
        y: location.y + offset.y,
        z: location.z + offset.z,
      });
    } catch (err) {
      continue;
    }
    if (!block || typeof block.getRedstonePower !== "function") continue;
    let power;
    try {
      power = block.getRedstonePower();
    } catch (err) {
      continue;
    }
    // 自分のブロックは redstone_consumer を付けていないので undefined が返る。
    // レバーやダストなど「隣にある電源」を読むのが確実な経路
    // （[[bedrock-custom-components-schema]] 2k と同じ結論）。
    if (typeof power === "number" && power > best) best = power;
  }
  return best;
}

/** key -> 直前に信号が入っていたか。立ち上がり／立ち下がりだけで動かすため。 */
const redstoneState = new Map();

/**
 * 有効にしたジュークボックスの信号を一巡見る。
 *
 * ゲーム外テストから直接呼べるように export している
 * （ハーネスはテストごとにタイマーを畳むので、runInterval 越しには届かない）。
 */
export function pollRedstone() {
  for (const entry of listJukeboxMemory()) {
    const { dimensionId, location } = entry;
    const key = blockKey(dimensionId, location);

    if (!getRedstoneEnabled(dimensionId, location)) {
      redstoneState.delete(key);
      continue;
    }

    let dimension;
    try {
      dimension = world.getDimension(dimensionId);
    } catch (err) {
      continue;
    }
    if (!dimension) continue;

    let block;
    try {
      block = dimension.getBlock(location);
    } catch (err) {
      continue; // チャンク未読み込み。判定できないので状態も触らない
    }
    if (!block || block.typeId !== BLOCK_ID) continue;

    const powered = redstonePowerAt(dimension, location) > 0;
    const before = redstoneState.get(key);
    if (before === powered) continue;
    redstoneState.set(key, powered);
    if (before === undefined) continue; // 初回は現状の記録だけ。勝手に鳴らさない

    if (!powered) {
      if (getRedstoneFinishEnabled(dimensionId, location)) {
        // 即座には止めず、今の曲が終わるところ（playback.js の scheduleWatch）に任せる。
        markStopAtEnd(dimension, location);
      } else {
        stopJukebox(dimension, location);
      }
      continue;
    }

    // 曲が終わる前に信号が戻ってきた場合、印を取り消して鳴っている曲をそのまま続ける
    // （「最後まで鳴らす」の途中なので、まだ何か鳴っている）。
    cancelStopAtEnd(dimension, location);
    if (getActiveSongId(dimensionId, location) !== undefined) continue;

    // 信号が入ったら「前回の曲」を鳴らす。何も再生していないブロックは
    // 鳴らす曲が決まらないので何もしない。
    const songId = getJukeboxLastSong(dimensionId, location);
    const song = songId ? catalog.songsById.get(songId) : undefined;
    if (!song) continue;
    requestJukeboxPlay(block, song);
  }
}

system.runInterval(() => {
  try {
    pollRedstone();
  } catch (err) {
    console.warn(`[bgmjb] レッドストーンの確認でエラー: ${err}`);
  }
}, REDSTONE_POLL_TICKS);

// --- 孤立した記録の回収 ------------------------------------------------------

/**
 * その座標に今もジュークボックスがあるか。
 * チャンクが読み込まれていなくて判定できない場合は undefined を返す。
 * 「読み込まれていないだけの生きたブロック」の記録を消さないための区別。
 */
function isJukeboxAt(dimensionId, location) {
  let dimension;
  try {
    dimension = world.getDimension(dimensionId);
  } catch (err) {
    return undefined;
  }
  if (!dimension) return undefined;

  let block;
  try {
    block = dimension.getBlock(location);
  } catch (err) {
    return undefined;
  }
  if (block === undefined) return undefined;
  return block.typeId === BLOCK_ID;
}

// /setblock や /fill、ワールド編集で消された場合は破壊イベントが飛ばないので、
// 記録だけが残り続ける。定期的に読み込み済みのぶんを確認して回収する。
system.runInterval(() => {
  const result = sweepOrphanedJukeboxMemory(isJukeboxAt);
  if (result.removed > 0) {
    console.log(`[bgmjb] 無くなったジュークボックスの記録を ${result.removed} 件回収しました。`);
  }
}, SWEEP_INTERVAL_TICKS);

// --- 個人BGMの切り分け --------------------------------------------------------

/**
 * `/scriptevent bgmjb:diag`
 *
 * 個人BGM型が鳴らないとき、どこで失敗しているのかを本人に見せる。
 * コマンドが例外になっているのか（権限・引数の問題）、通っているのに
 * 音だけ出ないのか（サウンド定義やクライアント設定の問題）を切り分ける。
 */
function diagnoseSolo(entity) {
  const say = (text) => {
    if (entity) entity.sendMessage(text);
    else console.log(text);
  };

  const song = catalog.categories.length > 0 ? catalog.categories[0].songs[0] : undefined;
  if (!song) {
    say("§c曲が1つも読み込めていません。まず /scriptevent bgmjb:probe を確認してください。");
    return;
  }
  if (!entity) {
    console.log("[bgmjb] diag はプレイヤーから実行してください。");
    return;
  }

  say(`§e個人BGMの診断: ${song.displayName} (${song.soundEvent})`);

  const attempts = [
    ["/music play", buildMusicPlayCommand(song.soundEvent, 1, false)],
    ["/playsound (本人のみ)", buildSoloPlaySoundCommand(song.soundEvent, 1)],
  ];
  for (const [label, command] of attempts) {
    try {
      const result = entity.runCommand(command);
      const count = result && result.successCount !== undefined ? result.successCount : "?";
      say(`§a[成功] ${label} … successCount=${count}`);
      say(`§7  ${command}`);
    } catch (err) {
      say(`§c[失敗] ${label}`);
      say(`§7  ${command}`);
      say(`§7  ${err}`);
    }
  }
  say("§7どちらかで音が鳴ったか教えてください。");
  say("§7両方「成功」なのに無音なら、設定→音量→音楽 が 0 になっていないかも確認を。");
}

// --- 名前の変更（コマンド経路） ------------------------------------------------

/**
 * 名前を付ける対象のジュークボックス。
 *
 * 見ている先を優先する（その場で付けるのが自然）。ジュークボックスを見ていない場合は
 * 手に持っているリモコンの登録先に回す（離れた場所から付け直せる）。
 * `getBlockFromViewDirection` は版によって無い可能性があるので必ず try/catch で包む。
 */
function renameTarget(player) {
  try {
    const hit = player.getBlockFromViewDirection
      ? player.getBlockFromViewDirection({ maxDistance: 8 })
      : undefined;
    const block = hit && hit.block;
    if (block && block.typeId === BLOCK_ID) {
      return {
        dimensionId: block.dimension.id,
        location: { x: block.location.x, y: block.location.y, z: block.location.z },
        via: "見ているジュークボックス",
      };
    }
  } catch (err) {
    // 見ている先が取れないだけなのでリモコン側へ続ける。
  }

  const link = getRemoteLink(player);
  if (link) {
    return { dimensionId: link.dimensionId, location: link.location, via: "リモコンの登録先" };
  }
  return undefined;
}

function renameJukebox(player, message) {
  const target = renameTarget(player);
  if (!target) {
    player.sendMessage(
      "§c対象が分かりません。§7ジュークボックスを見ながら実行するか、" +
        "リモコンを登録してから実行してください。"
    );
    return;
  }

  const applied = setJukeboxName(target.dimensionId, target.location, message);
  player.sendMessage(
    applied
      ? `§a名前を「${applied}」にしました。§7(${target.via})`
      : `§7名前を消しました。§7(${target.via})`
  );
}

// --- 切り分け用プローブ ------------------------------------------------------

system.afterEvents.scriptEventReceive.subscribe((ev) => {
  if (ev.id === "bgmjb:cleanup") {
    // 読み込み済みチャンクぶんをその場でまとめて回収する。
    const result = sweepOrphanedJukeboxMemory(isJukeboxAt, Number.MAX_SAFE_INTEGER);
    const message =
      `§e記録の回収: ${result.checked} 件を確認し ${result.removed} 件を削除しました` +
      (result.skipped > 0 ? `§7（${result.skipped} 件はチャンク未読み込みのため保留）` : "");
    if (ev.sourceEntity) ev.sourceEntity.sendMessage(message);
    else console.log(message);
    return;
  }

  if (ev.id === "bgmjb:diag") {
    diagnoseSolo(ev.sourceEntity);
    return;
  }

  // リモコンを右クリックしても反応しない環境向けの逃げ道。
  // 手に持っているリモコンのリンク先をそのまま使う。
  if (ev.id === "bgmjb:remote") {
    if (!ev.sourceEntity) return;
    scheduleRemoteMenu(ev.sourceEntity);
    return;
  }

  // 例: /scriptevent bgmjb:name 酒場のBGM   （名前を消すなら引数なし）
  // 入力欄が開けない環境向けの逃げ道でもある。
  if (ev.id === "bgmjb:name") {
    if (!ev.sourceEntity) return;
    renameJukebox(ev.sourceEntity, String(ev.message || ""));
    return;
  }

  // 例: /scriptevent bgmjb:loop on        見ているジュークボックス / リモコンの登録先
  //     /scriptevent bgmjb:loop off
  //     /scriptevent bgmjb:loop default   曲データの設定に戻す
  if (ev.id === "bgmjb:loop" || ev.id === "bgmjb:sololoop") {
    if (!ev.sourceEntity) return;
    const wanted = String(ev.message || "").trim().toLowerCase();
    const mode =
      wanted === LOOP_ON ? LOOP_ON : wanted === LOOP_OFF ? LOOP_OFF : LOOP_DEFAULT;

    if (ev.id === "bgmjb:sololoop") {
      setSoloLoopMode(ev.sourceEntity, mode);
      ev.sourceEntity.sendMessage(`§a個人BGMのループを「${loopModeLabel(mode)}」にしました。`);
      return;
    }

    const target = renameTarget(ev.sourceEntity);
    if (!target) {
      ev.sourceEntity.sendMessage(
        "§c対象が分かりません。§7ジュークボックスを見ながら実行するか、" +
          "リモコンを登録してから実行してください。"
      );
      return;
    }
    setJukeboxLoopMode(target.dimensionId, target.location, mode);
    ev.sourceEntity.sendMessage(
      `§aループを「${loopModeLabel(mode)}」にしました。§7(${target.via})`
    );
    return;
  }

  // 画面が開けない状況でも設定を変えられるようにしておく。
  // 例: /scriptevent bgmjb:solomode playsound
  if (ev.id === "bgmjb:solomode") {
    if (!ev.sourceEntity) return;
    const wanted = String(ev.message || "").trim();
    const mode = wanted === SOLO_MODE_PLAYSOUND ? SOLO_MODE_PLAYSOUND : SOLO_MODE_MUSIC;
    setSoloMode(ev.sourceEntity, mode);
    ev.sourceEntity.sendMessage(`§a個人BGMの鳴らし方を ${mode} にしました。`);
    return;
  }

  // 音量。名前・ループと同じ規則で、接頭辞なしがジュークボックス、
  // solo 付きが個人BGM。
  //   /scriptevent bgmjb:volume 50        見ているジュークボックス / リモコンの登録先
  //   /scriptevent bgmjb:solovolume 50    自分の個人BGM
  if (ev.id === "bgmjb:volume" || ev.id === "bgmjb:solovolume") {
    if (!ev.sourceEntity) return;
    const percent = Number(String(ev.message || "").trim());
    if (!Number.isFinite(percent) || percent < 0 || percent > 100) {
      ev.sourceEntity.sendMessage(`§c使い方: /scriptevent ${ev.id} <0〜100>`);
      return;
    }

    if (ev.id === "bgmjb:solovolume") {
      setSoloVolume(ev.sourceEntity, percent / 100);
      ev.sourceEntity.sendMessage(`§a個人BGMの音量を ${percent}% にしました。`);
      return;
    }

    const target = renameTarget(ev.sourceEntity);
    if (!target) {
      ev.sourceEntity.sendMessage(
        "§c対象が分かりません。§7ジュークボックスを見ながら実行するか、" +
          "リモコンを登録してから実行してください。"
      );
      return;
    }
    setJukeboxVolume(target.dimensionId, target.location, percent / 100);
    ev.sourceEntity.sendMessage(
      `§aジュークボックスの音量を ${percent}% にしました。§7(${target.via})`
    );
    return;
  }

  // 例: /scriptevent bgmjb:radius 32
  if (ev.id === "bgmjb:radius") {
    if (!ev.sourceEntity) return;
    const wanted = Number(String(ev.message || "").trim());
    if (!Number.isFinite(wanted) || wanted < MIN_RADIUS || wanted > MAX_RADIUS) {
      ev.sourceEntity.sendMessage(
        `§c使い方: /scriptevent bgmjb:radius <${MIN_RADIUS}〜${MAX_RADIUS}>` +
          `§7（${RADIUS_STEP} 刻みに丸められます）`
      );
      return;
    }
    const target = renameTarget(ev.sourceEntity);
    if (!target) {
      ev.sourceEntity.sendMessage(
        "§c対象が分かりません。§7ジュークボックスを見ながら実行するか、" +
          "リモコンを登録してから実行してください。"
      );
      return;
    }
    setJukeboxRadius(target.dimensionId, target.location, wanted);
    ev.sourceEntity.sendMessage(
      `§a聞こえる範囲を ${wanted} ブロックにしました。§7(${target.via})`
    );
    return;
  }

  if (ev.id !== "bgmjb:probe") return;
  const songCount = catalog.categories.reduce((n, c) => n + c.songs.length, 0);
  const lines = [
    `§eBGMジュークボックス: ${catalog.categories.length} カテゴリ / ${songCount} 曲`,
    ...catalog.categories.map((c) => `§7  ${c.displayName} (${c.id}): ${c.songs.length} 曲`),
  ];
  if (catalog.warnings.length > 0) {
    lines.push(`§c警告 ${catalog.warnings.length} 件（内容はコンテンツログを参照）`);
  }
  const message = lines.join("\n");
  if (ev.sourceEntity) {
    ev.sourceEntity.sendMessage(message);
  } else {
    console.log(message);
  }
});
