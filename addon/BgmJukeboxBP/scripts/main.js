// エントリポイント。カタログの検証とイベント購読だけを担当する。
//
// UI を開くきっかけはブロックの右クリックだけに限定している（禁止事項 7-1）。
// カスタムコンポーネントは使わず world イベントで拾う方式にしてあるので、
// スクリプトが落ちてもブロック定義そのものは読み込まれる。

import { world, system } from "@minecraft/server";
import {
  BLOCK_ID,
  BLOCK_SPEAKER_ID,
  BLOCK_AREA_ID,
  BLOCK_BROADCAST_ID,
  BLOCK_JINGLE_ID,
  BLOCK_SELECTOR_ID,
  BLOCK_MUTE_ID,
  ITEM_REMOTE_ID,
  ITEM_DISC_ID,
  INTERACT_COOLDOWN_TICKS,
  SWEEP_INTERVAL_TICKS,
  SOLO_MODE_MUSIC,
  SOLO_MODE_PLAYSOUND,
  LOOP_DEFAULT,
  LOOP_ON,
  LOOP_OFF,
  SENSOR_OFF,
  SENSOR_NEAR,
  SENSOR_AREA,
  REDSTONE_POLL_TICKS,
  MIN_RADIUS,
  MAX_RADIUS,
  RADIUS_STEP,
  MAX_SONG_GAP_SECONDS,
  DP_SPEAKER_LINK_PREFIX,
  SPEAKER_BLOCK_KEY_PREFIXES,
  DP_AREA_LINK_PREFIX,
  AREA_BLOCK_KEY_PREFIXES,
  DP_BROADCAST_LINK_PREFIX,
  BROADCAST_BLOCK_KEY_PREFIXES,
  JINGLE_TRIGGER_OFF,
  JINGLE_TRIGGER_NEAR,
  JINGLE_TRIGGER_REDSTONE,
  JINGLE_TRIGGER_BOTH,
  DP_SELECTOR_LINK_PREFIX,
  SELECTOR_BLOCK_KEY_PREFIXES,
  DP_MUTE_LINK_PREFIX,
  MUTE_BLOCK_KEY_PREFIXES,
  SELECTOR_STOP,
  SELECTOR_NEXT,
  SELECTOR_TRIGGER_OFF,
  SELECTOR_TRIGGER_NEAR,
  SELECTOR_TRIGGER_REDSTONE,
  SELECTOR_TRIGGER_BOTH,
  blockKey,
  parseBlockKey,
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
  getSensorMode,
  setSensorMode,
  sensorModeLabel,
  setParticleEnabled,
  setPlayerJukeboxVolume,
  loopModeLabel,
  canOperateJukebox,
  getJukeboxOwner,
  setJukeboxOwner,
  setSongGapSeconds,
  setLabelEnabled,
  setProgressEnabled,
  getVotingEnabled,
  getJingleSongId,
  getJingleRadius,
  getJingleTrigger,
  clearJingleSettings,
  getSelectorSongId,
  getSelectorAction,
  getSelectorTrigger,
  getSelectorRadius,
} from "./settings.js";
import { CATALOG, SOUND_EVENTS } from "./data/catalog_data.js";
import { buildCatalog } from "./catalog.js";
import {
  findSongs,
  openMainMenu,
  openRemoteMenu,
  openSpeakerMenu,
  openAreaMenu,
  openBroadcastMenu,
  openJingleMenu,
  openSelectorMenu,
  openMuteMenu,
  jukeboxLabel,
} from "./ui.js";
import { setRemoteLink, getRemoteLink } from "./remote.js";
import { getHeldDiscSongId, writeHeldDisc, clearHeldDisc } from "./disc.js";
import {
  onJukeboxRemoved,
  onPlayerLeft,
  requestJukeboxPlay,
  stopJukebox,
  markStopAtEnd,
  cancelStopAtEnd,
  getActiveSongId,
  playSolo,
  buildMusicPlayCommand,
  buildSoloPlaySoundCommand,
  setCatalog as setPlaybackCatalog,
  resolveRange,
  isInsideBox,
  skipJukebox,
  listenerCountOf,
  playJingle,
  sweepLabels,
} from "./playback.js";
import {
  sweepOrphanedJukeboxMemory,
  sweepOrphanedLinkMemory,
  sweepOrphanedJingleMemory,
  listJukeboxMemory,
  listJingleMemory,
  listBlockMemory,
  getJukeboxLastSong,
  getBlockLink,
  setBlockLink,
  clearBlockMemory,
  clearJingleMemory,
} from "./memory.js";
import {
  setVoteWinnerHandler,
  cancelVote,
  onVoterLeft,
  castSkipVote,
  clearSkipVotes,
} from "./voting.js";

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

// --- 台に繋ぐブロック ---------------------------------------------------------
//
// スピーカー・エリア標・拡声器は、繋ぎ方（リモコンで右クリック）・素手での確認・
// 壊したときの後始末・孤立した記録の掃除がまったく同じ形をしている。
// 3 つぶん書き写すと、直すときに 1 つだけ直し忘れるので 1 つの表にまとめる。
//
// **接頭辞の一覧だけは種類ごとに別のまま扱う。** 混ぜると、ある種類の掃除が
// 「そこにそのブロックは無い」と判断して別の種類の記録まで消してしまう。
const LINKED_BLOCKS = [
  {
    typeId: BLOCK_SPEAKER_ID,
    name: "スピーカー",
    prefix: DP_SPEAKER_LINK_PREFIX,
    prefixes: SPEAKER_BLOCK_KEY_PREFIXES,
    openMenu: openSpeakerMenu,
  },
  {
    typeId: BLOCK_AREA_ID,
    name: "エリア標",
    prefix: DP_AREA_LINK_PREFIX,
    prefixes: AREA_BLOCK_KEY_PREFIXES,
    openMenu: openAreaMenu,
  },
  {
    typeId: BLOCK_BROADCAST_ID,
    name: "拡声器",
    prefix: DP_BROADCAST_LINK_PREFIX,
    prefixes: BROADCAST_BLOCK_KEY_PREFIXES,
    openMenu: openBroadcastMenu,
  },
  {
    typeId: BLOCK_MUTE_ID,
    name: "消音標",
    prefix: DP_MUTE_LINK_PREFIX,
    prefixes: MUTE_BLOCK_KEY_PREFIXES,
    openMenu: openMuteMenu,
  },
  {
    // 選曲装置は繋ぎ先のほかに設定（曲・動作・発火・範囲）も持つが、
    // **繋ぎ方・壊したときの後始末・掃除はこの 4 つとまったく同じ**なので
    // 同じ表に載せる。設定のぶんは `SELECTOR_BLOCK_KEY_PREFIXES` に入っていて、
    // 壊したときも掃除のときもそちらごと消える。
    typeId: BLOCK_SELECTOR_ID,
    name: "選曲装置",
    prefix: DP_SELECTOR_LINK_PREFIX,
    prefixes: SELECTOR_BLOCK_KEY_PREFIXES,
    openMenu: openSelectorMenu,
  },
];

function linkedBlockOf(typeId) {
  return LINKED_BLOCKS.find((kind) => kind.typeId === typeId);
}

// --- 台のロック ---------------------------------------------------------------

/**
 * ロックが掛かっていて触れないなら、理由を伝えて true を返す。
 *
 * **黙って無反応にしない。** 反応が無いだけだと、ロックされているのか
 * アドオンが壊れているのかを操作した人が区別できない。
 */
function refusedByLock(player, dimensionId, location) {
  if (canOperateJukebox(dimensionId, location, player)) return false;
  const owner = getJukeboxOwner(dimensionId, location);
  try {
    player.sendMessage(
      `§cこの台は §f${owner ? owner.name : "他の人"}§c がロックしています。` +
        "§7持ち主だけが操作できます。"
    );
  } catch (err) {
    // 伝えられないだけ。断る判断は変えない。
  }
  return true;
}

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
  const holdingDisc = Boolean(ev.itemStack) && ev.itemStack.typeId === ITEM_DISC_ID;
  const isJukebox = block.typeId === BLOCK_ID;
  // スピーカー・エリア標・拡声器。繋ぎ方も解除も同じなので同じ経路で扱う。
  const linkable = linkedBlockOf(block.typeId);
  const isJingle = block.typeId === BLOCK_JINGLE_ID;

  if (holdingRemote) {
    const dimensionId = block.dimension.id;
    const location = { x: block.location.x, y: block.location.y, z: block.location.z };

    if (isJukebox) {
      // リモコンをジュークボックスに向けて右クリック = 登録。
      ev.cancel = true;
      if (!takeInteractSlot(player)) return;
      system.run(() => {
        // ロックされた台はリモコンにも登録させない（登録できてしまうと、
        // そこから先の操作を全部断ることになり「壊れている」ように見える）。
        if (refusedByLock(player, dimensionId, location)) return;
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

    if (linkable) {
      // リモコンを繋ぐ側のブロックに向けて右クリック = そのリモコンが今操作している台へ繋ぐ。
      // 「どの台に繋ぐか」を別のメニューで選ばせると、離れた台を座標で指すことになる。
      // リモコンは既に 1 台を指しているので、それをそのまま持ってくるのが一番短い。
      ev.cancel = true;
      if (!takeInteractSlot(player)) return;
      system.run(() => {
        const link = getRemoteLink(player);
        if (!link) {
          player.sendMessage(
            "§c先にジュークボックスにリモコンを登録してください。" +
              "§7ジュークボックスにリモコンを向けて右クリックすると登録できます。"
          );
          return;
        }
        // 別ディメンションの台には繋がない。/playsound は同じディメンションにしか
        // 届かないので、繋げても無音のスピーカーが出来上がるだけになる。
        //
        // **拡声器も同じ扱いにする。** 拡声器は「全員に鳴らす」ブロックだが、
        // 鳴らす経路は台と同じディメンションのコマンドなので、別ディメンションの台に
        // 繋いでも音は届かない（繋いだつもりで無音になるのが一番たちが悪い）。
        if (link.dimensionId !== dimensionId) {
          player.sendMessage(
            "§cリモコンの登録先が別のディメンションにあります。" +
              "§7同じディメンションの台に登録し直してから繋いでください。"
          );
          return;
        }
        if (refusedByLock(player, link.dimensionId, link.location)) return;
        setBlockLink(
          linkable.prefix,
          dimensionId,
          location,
          blockKey(link.dimensionId, link.location)
        );
        player.sendMessage(
          `§a${linkable.name}を繋ぎました: §f${jukeboxLabel(link.dimensionId, link.location)}`
        );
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

  if (holdingDisc && isJukebox) {
    // ディスクでジュークボックスを右クリック。メニューを開かずに曲を出し入れする経路。
    ev.cancel = true;
    if (!takeInteractSlot(player)) return;
    const dimensionId = block.dimension.id;
    const location = { x: block.location.x, y: block.location.y, z: block.location.z };
    system.run(() => {
      useDiscOnJukebox(player, dimensionId, location);
    });
    return;
  }

  if (linkable && !ev.itemStack) {
    // 素手で右クリック = 繋ぎ先の確認と解除。手に何か持っているときに割り込むと
    // スピーカーの上にブロックを置けなくなるので、素手のときだけ拾う。
    ev.cancel = true;
    if (!takeInteractSlot(player)) return;
    const dimension = block.dimension;
    const location = { x: block.location.x, y: block.location.y, z: block.location.z };
    system.run(() => {
      const linked = parseBlockKey(getBlockLink(linkable.prefix, dimension.id, location));
      player.sendMessage(
        linked
          ? `§7この${linkable.name}の接続先: §f${jukeboxLabel(linked.dimensionId, linked.location)}`
          : `§7この${linkable.name}はまだどの台にも繋がっていません。` +
              "§7リモコンを持って右クリックすると繋がります。"
      );
      linkable.openMenu(player, dimension, location, catalog).catch((err) => {
        console.warn(`[bgmjb] ${linkable.name}のメニュー処理でエラー: ${err}`);
      });
    });
    return;
  }

  if (isJingle && !ev.itemStack) {
    // ジングル装置は台に繋がらないので、素手の右クリックで自分の設定だけを開く。
    ev.cancel = true;
    if (!takeInteractSlot(player)) return;
    const dimension = block.dimension;
    const location = { x: block.location.x, y: block.location.y, z: block.location.z };
    system.run(() => {
      openJingleMenu(player, dimension, location, catalog).catch((err) => {
        console.warn(`[bgmjb] ジングル装置のメニュー処理でエラー: ${err}`);
      });
    });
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
    // ロックされた台は画面ごと開かせない（開いてから全部の操作を断るより、
    // 誰がロックしているかを先に伝えたほうが短い）。
    if (refusedByLock(player, dimension.id, location)) return;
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
    if (!item) return;
    const player = ev.source;
    if (!player || typeof player.id !== "string") return;

    // ディスクも同じ枠で数える。ジュークボックスへ向けた右クリックでは
    // playerInteractWithBlock が先に枠を取るので、ここは空中の操作だけが残る。
    if (item.typeId === ITEM_DISC_ID) {
      if (!takeInteractSlot(player)) return;
      useDiscInAir(player);
      return;
    }

    if (item.typeId !== ITEM_REMOTE_ID) return;
    if (!takeInteractSlot(player)) return;
    scheduleRemoteMenu(player);
  });
} catch (err) {
  console.warn(`[bgmjb] itemUse の購読に失敗しました: ${err}`);
}

// --- BGMディスク --------------------------------------------------------------
//
// 曲はディスク 1 枚ごとにロアで持つ（disc.js）。ここはその読み書きを
// 右クリックの操作に割り当てるだけ。書き込みに失敗しうる環境があるので、
// 「焼けたつもりで空のまま」にならないよう結果を必ず本人へ返す。

/** 焼かれている曲 id をカタログの曲に直す。曲が消えていれば案内して undefined。 */
function discSong(player, songId) {
  const song = catalog.songsById.get(songId);
  if (!song) {
    // パックを作り直して曲が消えた場合。黙って「空のディスク」として扱うと、
    // 焼いたはずの曲が理由もなく消えたように見える。
    player.sendMessage(`§cこのディスクの曲は今のパックにありません: §7${songId}`);
  }
  return song;
}

/** 書き込みに失敗した理由を本人に伝える。 */
function reportDiscFailure(player, reason) {
  player.sendMessage(
    reason === "no_disc"
      ? "§cディスクを手に持った状態で操作してください。"
      : "§cディスクに書き込めませんでした。§7持ち物を整理してからもう一度試してください。"
  );
}

/** ディスクでジュークボックスを右クリック。曲入りなら鳴らし、空なら焼く。 */
function useDiscOnJukebox(player, dimensionId, location) {
  const dimension = world.getDimension(dimensionId);
  let block;
  try {
    block = dimension.getBlock(location);
  } catch (err) {
    return; // チャンク未読み込み。鳴らしようがない
  }
  if (!block || block.typeId !== BLOCK_ID) return; // 次ティックまでに壊された
  // ディスクは画面を通らない経路なので、ここでもロックを見る
  // （メニューだけ塞いでも、ディスクで鳴らせては意味がない）。
  if (refusedByLock(player, dimensionId, location)) return;

  const songId = getHeldDiscSongId(player);
  if (songId) {
    const song = discSong(player, songId);
    if (!song) return;
    const result = requestJukeboxPlay(block, song, player);
    if (result.played) player.sendMessage(`§a再生: ${song.displayName}`);
    else if (result.reason === "muted") {
      // 黙って無音だと壊れて見える（ui.js の warnMuted と同じ判断）。
      player.sendMessage("§eこのジュークボックスの音量が 0% なので鳴らしません。§7設定から音量を上げてください。");
    }
    return;
  }

  // 空のディスク = 焼く側。今鳴っている曲を優先し、止まっていれば前回の曲を焼く
  // （「さっきの曲が欲しい」で近づいてきた人が、止まった台の前で詰まらないように）。
  const sourceId =
    getActiveSongId(dimensionId, location) || getJukeboxLastSong(dimensionId, location);
  if (!sourceId) {
    player.sendMessage("§eこのジュークボックスはまだ一度も鳴っていないので、焼く曲がありません。");
    return;
  }
  const song = catalog.songsById.get(sourceId);
  const result = writeHeldDisc(player, sourceId, song ? song.displayName : sourceId);
  if (!result.ok) {
    reportDiscFailure(player, result.reason);
    return;
  }
  player.sendMessage(`§aディスクに「${song ? song.displayName : sourceId}」を焼きました。`);
}

/** ディスクを空中で右クリック。しゃがんでいれば消去、そうでなければ個人BGMとして再生。 */
function useDiscInAir(player) {
  if (player.isSneaking) {
    const result = clearHeldDisc(player);
    if (!result.ok) {
      reportDiscFailure(player, result.reason);
      return;
    }
    player.sendMessage("§7ディスクの曲を消しました。");
    return;
  }

  const songId = getHeldDiscSongId(player);
  if (!songId) {
    player.sendMessage(
      "§eまだ曲が入っていません。§7鳴っているジュークボックスを右クリックすると焼けます。"
    );
    return;
  }
  const song = discSong(player, songId);
  if (!song) return;

  // 本人にだけ鳴らす。ジュークボックスを持ち歩けない場所（移動中・他人の建物）でも
  // 焼いた曲を聞けるのがディスクの使いどころなので、個人BGM扱いにする。
  const result = playSolo(player, song);
  if (result.played) player.sendMessage(`§a再生: ${song.displayName}`);
  else if (result.reason === "muted") {
    player.sendMessage("§e個人BGMの音量が 0% なので鳴らしません。§7設定から音量を上げてください。");
  }
}

// --- ブロック破壊 -----------------------------------------------------------

/**
 * 台以外の 4 種類（スピーカー・エリア標・拡声器・ジングル装置）の後始末。
 * 記録は繋いだ側のブロックに持たせてあるので、壊れた時点でここを消せば残らない。
 *
 * @returns {boolean} この種類として処理したか
 */
function clearAuxiliaryBlock(typeId, dimensionId, location) {
  const linkable = linkedBlockOf(typeId);
  if (linkable) {
    clearBlockMemory(linkable.prefixes, dimensionId, location);
    return true;
  }
  if (typeId === BLOCK_JINGLE_ID) {
    // ジングル装置は繋ぎ先を持たない代わりに設定（曲・範囲・発火）を持つ。
    // 記録と設定が別のファイルにあるので、消すのも 2 か所ぶん要る。
    clearJingleMemory(dimensionId, location);
    clearJingleSettings(dimensionId, location);
    return true;
  }
  return false;
}

world.afterEvents.playerBreakBlock.subscribe((ev) => {
  const broken = ev.brokenBlockPermutation;
  if (!broken) return;
  if (clearAuxiliaryBlock(broken.type.id, ev.dimension.id, ev.block.location)) return;
  if (broken.type.id !== BLOCK_ID) return;
  onJukeboxRemoved(ev.dimension, ev.block.location);
  cancelVote(ev.dimension.id, ev.block.location);
});

// 置いた瞬間の後始末。/setblock やワールド編集で消されたブロックの記録は
// 破壊イベントが飛ばないぶん残り続ける（掃除が回るまでの猶予がある）。
// その座標に新しく置き直すと、掃除は「ブロックがある」と見て記録を残すので、
// 置いたばかりの標が古い台に繋がったままになる。置いた時点で消しておけば起きない。
try {
  world.afterEvents.playerPlaceBlock.subscribe((ev) => {
    const placed = ev.block;
    if (!placed) return;
    clearAuxiliaryBlock(placed.typeId, ev.dimension.id, placed.location);
  });
} catch (err) {
  console.warn(`[bgmjb] playerPlaceBlock の購読に失敗しました: ${err}`);
}

// 爆発で消えた場合もループを止める（7-3）。版によってイベント名が異なる可能性が
// あるので、購読自体が失敗しても他の機能を巻き込まないようにしておく。
try {
  world.afterEvents.blockExplode.subscribe((ev) => {
    const exploded = ev.explodedBlockPermutation;
    if (!exploded) return;
    if (clearAuxiliaryBlock(exploded.type.id, ev.dimension.id, ev.block.location)) return;
    if (exploded.type.id !== BLOCK_ID) return;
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

// --- 人が近づいたら鳴らす（感知） -------------------------------------------------
//
// レッドストーン連動の兄弟。違うのはトリガーだけなので、鳴らす曲（前回の曲）も、
// 切れたときに畳むかどうか（DP_JUKEBOX_REDSTONE_FINISH_PREFIX）もあちらと共用する。

/** ブロック中心。人との距離はブロックの角ではなく中心から測る。 */
function blockCenter(location) {
  return {
    x: Math.floor(location.x) + 0.5,
    y: Math.floor(location.y) + 0.5,
    z: Math.floor(location.z) + 0.5,
  };
}

/** key -> 直前に人が居たか。レッドストーンと同じく、変化したときだけ動かすため。 */
const sensorState = new Map();

/** key -> 直前のジングル装置の状態 `{powered, occupied}`。同じ理由で変化だけを見る。 */
const jingleState = new Map();

/** key -> 直前の選曲装置の状態 `{powered, occupied}`。ジングル装置と同じ持ち方。 */
const selectorState = new Map();

/**
 * テスト用。巡回が覚えている「直前の状態」を捨てる。
 *
 * この 3 つはワールド動的プロパティではなくモジュール内の Map なので、
 * ハーネスの `resetStub()` では消えない。消さずに繋げると、前のテストが残した
 * 状態が「初回観測」を初回でなくしてしまい、**初回はいきなり鳴らさない**という
 * 一番効かせたい判定をテストから触れなくなる（`resetPlaybackState` と同じ役目）。
 * **巡回を足したらここにも足すこと。**
 */
export function resetPollStateForTesting() {
  redstoneState.clear();
  sensorState.clear();
  jingleState.clear();
  selectorState.clear();
}

/**
 * その範囲に人が居るか。**取れなかったときは undefined を返す**
 * （「取得に失敗した」を「誰も居ない」に丸めると、チャンクや版差の都合で
 *  音が勝手に止まる）。範囲の見方は playback.js の `collectTargets` に合わせる。
 */
function occupiedInRange(dimension, location, range) {
  try {
    if (range.kind === "world") {
      // 拡声器を繋いだ台。ディメンションを問わず全員が対象。
      if (typeof world.getAllPlayers !== "function") return undefined;
      return world.getAllPlayers().length > 0;
    }
    if (typeof dimension.getPlayers !== "function") return undefined;
    if (range.kind === "box") {
      // エリア標の箱。まず中心から半径で引いてから、箱の中だけに絞る。
      return dimension
        .getPlayers({ location: range.center, maxDistance: range.radius })
        .some((player) => isInsideBox(player.location, range));
    }
    return (
      dimension.getPlayers({ location: blockCenter(location), maxDistance: range.radius }).length > 0
    );
  } catch (err) {
    return undefined; // 取れなかっただけ。居ない事にはしない
  }
}

/**
 * 感知を有効にしたジュークボックスの周りを一巡見る。
 *
 * `pollRedstone` と同じ理由で export している（ハーネスはテストごとにタイマーを
 * 畳むので、runInterval 越しには届かない）。
 */
export function pollSensors() {
  for (const entry of listJukeboxMemory()) {
    const { dimensionId, location } = entry;
    const key = blockKey(dimensionId, location);

    if (getSensorMode(dimensionId, location) === SENSOR_OFF) {
      sensorState.delete(key);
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

    // 感知する範囲は「鳴る範囲」そのもの。2 つ持つと「反応するのに聞こえない」
    // 状態を人が作れてしまう（constants.js の SENSOR_* の説明を参照）。
    // **エリア標・拡声器を繋いだ台では感知もその範囲になる。** 鳴る場所と反応する
    // 場所が食い違うと、部屋の外の人影で部屋の中の曲が始まることになる。
    const occupied = occupiedInRange(dimension, location, resolveRange(dimension, location));
    if (occupied === undefined) continue; // 取れなかっただけ。居ない事にはしない

    const before = sensorState.get(key);
    if (before === occupied) {
      // 人が居るあいだは「曲の終わりで畳む」印を取り消し続ける。まだ聞いている人が
      // 居るのに切れ目で止まると、その場の全員には理由の分からない停止になる。
      if (occupied) cancelStopAtEnd(dimension, location);
      continue;
    }
    sensorState.set(key, occupied);
    if (before === undefined) continue; // 初回は現状の記録だけ。勝手に鳴らさない

    if (!occupied) {
      if (getRedstoneFinishEnabled(dimensionId, location)) {
        // 「信号が切れても最後まで」の設定を人の出入りにも使い回す。
        markStopAtEnd(dimension, location);
      } else {
        stopJukebox(dimension, location);
      }
      continue;
    }

    cancelStopAtEnd(dimension, location);
    if (getActiveSongId(dimensionId, location) !== undefined) continue;

    // 鳴らすのは「前回の曲」。一度も鳴らしていない台は曲が決まらないので何もしない
    // （レッドストーン連動と同じ）。
    const songId = getJukeboxLastSong(dimensionId, location);
    const song = songId ? catalog.songsById.get(songId) : undefined;
    if (!song) continue;
    requestJukeboxPlay(block, song);
  }
}

// --- ジングル装置の巡回 ---------------------------------------------------------
//
// 台の巡回と同じ形だが、鳴らすのは `playJingle`（BGM を止めずに上へ重ねる）で、
// 再生状態には一切触らない。止める対象にもならないので「切れたら止める」も無い。

/**
 * 発火条件を満たしたジングル装置を一巡見る。
 *
 * **初回の観測は「覚えるだけ」。** ここを消すと、ワールドを読み込み直した瞬間に
 * 既に人が立っている装置・既に信号の入っている装置が一斉に鳴る
 * （`pollRedstone` / `pollSensors` とまったく同じ罠）。
 *
 * 巡回を回す条件は「立ち上がり」だけで、押しっぱなし・立ちっぱなしでは鳴らない。
 * ドアチャイムのように出入りのたびに 1 回だけ鳴らすのが用途なので。
 */
export function pollJingles() {
  for (const entry of listJingleMemory()) {
    const { dimensionId, location } = entry;
    const key = blockKey(dimensionId, location);

    const trigger = getJingleTrigger(dimensionId, location);
    if (trigger === JINGLE_TRIGGER_OFF) {
      jingleState.delete(key);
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
    if (!block || block.typeId !== BLOCK_JINGLE_ID) continue;

    const before = jingleState.get(key) || {};
    const state = {};
    let fire = false;

    if (trigger === JINGLE_TRIGGER_REDSTONE || trigger === JINGLE_TRIGGER_BOTH) {
      // ジングル装置には redstone_consumer を付けていないので、
      // 台と同じく隣接する 6 面から信号を読む（redstonePowerAt の説明を参照）。
      const powered = redstonePowerAt(dimension, location) > 0;
      state.powered = powered;
      if (before.powered === false && powered) fire = true;
    }

    if (trigger === JINGLE_TRIGGER_NEAR || trigger === JINGLE_TRIGGER_BOTH) {
      const occupied = occupiedInRange(dimension, location, {
        kind: "sphere",
        radius: getJingleRadius(dimensionId, location),
      });
      if (occupied === undefined) {
        // 取れなかっただけ。前回の記録をそのまま持ち越す（「誰も居ない」にすると、
        // 次に取れたときに「入ってきた」と読んで勝手に鳴る）。
        state.occupied = before.occupied;
      } else {
        state.occupied = occupied;
        if (before.occupied === false && occupied) fire = true;
      }
    }

    jingleState.set(key, state);
    if (!fire) continue; // 初回の観測（before が undefined）もここで止まる

    const songId = getJingleSongId(dimensionId, location);
    const song = songId ? catalog.songsById.get(songId) : undefined;
    if (!song) continue; // 曲が選ばれていない・パックから消えた
    playJingle(dimension, location, song);
  }
}

// --- 選曲装置の巡回 -------------------------------------------------------------
//
// 見張り方はジングル装置とまったく同じ（立ち上がりだけ・初回は覚えるだけ）。
// 違うのは鳴らす先で、こちらは**繋ぎ先の台に指示を出す**。

/**
 * 選曲装置が発火したときに出す指示。
 *
 * **動作は既存の関数をそのまま呼ぶ**（`requestJukeboxPlay` / `stopJukebox` /
 * `skipJukebox`）。ここに書き分けると、連打よけ・後着優先・ロックの扱いが
 * メニューやリモコンと食い違い、「レバーで鳴らしたときだけ挙動が違う」になる。
 *
 * 繋ぎ先が無い・壊れている・曲が今のパックに無いときは**何もしない**。
 * ただし黙って落とさずコンテンツログへ出す（禁止事項 7-2）。置いた本人には
 * 見えない場所で止まるので、ログが唯一の手掛かりになる。
 */
function runSelector(dimensionId, location) {
  const where = `選曲装置 (${formatLocation(location)})`;

  const link = parseBlockKey(getBlockLink(DP_SELECTOR_LINK_PREFIX, dimensionId, location));
  if (!link) {
    console.warn(`[bgmjb] ${where} はまだ台に繋がっていません。`);
    return;
  }

  let targetDimension;
  try {
    targetDimension = world.getDimension(link.dimensionId);
  } catch (err) {
    console.warn(`[bgmjb] ${where} の繋ぎ先のディメンションが引けません: ${err}`);
    return;
  }
  if (!targetDimension) return;

  let target;
  try {
    target = targetDimension.getBlock(link.location);
  } catch (err) {
    // チャンクが読み込まれていないだけ。壊れたとは限らないので記録は触らない。
    console.warn(`[bgmjb] ${where} の繋ぎ先がまだ読み込まれていません。`);
    return;
  }
  if (!target || target.typeId !== BLOCK_ID) {
    console.warn(`[bgmjb] ${where} の繋ぎ先に台がありません。繋ぎ直してください。`);
    return;
  }

  // ロックされた台には指示しない。メニューもディスクもコマンドも断っている以上、
  // ここだけ通すと「レバー越しなら他人の台を動かせる」抜け道になる。
  const owner = getJukeboxOwner(link.dimensionId, link.location);
  if (owner) {
    console.warn(`[bgmjb] ${where} の繋ぎ先は ${owner.name} がロックしています。`);
    return;
  }

  const action = getSelectorAction(dimensionId, location);
  if (action === SELECTOR_STOP) {
    stopJukebox(targetDimension, link.location);
    return;
  }
  if (action === SELECTOR_NEXT) {
    skipJukebox(targetDimension, link.location);
    return;
  }

  const songId = getSelectorSongId(dimensionId, location);
  if (!songId) {
    console.warn(`[bgmjb] ${where} に曲が選ばれていません。`);
    return;
  }
  const song = catalog.songsById.get(songId);
  if (!song) {
    console.warn(`[bgmjb] ${where} の曲は今のパックにありません: ${songId}`);
    return;
  }
  requestJukeboxPlay(target, song);
}

/**
 * 発火条件を満たした選曲装置を一巡見る。
 *
 * **初回の観測は「覚えるだけ」。** ここを消すと、ワールドを読み込み直した瞬間に
 * 既にレバーが入っている装置・既に人が立っている装置が一斉に指示を出し、
 * 誰も触っていないのに部屋中の台が鳴り出す（`pollJingles` とまったく同じ罠）。
 *
 * 「人が入ったら」は**入った瞬間だけ**。立ち続けても繰り返さない。
 */
export function pollSelectors() {
  for (const entry of listBlockMemory(SELECTOR_BLOCK_KEY_PREFIXES)) {
    const { dimensionId, location } = entry;
    const key = blockKey(dimensionId, location);

    const trigger = getSelectorTrigger(dimensionId, location);
    if (trigger === SELECTOR_TRIGGER_OFF) {
      selectorState.delete(key);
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
    if (!block || block.typeId !== BLOCK_SELECTOR_ID) continue;

    const before = selectorState.get(key) || {};
    const state = {};
    let fire = false;

    if (trigger === SELECTOR_TRIGGER_REDSTONE || trigger === SELECTOR_TRIGGER_BOTH) {
      // 選曲装置にも redstone_consumer は付けていないので、隣接する 6 面から読む
      // （`redstonePowerAt` の説明を参照）。
      const powered = redstonePowerAt(dimension, location) > 0;
      state.powered = powered;
      if (before.powered === false && powered) fire = true;
    }

    if (trigger === SELECTOR_TRIGGER_NEAR || trigger === SELECTOR_TRIGGER_BOTH) {
      const occupied = occupiedInRange(dimension, location, {
        kind: "sphere",
        radius: getSelectorRadius(dimensionId, location),
      });
      if (occupied === undefined) {
        // 取れなかっただけ。前回の記録をそのまま持ち越す（「誰も居ない」にすると、
        // 次に取れたときに「入ってきた」と読んで勝手に指示が飛ぶ）。
        state.occupied = before.occupied;
      } else {
        state.occupied = occupied;
        if (before.occupied === false && occupied) fire = true;
      }
    }

    selectorState.set(key, state);
    if (!fire) continue; // 初回の観測（before が空）もここで止まる

    runSelector(dimensionId, location);
  }
}

system.runInterval(() => {
  // どれかが落ちても、残りは見に行けるように別々に握る。
  try {
    pollRedstone();
  } catch (err) {
    console.warn(`[bgmjb] レッドストーンの確認でエラー: ${err}`);
  }
  try {
    pollSensors();
  } catch (err) {
    console.warn(`[bgmjb] 感知の確認でエラー: ${err}`);
  }
  try {
    pollJingles();
  } catch (err) {
    console.warn(`[bgmjb] ジングル装置の確認でエラー: ${err}`);
  }
  try {
    pollSelectors();
  } catch (err) {
    console.warn(`[bgmjb] 選曲装置の確認でエラー: ${err}`);
  }
}, REDSTONE_POLL_TICKS);

// --- 孤立した記録の回収 ------------------------------------------------------

/**
 * その座標に今もその種類のブロックがあるか。
 * チャンクが読み込まれていなくて判定できない場合は undefined を返す。
 * 「読み込まれていないだけの生きたブロック」の記録を消さないための区別。
 */
function isBlockTypeAt(dimensionId, location, typeId) {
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
  return block.typeId === typeId;
}

function isJukeboxAt(dimensionId, location) {
  return isBlockTypeAt(dimensionId, location, BLOCK_ID);
}

/** ジングル装置の掃除用。台とは別の一覧を見るので判定も別に要る。 */
function isJingleAt(dimensionId, location) {
  return isBlockTypeAt(dimensionId, location, BLOCK_JINGLE_ID);
}

/**
 * 台以外のブロックに紐づく記録をまとめて掃除する。
 *
 * 種類ごとに**別の接頭辞一覧と別の判定**で回す。1 つにまとめると、ある種類の判定
 * （「この座標にスピーカーがあるか」）が別の種類の記録を「無い」と見て消してしまう。
 */
function sweepAuxiliaryMemory(budget) {
  const total = { checked: 0, removed: 0, skipped: 0 };
  const sweeps = [
    ...LINKED_BLOCKS.map((kind) => [
      kind.name,
      () =>
        sweepOrphanedLinkMemory(
          kind.prefixes,
          (dimensionId, location) => isBlockTypeAt(dimensionId, location, kind.typeId),
          budget
        ),
    ]),
    ["ジングル装置", () => sweepOrphanedJingleMemory(isJingleAt, budget)],
  ];

  for (const [name, sweep] of sweeps) {
    const result = sweep();
    if (result.removed > 0) {
      console.log(`[bgmjb] 無くなった${name}の記録を ${result.removed} 件回収しました。`);
    }
    total.checked += result.checked;
    total.removed += result.removed;
    total.skipped += result.skipped;
  }
  return total;
}

/**
 * 曲名表示（エンティティ）を置いているディメンション。
 * ワールドを読み込み直すと再生状態は消えるが札はワールドに残るので、
 * 鳴っていない台の札はここで拾う。読み込まれていないチャンクのぶんは次の周回。
 */
const LABEL_SWEEP_DIMENSIONS = ["minecraft:overworld", "minecraft:nether", "minecraft:the_end"];

// /setblock や /fill、ワールド編集で消された場合は破壊イベントが飛ばないので、
// 記録だけが残り続ける。定期的に読み込み済みのぶんを確認して回収する。
system.runInterval(() => {
  const result = sweepOrphanedJukeboxMemory(isJukeboxAt);
  if (result.removed > 0) {
    console.log(`[bgmjb] 無くなったジュークボックスの記録を ${result.removed} 件回収しました。`);
  }
  // スピーカー・エリア標・拡声器・ジングル装置は別の接頭辞一覧で持っているので、
  // 掃除も別に回す（台の判定で見ると、それらの座標が全部「無い」になる）。
  sweepAuxiliaryMemory();

  for (const dimensionId of LABEL_SWEEP_DIMENSIONS) {
    try {
      sweepLabels(world.getDimension(dimensionId));
    } catch (err) {
      // そのディメンションが引けないだけ。ほかは見に行く。
    }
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
  say("§7両方「成功」なのに無音なら、設定 > 音量 > 音楽 が 0 になっていないかも確認を。");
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

/**
 * コマンド経路の共通前処理。対象が決まらなければ理由を伝えて undefined を返す。
 * 同じ文面をコマンドごとに書き写すと、直すときに片方だけ直る。
 */
function requireTarget(entity) {
  const target = renameTarget(entity);
  if (!target) {
    entity.sendMessage(
      "§c対象が分かりません。§7ジュークボックスを見ながら実行するか、" +
        "リモコンを登録してから実行してください。"
    );
    return undefined;
  }
  // ロックはコマンド経路にも掛ける。画面だけ塞いでも横から触れるのでは意味がない。
  // ここが台に触るコマンド全部の通り道なので、1 か所で足りる。
  if (refusedByLock(entity, target.dimensionId, target.location)) return undefined;
  return target;
}


// --- コマンドで鳴らす・止める ------------------------------------------------
//
// `*at` はコマンドブロックからも呼べる（`ev.sourceEntity` が無い）。
// 座標がすべてなので返事を出す相手がおらず、代わりにコンテンツログへ出す。

/** 候補を出す数。全部並べるとチャットが流れて、肝心の 1 行が見えなくなる。 */
const COMMAND_CANDIDATE_LIMIT = 8;

/** 返事。相手がいなければコンテンツログへ（§ の色指定はログでは邪魔なので落とす）。 */
function replyToCommand(ev, message) {
  if (ev.sourceEntity) {
    try {
      ev.sourceEntity.sendMessage(message);
      return;
    } catch (err) {
      // 伝えられないだけ。ログへ回す。
    }
  }
  console.warn(`[bgmjb] ${message.replace(/§./g, "")}`);
}

/** 座標を人に見せる形に。 */
function formatLocation(location) {
  return `${location.x}, ${location.y}, ${location.z}`;
}

/**
 * 曲の指定を 1 曲に決める。id が完全一致すればそれを優先する。
 *
 * 🔴 **名前で 2 曲以上当たったら鳴らさず候補を出す。** 黙って 1 曲目を選ぶと、
 * 狙っていない曲が鳴り、しかも本人には理由が分からない。
 */
function resolveSongArgument(ev, argument) {
  const wanted = String(argument || "").trim();
  if (!wanted) {
    replyToCommand(ev, `§c使い方: /scriptevent ${ev.id} <曲 id か 名前の一部>`);
    return undefined;
  }
  const exact = catalog.songsById.get(wanted);
  if (exact) return exact;

  const matches = findSongs(catalog, wanted);
  if (matches.length === 0) {
    replyToCommand(ev, `§c「${wanted}」に当たる曲がありません。`);
    return undefined;
  }
  if (matches.length > 1) {
    const lines = matches
      .slice(0, COMMAND_CANDIDATE_LIMIT)
      .map((match) => `§7  ${match.song.id} = ${match.song.displayName}`)
      .join("\n");
    replyToCommand(
      ev,
      `§e「${wanted}」に ${matches.length} 曲当たりました。曲 id で指定してください。\n${lines}`
    );
    return undefined;
  }
  return matches[0].song;
}

/**
 * `*at` の `<x> <y> <z>` を読む。残りの語は曲の指定として返す。
 * 相対座標（`~`）は扱わない — 基準になる実行位置が scriptevent からは取れない。
 */
function readCommandCoordinates(ev, withSong) {
  const parts = String(ev.message || "")
    .trim()
    .split(/[ ]+/)
    .filter((part) => part.length > 0);
  const numbers = parts.slice(0, 3).map(Number);
  if (parts.length < 3 || numbers.some((value) => !Number.isFinite(value))) {
    replyToCommand(
      ev,
      `§c使い方: /scriptevent ${ev.id} <x> <y> <z>${withSong ? " <曲 id か 名前の一部>" : ""}` +
        "§7（相対座標 ~ は使えません）"
    );
    return undefined;
  }
  return {
    location: {
      x: Math.floor(numbers[0]),
      y: Math.floor(numbers[1]),
      z: Math.floor(numbers[2]),
    },
    rest: parts.slice(3).join(" "),
  };
}

/**
 * `*at` が対象にするディメンション。
 *
 * コマンドブロックから呼ぶと `sourceEntity` が無いので、コマンドブロック自身
 * （`sourceBlock`）の居るディメンションを使う。どちらも取れなければ主世界。
 */
function commandDimension(ev) {
  const from =
    (ev.sourceEntity && ev.sourceEntity.dimension) || (ev.sourceBlock && ev.sourceBlock.dimension);
  if (from) return from;
  try {
    return world.getDimension("minecraft:overworld");
  } catch (err) {
    return undefined;
  }
}

/** その座標のジュークボックス。無ければ理由を伝えて undefined。 */
function jukeboxBlockForCommand(ev, dimension, location) {
  let block;
  try {
    block = dimension.getBlock(location);
  } catch (err) {
    replyToCommand(ev, `§cその座標は読み込まれていません: ${formatLocation(location)}`);
    return undefined;
  }
  if (!block || block.typeId !== BLOCK_ID) {
    replyToCommand(ev, `§cその座標にジュークボックスがありません: ${formatLocation(location)}`);
    return undefined;
  }
  return block;
}

/**
 * ロックの判定。**画面と同じ `canOperateJukebox` を通す。**
 *
 * コマンドブロック（`sourceEntity` が無い）は通す — `canOperateJukebox` は
 * 相手が分からないときに許す作りで、ここで独自に断ると、ロックを掛けた本人が
 * 自分で組んだ装置まで動かなくなる。
 */
function refusedByCommandLock(ev, dimensionId, location) {
  if (canOperateJukebox(dimensionId, location, ev.sourceEntity)) return false;
  const owner = getJukeboxOwner(dimensionId, location);
  replyToCommand(
    ev,
    `§cこの台は §f${owner ? owner.name : "他の人"}§c がロックしています。` +
      "§7持ち主だけが操作できます。"
  );
  return true;
}

/**
 * 実際に鳴らす。**`requestJukeboxPlay` を通す** —
 * 連打よけ・後着優先・ロックの扱いをコマンド用に書き分けない。
 *
 * 投票が有効な台でも投票にはしない（「前回の曲をもう一度」と同じ扱い）。
 * コマンドで曲を決め打ちしているのに、投票で別の曲になるほうが筋が通らない。
 */
function playByCommand(ev, block, song, via) {
  const result = requestJukeboxPlay(block, song, ev.sourceEntity);
  if (result.played) {
    replyToCommand(ev, `§a再生: §f${song.displayName}§r §7(${via})`);
    return;
  }
  if (result.reason === "cooldown") return; // FR-11: 同じ人の連打は黙って無視する
  if (result.reason === "muted") {
    replyToCommand(ev, "§eこの台の音量が 0% なので鳴らしません。");
    return;
  }
  replyToCommand(ev, `§c再生できませんでした。§7(${result.reason})`);
}

/** on / off の引数を読む。どちらでもなければ使い方を伝えて undefined。 */
function readOnOff(ev) {
  const wanted = String(ev.message || "").trim().toLowerCase();
  if (wanted === "on") return true;
  if (wanted === "off") return false;
  ev.sourceEntity.sendMessage(`§c使い方: /scriptevent ${ev.id} <on|off>`);
  return undefined;
}

/**
 * スキップの要求。**投票が ON の台では過半数に届いたときだけ飛ばす。**
 *
 * 結果は成否にかかわらず必ずチャットへ出す（押しても何も起きないと、
 * 投票待ちなのか壊れているのかを本人が区別できない）。
 */
function requestSkip(player, dimensionId, location) {
  const songId = getActiveSongId(dimensionId, location);
  if (songId === undefined) {
    player.sendMessage("§eこの台は今なにも鳴っていません。");
    return;
  }

  let dimension;
  try {
    dimension = world.getDimension(dimensionId);
  } catch (err) {
    return;
  }

  if (getVotingEnabled(dimensionId, location)) {
    const vote = castSkipVote(
      dimensionId,
      location,
      player,
      songId,
      listenerCountOf(dimensionId, location)
    );
    if (!vote.passed) {
      player.sendMessage(
        `§eスキップに投票しました（${vote.have}/${vote.need}）。` +
          `§7あと ${vote.need - vote.have} 人です。`
      );
      return;
    }
  }

  const result = skipJukebox(dimension, location);
  // 飛ばしたら票は捨てる。次の曲へ持ち越すと、誰も頼んでいないのにすぐ飛ぶ。
  clearSkipVotes(dimensionId, location);
  if (!result.skipped) {
    player.sendMessage("§eこの台は今なにも鳴っていません。");
    return;
  }
  player.sendMessage(
    result.stopped ? "§7次の曲がありません。止めました。" : "§a次の曲へ進みました。"
  );
}

function renameJukebox(player, message) {
  const target = requireTarget(player);
  if (!target) return;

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
    const jukeboxes = sweepOrphanedJukeboxMemory(isJukeboxAt, Number.MAX_SAFE_INTEGER);
    // 台に繋ぐブロックとジングル装置の記録は別の接頭辞一覧なので、判定も掃除も別に回す。
    const auxiliary = sweepAuxiliaryMemory(Number.MAX_SAFE_INTEGER);
    const result = {
      checked: jukeboxes.checked + auxiliary.checked,
      removed: jukeboxes.removed + auxiliary.removed,
      skipped: jukeboxes.skipped + auxiliary.skipped,
    };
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

  // 例: /scriptevent bgmjb:play song_a        見ている台 / リモコンの登録先
  //     /scriptevent bgmjb:stop
  // 曲は id が完全一致すればそれ、当たらなければ名前の一部で探す。
  if (ev.id === "bgmjb:play" || ev.id === "bgmjb:stop") {
    // 「見ている台」も「リモコンの登録先」も人が要る。コマンドブロックからは *at を使う。
    if (!ev.sourceEntity) {
      console.warn(`[bgmjb] ${ev.id} は人が実行したときだけ使えます（座標指定は ${ev.id}at）。`);
      return;
    }
    const target = requireTarget(ev.sourceEntity);
    if (!target) return; // ロックの断りも requireTarget が出す

    let dimension;
    try {
      dimension = world.getDimension(target.dimensionId);
    } catch (err) {
      return;
    }

    if (ev.id === "bgmjb:stop") {
      stopJukebox(dimension, target.location);
      ev.sourceEntity.sendMessage(`§7再生を停止しました。§7(${target.via})`);
      return;
    }

    const song = resolveSongArgument(ev, ev.message);
    if (!song) return;
    const block = jukeboxBlockForCommand(ev, dimension, target.location);
    if (!block) return;
    playByCommand(ev, block, song, target.via);
    return;
  }

  // 例: /scriptevent bgmjb:playat 10 64 -3 song_a
  //     /scriptevent bgmjb:stopat 10 64 -3
  // コマンドブロックからも呼べる（返事はコンテンツログへ）。
  if (ev.id === "bgmjb:playat" || ev.id === "bgmjb:stopat") {
    const isPlay = ev.id === "bgmjb:playat";
    const dimension = commandDimension(ev);
    if (!dimension) return;
    const read = readCommandCoordinates(ev, isPlay);
    if (!read) return;
    if (refusedByCommandLock(ev, dimension.id, read.location)) return;

    if (!isPlay) {
      // 壊された後の鳴り残しも止めたいので、鳴っている台ならブロックの有無は見ない。
      // 鳴っておらず台も無いなら、黙って終わらずに理由を伝える。
      const playing = getActiveSongId(dimension.id, read.location) !== undefined;
      if (!playing && !jukeboxBlockForCommand(ev, dimension, read.location)) return;
      stopJukebox(dimension, read.location);
      replyToCommand(ev, `§7${formatLocation(read.location)} の再生を停止しました。`);
      return;
    }

    const song = resolveSongArgument(ev, read.rest);
    if (!song) return;
    const block = jukeboxBlockForCommand(ev, dimension, read.location);
    if (!block) return;
    playByCommand(ev, block, song, formatLocation(read.location));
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

    const target = requireTarget(ev.sourceEntity);
    if (!target) return;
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

    const target = requireTarget(ev.sourceEntity);
    if (!target) return;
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
    const target = requireTarget(ev.sourceEntity);
    if (!target) return;
    setJukeboxRadius(target.dimensionId, target.location, wanted);
    ev.sourceEntity.sendMessage(
      `§a聞こえる範囲を ${wanted} ブロックにしました。§7(${target.via})`
    );
    return;
  }

  // 例: /scriptevent bgmjb:sensor near   人が近づいたら前回の曲を鳴らす
  //     /scriptevent bgmjb:sensor area   同上・範囲内どこでも同じ音量
  //     /scriptevent bgmjb:sensor off    しない（既定）
  if (ev.id === "bgmjb:sensor") {
    if (!ev.sourceEntity) return;
    const wanted = String(ev.message || "").trim().toLowerCase();
    if (wanted !== SENSOR_OFF && wanted !== SENSOR_NEAR && wanted !== SENSOR_AREA) {
      ev.sourceEntity.sendMessage(
        `§c使い方: /scriptevent bgmjb:sensor <${SENSOR_OFF}|${SENSOR_NEAR}|${SENSOR_AREA}>`
      );
      return;
    }
    const target = requireTarget(ev.sourceEntity);
    if (!target) return;
    const mode = setSensorMode(target.dimensionId, target.location, wanted);
    ev.sourceEntity.sendMessage(
      `§a人が近づいたときの動きを「${sensorModeLabel(mode)}」にしました。§7(${target.via})`
    );
    return;
  }

  // 台の音量とは別物。こちらは自分にだけ掛かる倍率なので、対象は実行した本人。
  // 例: /scriptevent bgmjb:myvolume 50
  if (ev.id === "bgmjb:myvolume") {
    if (!ev.sourceEntity) return;
    const percent = Number(String(ev.message || "").trim());
    if (!Number.isFinite(percent) || percent < 0 || percent > 100) {
      ev.sourceEntity.sendMessage(`§c使い方: /scriptevent ${ev.id} <0〜100>`);
      return;
    }
    setPlayerJukeboxVolume(ev.sourceEntity, percent / 100);
    ev.sourceEntity.sendMessage(
      `§aジュークボックスの音量（自分だけ）を ${percent}% にしました。`
    );
    return;
  }

  // 例: /scriptevent bgmjb:skip   見ている台 / リモコンの登録先を次の曲へ
  if (ev.id === "bgmjb:skip") {
    if (!ev.sourceEntity) return;
    const target = requireTarget(ev.sourceEntity);
    if (!target) return;
    requestSkip(ev.sourceEntity, target.dimensionId, target.location);
    return;
  }

  // 例: /scriptevent bgmjb:gap 5
  if (ev.id === "bgmjb:gap") {
    if (!ev.sourceEntity) return;
    const seconds = Number(String(ev.message || "").trim());
    if (!Number.isFinite(seconds) || seconds < 0 || seconds > MAX_SONG_GAP_SECONDS) {
      ev.sourceEntity.sendMessage(
        `§c使い方: /scriptevent bgmjb:gap <0〜${MAX_SONG_GAP_SECONDS}>`
      );
      return;
    }
    const target = requireTarget(ev.sourceEntity);
    if (!target) return;
    const applied = setSongGapSeconds(target.dimensionId, target.location, seconds);
    ev.sourceEntity.sendMessage(`§a曲と曲のあいだを ${applied} 秒にしました。§7(${target.via})`);
    return;
  }

  // 例: /scriptevent bgmjb:lock on|off
  // 掛けるのも外すのも持ち主だけ（requireTarget がロックを見ている）。
  if (ev.id === "bgmjb:lock") {
    if (!ev.sourceEntity) return;
    const wanted = readOnOff(ev);
    if (wanted === undefined) return;
    const target = requireTarget(ev.sourceEntity);
    if (!target) return;
    const owner = setJukeboxOwner(
      target.dimensionId,
      target.location,
      wanted ? ev.sourceEntity : undefined
    );
    ev.sourceEntity.sendMessage(
      owner
        ? `§aこの台を §f${owner.name}§a だけが操作できるようにしました。§7(${target.via})`
        : `§7この台のロックを外しました。§7(${target.via})`
    );
    return;
  }

  // 例: /scriptevent bgmjb:progress on|off  （台ではなく自分に掛かる）
  if (ev.id === "bgmjb:progress") {
    if (!ev.sourceEntity) return;
    const wanted = readOnOff(ev);
    if (wanted === undefined) return;
    setProgressEnabled(ev.sourceEntity, wanted);
    ev.sourceEntity.sendMessage(
      wanted
        ? "§a再生中のバーを表示します。"
        : "§7再生中のバーを表示しません。"
    );
    return;
  }

  // 例: /scriptevent bgmjb:label on|off
  if (ev.id === "bgmjb:label") {
    if (!ev.sourceEntity) return;
    const wanted = readOnOff(ev);
    if (wanted === undefined) return;
    const target = requireTarget(ev.sourceEntity);
    if (!target) return;
    setLabelEnabled(target.dimensionId, target.location, wanted);
    ev.sourceEntity.sendMessage(
      `§a曲名を台の上に${wanted ? "表示します" : "表示しません"}。§7(${target.via})`
    );
    return;
  }

  // 例: /scriptevent bgmjb:particles off
  if (ev.id === "bgmjb:particles") {
    if (!ev.sourceEntity) return;
    const wanted = String(ev.message || "").trim().toLowerCase();
    if (wanted !== "on" && wanted !== "off") {
      ev.sourceEntity.sendMessage("§c使い方: /scriptevent bgmjb:particles <on|off>");
      return;
    }
    const target = requireTarget(ev.sourceEntity);
    if (!target) return;
    const enabled = setParticleEnabled(target.dimensionId, target.location, wanted === "on");
    ev.sourceEntity.sendMessage(
      `§a音符パーティクルを${enabled ? "出す" : "出さない"}ようにしました。§7(${target.via})`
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
