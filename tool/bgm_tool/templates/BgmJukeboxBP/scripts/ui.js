// ブロック右クリックで開く ActionForm 一式（FR-1〜FR-3、FR-5、FR-9〜FR-12）。
//
// メニュー階層: メインメニュー → カテゴリ選択 → 曲選択
// 「前回の曲」ボタンだけはカテゴリ・曲選択を飛ばして直接再生する（FR-12）。

import { system, world } from "@minecraft/server";
import { ActionFormData, ModalFormData, FormCancelationReason } from "@minecraft/server-ui";
import {
  BLOCK_ID,
  MODE_JUKEBOX,
  MODE_SOLO,
  SOLO_MODE_MUSIC,
  SOLO_MODE_PLAYSOUND,
  MIN_RADIUS,
  MAX_RADIUS,
  RADIUS_STEP,
  RADIUS_CHOICES,
  MAX_PLAYLIST_LENGTH,
  MAX_QUEUE_LENGTH,
  MAX_FAVORITES,
  VOTE_WINDOW_TICKS,
  TICKS_PER_SECOND,
} from "./constants.js";
import { getJukeboxLastSong, getSoloLastSong } from "./memory.js";
import {
  requestJukeboxPlay,
  playSolo,
  stopAll,
  stopJukebox,
  stopSolo,
  getActiveSongId,
} from "./playback.js";
import {
  getJukeboxVolume,
  setJukeboxVolume,
  getJukeboxName,
  setJukeboxName,
  getSoloVolume,
  setSoloVolume,
  getSoloMode,
  setSoloMode,
  getJukeboxLoopMode,
  setJukeboxLoopMode,
  getSoloLoopMode,
  setSoloLoopMode,
  loopModeLabel,
  LOOP_CHOICES,
  getJukeboxRadius,
  setJukeboxRadius,
  getRedstoneEnabled,
  setRedstoneEnabled,
  getRedstoneFinishEnabled,
  setRedstoneFinishEnabled,
  getPlaylistMode,
  setPlaylistMode,
  playlistModeLabel,
  PLAYLIST_CHOICES,
  getPlaylistSongIds,
  setPlaylistSongIds,
  resolvePlaylist,
  getQueueSongIds,
  setQueueSongIds,
  enqueueSong,
  removeQueuedSong,
  getVotingEnabled,
  setVotingEnabled,
} from "./settings.js";
import {
  getRemoteLink,
  getRemoteLinks,
  selectRemoteLink,
  clearRemoteLink,
  formatLinkLabel,
  refreshRemoteLoreLabel,
} from "./remote.js";
import {
  getFavoriteSongIds,
  isFavorite,
  toggleFavorite,
  removeFavorite,
  resolveFavorites,
} from "./favorites.js";
import { castVote, voteTally } from "./voting.js";

const TITLE = "BGMジュークボックス";
const REMOTE_TITLE = "BGMリモコン";

/**
 * 曲の検索を出し始める曲数と、結果の上限。
 *
 * 上限を設けるのは、上限いっぱい（50曲×20カテゴリ = 1000曲）で
 * 全部並べると ActionForm が実用にならないため。絞り込みを促す。
 */
const SEARCH_MIN_SONGS = 10;
const SEARCH_RESULT_LIMIT = 40;

/** 同じプレイヤーに対してフォームを二重に開かないための管理。 */
const openForPlayer = new Set();

/**
 * フォームの表示自体に失敗したことを表す返り値。
 * 「ユーザーが閉じた」と区別できないと、代替の画面へ切り替える判断ができない。
 */
export const FORM_FAILED = Object.freeze({ failed: true });

function sleepTicks(ticks) {
  return new Promise((resolve) => system.runTimeout(resolve, ticks));
}

/**
 * フォーム表示。右クリック処理の直後は `UserBusy` で即閉じされることがあるので、
 * その場合だけ少し待って開き直す（無条件に開き直すと開閉を繰り返して
 * 「押しても反応しない」ように見えるため、理由を限定し回数も制限する）。
 */
async function showForm(player, form, maxRetries = 5) {
  if (openForPlayer.has(player.id)) return undefined;
  openForPlayer.add(player.id);
  try {
    for (let attempt = 0; attempt <= maxRetries; attempt++) {
      const response = await form.show(player);
      if (
        response.canceled &&
        response.cancelationReason === FormCancelationReason.UserBusy
      ) {
        await sleepTicks(10);
        continue;
      }
      return response;
    }
    return undefined;
  } catch (err) {
    console.warn(`[bgmjb] フォーム表示に失敗しました: ${err}`);
    return FORM_FAILED;
  } finally {
    openForPlayer.delete(player.id);
  }
}

async function showButtons(player, { body, buttons, title = TITLE }) {
  const form = new ActionFormData().title(title);
  if (body) form.body(body);
  for (const button of buttons) form.button(button.label);

  const response = await showForm(player, form);
  if (!response || response === FORM_FAILED || response.canceled) {
    if (response === FORM_FAILED) {
      player.sendMessage("§c画面を開けませんでした。コンテンツログを確認してください。");
    }
    return undefined;
  }
  // 範囲外が返ってきたら「選ばれなかった」扱いにする。
  // undefined を返して呼び出し側で連鎖させると輪になりやすい。
  return buttons[response.selection];
}

/**
 * メインメニューのボタン構成を組み立てる（副作用なし・ハーネスから直接検証する）。
 *
 * FR-1 の 3 ボタンは常に同じ並びで先頭に置き、FR-12 の「前回の曲」はその後ろに足す。
 * ジュークボックス型（ブロックごと）と個人BGM型（プレイヤーごと）は独立して
 * 記憶するので、両方ある場合はどちらの前回かが分かるよう接尾辞を付ける。
 *
 * `jukeboxFavorited` / `soloFavorited` は「前回の曲」をお気に入りに入れているかどうか。
 * **前回の曲がある場合だけ**トグルボタンを出す（曲を選ばずにお気に入りへ入れる先が無い）。
 * `queue`（`{visible, length}`）は「今まさに鳴っている」ジュークボックスでだけ出す
 * — 何も鳴っていない台に「次の曲を予約」は意味が通らない（それは「再生」と同じになる）。
 */
export function buildMainMenuButtons({
  jukeboxLastSong,
  soloLastSong,
  jukeboxFavorited = false,
  soloFavorited = false,
  queue,
} = {}) {
  const buttons = [
    { id: "play_jukebox", label: "ジュークボックスとして再生" },
    { id: "play_solo", label: "個人BGMとして再生" },
    { id: "stop", label: "停止" },
  ];

  const both = Boolean(jukeboxLastSong) && Boolean(soloLastSong);
  if (jukeboxLastSong) {
    buttons.push({
      id: "again_jukebox",
      songId: jukeboxLastSong.id,
      label:
        `▶ 前回の曲をもう一度再生: ${jukeboxLastSong.displayName}` +
        (both ? " §7[ジュークボックス]" : ""),
    });
    buttons.push({
      id: "fav_jukebox",
      songId: jukeboxLastSong.id,
      label: jukeboxFavorited
        ? `★ お気に入りから外す: ${jukeboxLastSong.displayName}`
        : `☆ お気に入りに追加: ${jukeboxLastSong.displayName}`,
    });
  }
  if (soloLastSong) {
    buttons.push({
      id: "again_solo",
      songId: soloLastSong.id,
      label:
        `▶ 前回の曲をもう一度再生: ${soloLastSong.displayName}` +
        (both ? " §7[個人BGM]" : ""),
    });
    buttons.push({
      id: "fav_solo",
      songId: soloLastSong.id,
      label: soloFavorited
        ? `★ お気に入りから外す: ${soloLastSong.displayName}`
        : `☆ お気に入りに追加: ${soloLastSong.displayName}`,
    });
  }

  if (queue && queue.visible) {
    buttons.push({
      id: "queue",
      label: `＋ 次に流す曲を予約 §7(${queue.length}/${MAX_QUEUE_LENGTH})`,
    });
  }

  buttons.push({ id: "settings", label: "⚙ 音量などの設定" });
  return buttons;
}

/**
 * AC-16: カタログ更新で消えた曲 id は「前回の曲」として出さない。
 * 存在チェックに落ちたら undefined を返すだけで、ボタン自体が生えない。
 */
function resolveSong(catalog, songId) {
  if (!songId) return undefined;
  return catalog.songsById.get(songId);
}

/** フォームを開いている間にブロックが壊されている可能性があるので毎回取り直す。 */
function getJukeboxBlock(dimension, location) {
  let block;
  try {
    block = dimension.getBlock(location);
  } catch (err) {
    return undefined;
  }
  if (!block || block.typeId !== BLOCK_ID) return undefined;
  return block;
}

function announcePlaying(player, song) {
  // FR-5
  player.onScreenDisplay.setActionBar(`▶ 再生中: ${song.displayName}`);
}

/**
 * ジュークボックスの呼び名。名前が付いていればそれ、無ければ座標。
 * リモコンのメニュー・ロア・チャットの文言はすべてこれを通す。
 */
export function jukeboxLabel(dimensionId, location) {
  return getJukeboxName(dimensionId, location) || formatLinkLabel(dimensionId, location);
}

/** 音量 0% で鳴らそうとしたときの案内。黙って無音だと壊れて見える。 */
function warnMuted(player, isSolo) {
  player.sendMessage(
    `§e${isSolo ? "個人BGM" : "このジュークボックス"}の音量が 0% なので鳴らしません。` +
      "§7⚙ から音量を上げてください。"
  );
}

/** モードに応じた再生処理（FR-4）。「前回の曲」もここを通る（FR-12）。 */
function playSong(player, dimension, location, mode, song, playlist) {
  if (mode === MODE_SOLO) {
    const result = playSolo(player, song);
    if (!result.played) {
      if (result.reason === "muted") {
        warnMuted(player, true);
        return;
      }
      // コマンドが弾かれたことを黙って飲み込むと「押しても無反応」にしか見えない。
      player.sendMessage("§c個人BGMの再生に失敗しました。");
      player.sendMessage(`§7コマンド: ${result.command}`);
      player.sendMessage(`§7理由: ${result.error}`);
      return;
    }
    announcePlaying(player, song);
    return;
  }

  const block = getJukeboxBlock(dimension, location);
  if (!block) {
    player.sendMessage("§cジュークボックスが見つかりませんでした。");
    return;
  }
  // 後着優先。既に鳴っていれば止めて差し替える（マルチで同じ台を触っても重ならない）。
  const result = requestJukeboxPlay(block, song, player, playlist);
  if (!result.played) {
    if (result.reason === "muted") warnMuted(player, false);
    return; // FR-11: 同じ人の 1 秒未満の連打は黙って無視する
  }
  announcePlaying(player, song);
}

/**
 * 曲を選んだときの入口。**投票が有効なジュークボックスでは、再生の代わりに投票を受け付ける。**
 *
 * 「前回の曲をもう一度」（again_jukebox・リモコンの again も同様）はここを通さず
 * 直接 `playSong` を呼ぶ — 一度決まった曲へすぐ戻したいだけの操作に毎回投票を
 * 挟むのは煩わしい。投票の対象は「新しく選ぶ」経路（カテゴリ→曲・検索・お気に入り）だけ。
 */
function chooseSong(player, dimension, location, mode, song, playlist) {
  if (mode === MODE_JUKEBOX && dimension && location && getVotingEnabled(dimension.id, location)) {
    const result = castVote(dimension.id, location, player, song);
    const seconds = Math.round(VOTE_WINDOW_TICKS / TICKS_PER_SECOND);
    if (result.started) {
      player.sendMessage(
        `§a投票を受け付けました: 「${song.displayName}」\n` +
          `§7${seconds}秒後に一番多い曲を再生します。ほかの人が選ぶとその曲にも票が入ります。`
      );
    } else {
      const lines = result.tally.map((entry) => `${entry.songName} ${entry.count}票`).join(" / ");
      player.sendMessage(`§a投票を受け付けました: 「${song.displayName}」\n§7現在の得票: ${lines}`);
    }
    return;
  }
  playSong(player, dimension, location, mode, song, playlist);
}

export async function openMainMenu(player, block, catalog) {
  const dimension = block.dimension;
  const location = { x: block.location.x, y: block.location.y, z: block.location.z };

  // 下位のメニューから「← 戻る」で帰ってくる先。フォームを開いている間に
  // ブロックが壊されている可能性があるので、そのつど取り直す。
  const openRoot = async () => {
    const current = getJukeboxBlock(dimension, location);
    if (current) await openMainMenu(player, current, catalog);
  };

  const jukeboxLastSong = resolveSong(catalog, getJukeboxLastSong(dimension.id, location));
  const soloLastSong = resolveSong(catalog, getSoloLastSong(player));
  // 「次に流す曲を予約」は、いま実際に鳴っている台でだけ意味が通る
  // （鳴っていない台に予約しても「再生」と区別が付かない）。
  const isPlaying = Boolean(getActiveSongId(dimension.id, location));
  const buttons = buildMainMenuButtons({
    jukeboxLastSong,
    soloLastSong,
    jukeboxFavorited: jukeboxLastSong ? isFavorite(player, jukeboxLastSong.id) : false,
    soloFavorited: soloLastSong ? isFavorite(player, soloLastSong.id) : false,
    queue: isPlaying
      ? { visible: true, length: getQueueSongIds(dimension.id, location).length }
      : undefined,
  });

  const name = getJukeboxName(dimension.id, location);
  const body = name ? `§f${name}\n§r操作を選んでください。` : "操作を選んでください。";

  const chosen = await showButtons(player, { body, buttons });
  if (!chosen) return;

  switch (chosen.id) {
    case "play_jukebox":
      await openCategoryMenu(player, dimension, location, catalog, MODE_JUKEBOX, openRoot);
      return;
    case "play_solo":
      await openCategoryMenu(player, dimension, location, catalog, MODE_SOLO, openRoot);
      return;
    case "stop":
      // FR-6: モードを問わず両方の停止コマンドを毎回実行する。
      stopAll(player, dimension, location);
      player.sendMessage("§7再生を停止しました。");
      return;
    case "again_jukebox":
      playSong(player, dimension, location, MODE_JUKEBOX, catalog.songsById.get(chosen.songId));
      return;
    case "again_solo":
      playSong(player, dimension, location, MODE_SOLO, catalog.songsById.get(chosen.songId));
      return;
    case "fav_jukebox":
    case "fav_solo":
      toggleFavoriteAndReport(player, chosen.songId);
      await openRoot();
      return;
    case "queue":
      await openQueuePicker(player, dimension, location, catalog, openRoot);
      return;
    case "settings":
      await openSettings(player, { dimension, location, catalog, openRoot });
      return;
    default:
      return;
  }
}

/** お気に入りを切り替えて、結果をチャットで伝える。 */
function toggleFavoriteAndReport(player, songId) {
  const result = toggleFavorite(player, songId);
  if (result.full) {
    player.sendMessage(`§cお気に入りは ${MAX_FAVORITES} 曲までです。先に何曲か外してください。`);
    return;
  }
  player.sendMessage(
    result.favorited ? "§a★ お気に入りに追加しました。" : "§7☆ お気に入りから外しました。"
  );
}

/**
 * 次に流す曲を予約する（今まさに鳴っているジュークボックス向け）。
 *
 * 曲を選んでも**即座には切り替わらない** — 今の曲が鳴り終わったら順に流れる。
 * カテゴリ→曲の 2 段階選択は `openCategoryMenu` と同じ構成だが、終着点が
 * 「再生」ではなく「予約」なので、独立した最小限の関数として持つ
 * （`openCategoryMenu`/`openSongMenu` は検索・お気に入り・投票と絡む再生の主経路で、
 * そこへ「予約かどうか」のフラグを増やし始めるとその 2 関数の見通しが悪くなる）。
 */
export async function openQueuePicker(player, dimension, location, catalog, openRoot) {
  const categories = catalog.categories.filter((category) => category.songs.length > 0);
  if (categories.length === 0) {
    player.sendMessage("§c曲が登録されていません。");
    return;
  }

  const buttons = categories.map((category) => ({
    id: "category",
    category,
    label: `${category.displayName} §7(${category.songs.length})`,
  }));
  buttons.push({ id: "back", label: "← 戻る" });

  const chosenCategory = await showButtons(player, {
    body: "予約する曲のカテゴリを選んでください。",
    buttons,
  });
  if (!chosenCategory) return;
  if (chosenCategory.id === "back") {
    if (openRoot) await openRoot();
    return;
  }

  const category = chosenCategory.category;
  const songButtons = category.songs.map((song) => ({ id: "song", song, label: song.displayName }));
  songButtons.push({ id: "back", label: "← 戻る" });

  const chosenSong = await showButtons(player, {
    body: `${category.displayName}: 予約する曲を選んでください。`,
    buttons: songButtons,
  });
  if (!chosenSong) return;
  if (chosenSong.id === "back") {
    await openQueuePicker(player, dimension, location, catalog, openRoot);
    return;
  }

  const song = chosenSong.song;
  const result = enqueueSong(dimension.id, location, song.id);
  if (!result.ok) {
    player.sendMessage(
      result.reason === "duplicate"
        ? `§7「${song.displayName}」は既に予約されています。`
        : `§c予約は ${MAX_QUEUE_LENGTH} 曲までです。`
    );
  } else {
    player.sendMessage(`§a「${song.displayName}」を予約しました（${result.position} 番目）。`);
  }
  if (openRoot) await openRoot();
}

// --- リモコン ---------------------------------------------------------------

/**
 * リモコンのメニュー構成（副作用なし・ハーネスから直接検証する）。
 *
 * ジュークボックス側の操作はリンク先が登録されているときだけ出す。
 * 個人BGMはブロックに紐づかないので、リンクの有無に関わらず常に出す
 * （= リモコンだけ持っていればどこでも自分用の BGM を掛けられる）。
 */
export function buildRemoteMenuButtons({
  link,
  jukeboxLastSong,
  soloLastSong,
  linkCount = 0,
  jukeboxFavorited = false,
  soloFavorited = false,
  queue,
}) {
  const buttons = [];
  if (link) {
    buttons.push({ id: "play_jukebox", label: "ジュークボックスで再生" });
    buttons.push({ id: "stop_jukebox", label: "ジュークボックスを停止" });
    if (jukeboxLastSong) {
      buttons.push({
        id: "again_jukebox",
        songId: jukeboxLastSong.id,
        label: `▶ 前回の曲: ${jukeboxLastSong.displayName} §7[ジュークボックス]`,
      });
      buttons.push({
        id: "fav_jukebox",
        songId: jukeboxLastSong.id,
        label: jukeboxFavorited
          ? `★ お気に入りから外す: ${jukeboxLastSong.displayName}`
          : `☆ お気に入りに追加: ${jukeboxLastSong.displayName}`,
      });
    }
    if (queue && queue.visible) {
      buttons.push({
        id: "queue",
        label: `＋ 次に流す曲を予約 §7(${queue.length}/${MAX_QUEUE_LENGTH})`,
      });
    }
    // 2 台以上登録しているときだけ選び直す入口を出す。
    if (linkCount > 1) {
      buttons.push({ id: "switch", label: `⇄ 操作する台を選ぶ （${linkCount} 台）` });
    }
  }
  buttons.push({ id: "play_solo", label: "個人BGMを再生" });
  buttons.push({ id: "stop_solo", label: "個人BGMを停止" });
  if (soloLastSong) {
    buttons.push({
      id: "again_solo",
      songId: soloLastSong.id,
      label: `▶ 前回の曲: ${soloLastSong.displayName} §7[個人BGM]`,
    });
    buttons.push({
      id: "fav_solo",
      songId: soloLastSong.id,
      label: soloFavorited
        ? `★ お気に入りから外す: ${soloLastSong.displayName}`
        : `☆ お気に入りに追加: ${soloLastSong.displayName}`,
    });
  }
  buttons.push({ id: "settings", label: "⚙ 音量などの設定" });
  if (link) {
    buttons.push({
      id: "unlink",
      label: linkCount > 1 ? "この台のリンクを解除" : "リンクを解除",
    });
  }
  return buttons;
}

/**
 * リンク先のジュークボックスを引き当てる。
 *
 * 「遠くて読み込まれていない」と「壊されて無くなっている」は原因も対処も違うので、
 * 呼び出し側がそのまま出せる文言に分けて返す。
 */
export function resolveLinkedJukebox(link) {
  if (!link) return { error: "リモコンにジュークボックスが登録されていません。" };

  let dimension;
  try {
    dimension = world.getDimension(link.dimensionId);
  } catch (err) {
    dimension = undefined;
  }
  if (!dimension) {
    return { error: `リンク先のディメンションが見つかりません（${link.dimensionId}）。` };
  }

  let block;
  try {
    block = dimension.getBlock(link.location);
  } catch (err) {
    return {
      dimension,
      error:
        "リンク先が読み込まれていません。§7そのジュークボックスの近くに誰もいないと操作できません。",
    };
  }
  if (!block || block.typeId !== BLOCK_ID) {
    return {
      dimension,
      error: "リンク先にジュークボックスがありません。§7壊された可能性があります。",
    };
  }
  return { dimension, block };
}

/** リモコンを右クリックしたときのメニュー。 */
export async function openRemoteMenu(player, catalog) {
  const link = getRemoteLink(player);
  const openRoot = async () => {
    await openRemoteMenu(player, catalog);
  };

  const links = getRemoteLinks(player);
  const jukeboxLastSong = link
    ? resolveSong(catalog, getJukeboxLastSong(link.dimensionId, link.location))
    : undefined;
  const soloLastSong = resolveSong(catalog, getSoloLastSong(player));
  const linkedActive =
    link && Boolean(getActiveSongId(link.dimensionId, link.location));
  const buttons = buildRemoteMenuButtons({
    link,
    jukeboxLastSong,
    soloLastSong,
    linkCount: links.length,
    jukeboxFavorited: jukeboxLastSong ? isFavorite(player, jukeboxLastSong.id) : false,
    soloFavorited: soloLastSong ? isFavorite(player, soloLastSong.id) : false,
    queue: linkedActive
      ? { visible: true, length: getQueueSongIds(link.dimensionId, link.location).length }
      : undefined,
  });

  let body;
  if (link) {
    const label = jukeboxLabel(link.dimensionId, link.location);
    const named = Boolean(getJukeboxName(link.dimensionId, link.location));
    // 名前が付いていれば名前を主役にして座標は補足に回す。無ければ従来どおり座標だけ。
    body = named
      ? `リンク先: §f${label}\n§7${formatLinkLabel(link.dimensionId, link.location)}`
      : `リンク先: §f${label}`;
    // 登録した後で名前が変わっていたら、リモコンのロアも今の呼び名に直す。
    refreshRemoteLoreLabel(player, label);
  } else {
    body = "リンク先: §c未設定\n§7ジュークボックスをリモコンで右クリックすると登録できます。";
  }

  const chosen = await showButtons(player, { title: REMOTE_TITLE, body, buttons });
  if (!chosen) return;

  switch (chosen.id) {
    case "play_jukebox":
    case "again_jukebox": {
      const target = resolveLinkedJukebox(link);
      if (!target.block) {
        player.sendMessage(`§c${target.error}`);
        return;
      }
      const location = link.location;
      if (chosen.id === "again_jukebox") {
        playSong(player, target.dimension, location, MODE_JUKEBOX, catalog.songsById.get(chosen.songId));
        return;
      }
      await openCategoryMenu(
        player,
        target.dimension,
        location,
        catalog,
        MODE_JUKEBOX,
        openRoot
      );
      return;
    }
    case "stop_jukebox": {
      // 止めるだけならブロックそのものは要らない。壊された後の鳴り残しも止められる。
      const target = resolveLinkedJukebox(link);
      if (!target.dimension) {
        player.sendMessage(`§c${target.error}`);
        return;
      }
      stopJukebox(target.dimension, link.location);
      player.sendMessage("§7ジュークボックスの再生を停止しました。");
      return;
    }
    case "fav_jukebox":
    case "fav_solo":
      toggleFavoriteAndReport(player, chosen.songId);
      await openRoot();
      return;
    case "queue": {
      const target = resolveLinkedJukebox(link);
      if (!target.block) {
        player.sendMessage(`§c${target.error}`);
        return;
      }
      await openQueuePicker(player, target.dimension, link.location, catalog, openRoot);
      return;
    }
    case "play_solo":
      // 個人BGMはブロックに紐づかないので座標は使わない。
      await openCategoryMenu(player, undefined, undefined, catalog, MODE_SOLO, openRoot);
      return;
    case "again_solo":
      playSong(player, undefined, undefined, MODE_SOLO, catalog.songsById.get(chosen.songId));
      return;
    case "stop_solo":
      stopSolo(player);
      player.sendMessage("§7個人BGMを停止しました。");
      return;
    case "settings": {
      const target = link ? resolveLinkedJukebox(link) : undefined;
      await openSettings(player, {
        dimension: target ? target.dimension : undefined,
        location: link ? link.location : undefined,
        catalog,
        openRoot,
      });
      return;
    }
    case "switch":
      await openLinkPicker(player, catalog, links);
      return;
    case "unlink": {
      // 複数登録しているときは、いま操作している台だけ外す。
      const key = links.length > 0 ? links[0].key : undefined;
      clearRemoteLink(player, links.length > 1 ? key : undefined);
      player.sendMessage(
        links.length > 1
          ? "§7この台のリンクを解除しました。"
          : "§7リモコンのリンクを解除しました。"
      );
      await openRemoteMenu(player, catalog);
      return;
    }
    default:
      return;
  }
}

/** 登録済みの台から、いま操作する台を選び直す。 */
async function openLinkPicker(player, catalog, links) {
  const buttons = links.map((entry, index) => ({
    id: "link",
    key: entry.key,
    label:
      `${index === 0 ? "§a▶ " : ""}${jukeboxLabel(entry.dimensionId, entry.location)}` +
      `\n§7${formatLinkLabel(entry.dimensionId, entry.location)}`,
  }));
  buttons.push({ id: "back", label: "← 戻る" });

  const chosen = await showButtons(player, {
    title: REMOTE_TITLE,
    body: "操作する台を選んでください。",
    buttons,
  });
  if (!chosen) return;
  if (chosen.id === "link") {
    selectRemoteLink(player, chosen.key);
  }
  await openRemoteMenu(player, catalog);
}

/**
 * 音量スライダーの既定の刻み（%）。
 * 実際の刻みはパックに用意された段階から割り出す（catalog.volumeStep）ので、
 * これはカタログが無い場合の保険。
 */
export const VOLUME_STEP_PERCENT = 10;

/** スライダーが使えない環境向けのボタン選択肢。 */
export const VOLUME_CHOICES = [1, 0.8, 0.6, 0.5, 0.4, 0.2, 0];

function volumeLabel(value) {
  return `${Math.round(value * 100)}%`;
}

/**
 * 数値の設定をスライダーで尋ねる。駄目ならボタン選択に落とす。
 *
 * **段階のある「数値」だけスライダーにする。** ループや連続再生のような
 * 名前付きの選択肢はボタンのほうが選びやすい（値の大小に意味が無く、
 * スライダーだと目盛りの数字から中身が読み取れないため）。
 *
 * `ModalFormData` の `slider()` は server-ui の版によって引数の形が違う
 * （位置引数 → options オブジェクト）。実機は 2.1.0 なので options 形式で通るはずだが、
 * 外したときに「開いても何も起きない」で詰まないよう、失敗を検出したら
 * その場でボタン選択へ切り替える。
 *
 * @returns {{supported: boolean, value?: number}} value が undefined ならキャンセル
 */
async function askNumberWithSlider(player, title, label, { min, max, step, value }) {
  let form;
  try {
    form = new ModalFormData().title(title);
    form.slider(label, min, max, {
      valueStep: step,
      defaultValue: Math.min(max, Math.max(min, Math.round(value))),
    });
  } catch (err) {
    console.warn(`[bgmjb] スライダーを組み立てられません: ${err}`);
    return { supported: false };
  }

  const response = await showForm(player, form);
  if (response === FORM_FAILED) return { supported: false };
  if (!response || response.canceled) return { supported: true, value: undefined };

  const values = response.formValues;
  if (!values || typeof values[0] !== "number") {
    // 引数の形が食い違うと、値が返らない・数値でない形で表面化する。
    console.warn(`[bgmjb] スライダーの値を読めません: ${JSON.stringify(values)}`);
    return { supported: false };
  }
  return { supported: true, value: Math.min(max, Math.max(min, values[0])) };
}

/**
 * 音量を尋ねる（0.0〜1.0）。
 * @returns {number|undefined} キャンセルなら undefined。
 */
async function askVolume(player, title, description, current, step = VOLUME_STEP_PERCENT) {
  const viaSlider = await askNumberWithSlider(player, title, `${description}\n音量 (%)`, {
    min: 0,
    max: 100,
    step,
    value: current * 100,
  });
  if (viaSlider.supported) {
    return viaSlider.value === undefined ? undefined : viaSlider.value / 100;
  }
  return await askVolumeWithButtons(player, description, current);
}

/**
 * 聞こえる範囲を尋ねる（ブロック）。
 * スライダーなら 4〜64 を 4 刻みで、駄目なら代表値のボタン選択に落とす。
 */
async function askRadius(player, current) {
  const description =
    "このジュークボックスが聞こえる範囲\n" +
    "§7広げても近くで聞いたときの音量は変わりません（遠くまで届くだけ）。";
  const viaSlider = await askNumberWithSlider(
    player,
    "BGMジュークボックス: 聞こえる範囲",
    `${description}\n範囲 (ブロック)`,
    { min: MIN_RADIUS, max: MAX_RADIUS, step: RADIUS_STEP, value: current }
  );
  if (viaSlider.supported) return viaSlider.value;

  const choices = RADIUS_CHOICES.map((value) => ({
    id: "radius",
    value,
    label: `${value} ブロック${value === current ? "  §7(現在)" : ""}`,
  }));
  choices.push({ id: "back", label: "← 戻る" });
  const picked = await showButtons(player, { body: description, buttons: choices });
  return picked && picked.id === "radius" ? picked.value : undefined;
}

/**
 * 選択肢から 1 つ選ばせる。
 *
 * **押すたびに次へ回すのではなく、選択肢を全部並べて一発で選ばせる。**
 * 回す方式だと目当ての値まで何度も押すことになり、今どれなのかも
 * 押してみないと分からない。値の大小に意味が無い設定はこちらが速い。
 *
 * @param choices `[{ value, label }]`
 * @returns 選ばれた値。閉じられた・戻るなら undefined。
 */
async function askChoice(player, description, choices, current) {
  const buttons = choices.map((choice) => ({
    id: "choice",
    value: choice.value,
    label: `${choice.value === current ? "§a▶ " : ""}${choice.label}`,
  }));
  buttons.push({ id: "back", label: "← 戻る" });

  const picked = await showButtons(player, { body: description, buttons });
  return picked && picked.id === "choice" ? picked.value : undefined;
}

/**
 * 文字を入力させる。
 *
 * `textField(label, placeholder)` の 2 引数までは server-ui のどの版でも同じ形なので、
 * **defaultValue は渡さない**（スライダーで踏んだ「版によって 3 引数目の意味が違う」を
 * 避ける。現在値は説明文に載せれば足りる）。
 *
 * @returns {{supported: boolean, value?: string}} value が undefined ならキャンセル
 */
async function askText(player, title, description, placeholder) {
  let form;
  try {
    form = new ModalFormData().title(title);
    form.textField(description, placeholder);
  } catch (err) {
    console.warn(`[bgmjb] 入力欄を組み立てられません: ${err}`);
    return { supported: false };
  }

  const response = await showForm(player, form);
  if (response === FORM_FAILED) return { supported: false };
  if (!response || response.canceled) return { supported: true, value: undefined };

  const values = response.formValues;
  if (!values) return { supported: false };
  // 空欄で決定した場合は "" が返る。undefined を返す版もあるので同じ扱いにする。
  const value = values[0];
  if (value === undefined || value === null) return { supported: true, value: "" };
  if (typeof value !== "string") {
    console.warn(`[bgmjb] 入力値を読めません: ${JSON.stringify(values)}`);
    return { supported: false };
  }
  return { supported: true, value };
}

async function askVolumeWithButtons(player, description, current) {
  const choices = VOLUME_CHOICES.map((value) => ({
    id: "volume",
    value,
    label: `${volumeLabel(value)}${Math.abs(value - current) < 1e-6 ? "  §7(現在)" : ""}`,
  }));
  choices.push({ id: "back", label: "← 戻る" });

  const picked = await showButtons(player, { body: description, buttons: choices });
  return picked && picked.id === "volume" ? picked.value : undefined;
}

/**
 * プレイリスト（自分で組んだ曲順）の編集。
 *
 * カテゴリ順・ランダムは「そのカテゴリ全部」しか選べないので、
 * 「この 5 曲だけを、この順で」が作れなかった。ここで組む。
 *
 * **並び順そのものを 1 画面に出す。** 何番目に何が入っているかが見えないと、
 * 上げ下げの操作が当てずっぽうになる。
 */
export async function openPlaylistMenu(player, dimension, location, catalog, openRoot) {
  const ids = getPlaylistSongIds(dimension.id, location);
  const songs = resolvePlaylist(catalog, ids);
  // 曲が消えている（パックを作り直した）場合は、黙って直さず数で伝える。
  const missing = ids.length - songs.length;

  const buttons = songs.map((song, index) => ({
    id: "song",
    index,
    label: `${index + 1}. ${song.displayName}`,
  }));
  buttons.push({ id: "add", label: "§a+ 曲を追加" });
  if (songs.length > 0) {
    buttons.push({ id: "clear", label: "§c全部消す" });
  }
  buttons.push({ id: "back", label: "← 戻る" });

  const body =
    songs.length === 0
      ? "まだ 1 曲も入っていません。\n§7「曲を追加」で組んでください。" +
        "\n§7組んだあと、設定の「連続再生」で「プレイリストを順番に」を選ぶと流れます。"
      : `上から順に流します（${songs.length} / ${MAX_PLAYLIST_LENGTH} 曲）。\n` +
        "§7曲を選ぶと、順番の変更と取り外しができます。" +
        (missing > 0
          ? `\n§c※ ${missing} 曲が今のパックに見つからないので外しました。`
          : "");

  const chosen = await showButtons(player, { body, buttons });
  if (!chosen) return;
  if (chosen.id === "back") {
    if (openRoot) await openRoot();
    return;
  }

  const reopen = () => openPlaylistMenu(player, dimension, location, catalog, openRoot);

  if (chosen.id === "clear") {
    setPlaylistSongIds(dimension.id, location, []);
    player.sendMessage("§7プレイリストを空にしました。");
    await reopen();
    return;
  }

  if (chosen.id === "add") {
    if (songs.length >= MAX_PLAYLIST_LENGTH) {
      player.sendMessage(
        `§cプレイリストに入れられるのは ${MAX_PLAYLIST_LENGTH} 曲までです。`
      );
      await reopen();
      return;
    }
    const picked = await pickSongForPlaylist(player, catalog, reopen);
    if (picked) {
      const current = getPlaylistSongIds(dimension.id, location);
      if (current.indexOf(picked.id) >= 0) {
        player.sendMessage(`§7「${picked.displayName}」は既に入っています。`);
      } else {
        setPlaylistSongIds(dimension.id, location, [...current, picked.id]);
        player.sendMessage(`§a「${picked.displayName}」を追加しました。`);
      }
      await reopen();
    }
    return;
  }

  // 曲を選んだ → 並べ替えと取り外し
  const index = chosen.index;
  const song = songs[index];
  if (!song) {
    await reopen();
    return;
  }
  const action = await showButtons(player, {
    body: `「${song.displayName}」（${index + 1} 番目）`,
    buttons: [
      { id: "up", label: "↑ 上へ" },
      { id: "down", label: "↓ 下へ" },
      { id: "remove", label: "§c取り外す" },
      { id: "back", label: "← 戻る" },
    ],
  });
  if (!action || action.id === "back") {
    await reopen();
    return;
  }

  const next = getPlaylistSongIds(dimension.id, location).filter((id) =>
    songs.some((item) => item.id === id)
  );
  if (action.id === "remove") {
    next.splice(index, 1);
    player.sendMessage(`§7「${song.displayName}」を取り外しました。`);
  } else {
    const target = action.id === "up" ? index - 1 : index + 1;
    if (target >= 0 && target < next.length) {
      const [moved] = next.splice(index, 1);
      next.splice(target, 0, moved);
    }
  }
  setPlaylistSongIds(dimension.id, location, next);
  await reopen();
}

/**
 * 予約待ちの曲を編集する（取り除く・全部消す）。
 *
 * プレイリストの編集画面と違って**並べ替えは出さない**。予約は「頼んだ順に
 * 流れる」もので、あとから割り込ませたい要求は少ない上、割り込みたいなら
 * 一旦取り除いて新しく予約し直せば足りる（画面をこれ以上増やさない）。
 */
async function openQueueMenu(player, dimension, location, catalog, openRoot) {
  const ids = getQueueSongIds(dimension.id, location);
  const songs = resolvePlaylist(catalog, ids);
  const missing = ids.length - songs.length;

  const buttons = songs.map((song, index) => ({
    id: "song",
    song,
    label: `${index + 1}. ${song.displayName}`,
  }));
  if (songs.length > 0) {
    buttons.push({ id: "clear", label: "§c全部消す" });
  }
  buttons.push({ id: "back", label: "← 戻る" });

  const body =
    songs.length === 0
      ? "予約されている曲はありません。"
      : `上から順に流します（${songs.length}/${MAX_QUEUE_LENGTH} 曲）。\n§7曲を選ぶと取り除けます。` +
        (missing > 0
          ? `\n§c※ ${missing} 曲が今のパックに見つからないので外れています。`
          : "");

  const chosen = await showButtons(player, { body, buttons });
  if (!chosen) return;
  if (chosen.id === "back") {
    if (openRoot) await openRoot();
    return;
  }

  const reopen = () => openQueueMenu(player, dimension, location, catalog, openRoot);

  if (chosen.id === "clear") {
    setQueueSongIds(dimension.id, location, []);
    player.sendMessage("§7予約待ちの曲を全部消しました。");
    await reopen();
    return;
  }

  removeQueuedSong(dimension.id, location, chosen.song.id);
  player.sendMessage(`§7「${chosen.song.displayName}」の予約を取り消しました。`);
  await reopen();
}

/** プレイリストへ入れる曲を 1 つ選ばせる。カテゴリを跨げる。 */
async function pickSongForPlaylist(player, catalog, openRoot) {
  const categories = catalog.categories.filter((category) => category.songs.length > 0);
  if (categories.length === 0) {
    player.sendMessage("§c曲が 1 つもありません。");
    return undefined;
  }
  const chosenCategory = await showButtons(player, {
    body: "追加する曲のカテゴリを選んでください。",
    buttons: [
      ...categories.map((category, index) => ({
        id: "category",
        index,
        label: `${category.displayName} §7(${category.songs.length})`,
      })),
      { id: "back", label: "← 戻る" },
    ],
  });
  if (!chosenCategory || chosenCategory.id === "back") {
    if (chosenCategory && openRoot) await openRoot();
    return undefined;
  }

  const category = categories[chosenCategory.index];
  const chosenSong = await showButtons(player, {
    body: `${category.displayName} から選んでください。`,
    buttons: [
      ...category.songs.map((song, index) => ({ id: "song", index, label: song.displayName })),
      { id: "back", label: "← 戻る" },
    ],
  });
  if (!chosenSong || chosenSong.id === "back") return undefined;
  return category.songs[chosenSong.index];
}

/**
 * 音量などの設定（仕様書 6-6 の却下案を、実運用の要望で入れ直したもの）。
 *
 * ジュークボックス型の音量はブロックごと、個人BGM型の音量と再生方式は
 * プレイヤーごとに保存する（settings.js の説明を参照）。
 *
 * ブロックのメニューからもリモコンからも開くので、対象のブロックと
 * 「← 戻る」の帰り先は引数で受け取る。`location` が無い場合
 * （リモコンが未リンク）はジュークボックスの音量の行を出さない。
 */
export async function openSettings(player, { dimension, location, catalog, openRoot } = {}) {
  const hasJukebox = Boolean(dimension && location);
  const jukeboxVolume = hasJukebox ? getJukeboxVolume(dimension.id, location) : 1;
  const soloVolume = getSoloVolume(player);
  const usePlaysound = getSoloMode(player) === SOLO_MODE_PLAYSOUND;

  const jukeboxName = hasJukebox ? getJukeboxName(dimension.id, location) : undefined;
  const jukeboxLoop = hasJukebox ? getJukeboxLoopMode(dimension.id, location) : undefined;
  const radius = hasJukebox ? getJukeboxRadius(dimension.id, location) : undefined;
  const playlist = hasJukebox ? getPlaylistMode(dimension.id, location) : undefined;
  const redstone = hasJukebox ? getRedstoneEnabled(dimension.id, location) : false;
  const redstoneFinish = hasJukebox ? getRedstoneFinishEnabled(dimension.id, location) : false;
  const voting = hasJukebox ? getVotingEnabled(dimension.id, location) : false;
  const soloLoop = getSoloLoopMode(player);

  const buttons = [];
  if (hasJukebox) {
    buttons.push({
      id: "rename",
      label: `名前: ${jukeboxName ? jukeboxName : "§7未設定"}`,
    });
    buttons.push({ id: "jukebox_loop", label: `ループ: ${loopModeLabel(jukeboxLoop)}` });
    buttons.push({ id: "playlist", label: `連続再生: ${playlistModeLabel(playlist)}` });
    buttons.push({
      id: "playlist_edit",
      label: `プレイリストを編集 §7(${getPlaylistSongIds(dimension.id, location).length} 曲)`,
    });
    const queueLength = getQueueSongIds(dimension.id, location).length;
    if (queueLength > 0) {
      buttons.push({ id: "queue_edit", label: `予約待ちの曲を編集 §7(${queueLength} 曲)` });
    }
    buttons.push({ id: "radius", label: `聞こえる範囲: ${radius} ブロック` });
    buttons.push({
      id: "jukebox_volume",
      label: `ジュークボックスの音量: ${volumeLabel(jukeboxVolume)}`,
    });
    buttons.push({
      id: "redstone",
      label: `レッドストーンで操作: ${redstone ? "する" : "§7しない"}`,
    });
    buttons.push({
      id: "redstone_finish",
      label: `信号が切れても曲を最後まで: ${redstoneFinish ? "する" : "§7しない"}`,
    });
    buttons.push({
      id: "voting",
      label: `投票で次の曲を決める: ${voting ? "する" : "§7しない"}`,
    });
  }
  buttons.push({ id: "solo_loop", label: `個人BGMのループ: ${loopModeLabel(soloLoop)}` });
  buttons.push({ id: "solo_volume", label: `個人BGMの音量: ${volumeLabel(soloVolume)}` });
  buttons.push({
    id: "solo_mode",
    label: `個人BGMの鳴らし方: ${usePlaysound ? "playsound（既定）" : "/music"}`,
  });
  buttons.push({ id: "back", label: "← 戻る" });

  const chosen = await showButtons(player, {
    body:
      "変更したい項目を選んでください。\n" +
      "§7音量とループはこのあと再生する曲（ループは今の曲の切れ目）から反映されます。",
    buttons,
  });
  // 閉じられた場合はそこで終わり。ここでメインメニューを開き直すと、
  // 「閉じる → 開く」を延々と繰り返す輪ができてしまう。
  if (!chosen) return;
  if (chosen.id === "back") {
    if (openRoot) await openRoot();
    return;
  }

  const reopen = () => openSettings(player, { dimension, location, catalog, openRoot });

  if (chosen.id === "rename") {
    const result = await askText(
      player,
      "BGMジュークボックス: 名前",
      `このジュークボックスの名前\n§7現在: ${jukeboxName ? jukeboxName : "未設定"}\n` +
        "§7空のまま決定すると名前を消します。",
      jukeboxName || "例: 酒場のBGM"
    );
    if (!result.supported) {
      player.sendMessage(
        "§c入力欄を開けませんでした。" +
          "§7見ているジュークボックスに /scriptevent bgmjb:name <名前> でも付けられます。"
      );
    } else if (result.value !== undefined) {
      const applied = setJukeboxName(dimension.id, location, result.value);
      player.sendMessage(
        applied ? `§a名前を「${applied}」にしました。` : "§7名前を消しました。"
      );
    }
    await reopen();
    return;
  }

  if (chosen.id === "radius") {
    const value = await askRadius(player, radius);
    if (value !== undefined) {
      const next = setJukeboxRadius(dimension.id, location, value);
      player.sendMessage(
        `§a聞こえる範囲を ${next} ブロックにしました。§7次に再生する曲から反映されます。`
      );
    }
    await reopen();
    return;
  }

  if (chosen.id === "playlist") {
    const next = await askChoice(
      player,
      "連続再生\n§7曲が鳴り終わったときの動き。ループ設定より優先します。",
      PLAYLIST_CHOICES,
      playlist
    );
    if (next !== undefined) {
      setPlaylistMode(dimension.id, location, next);
      player.sendMessage(`§a連続再生を「${playlistModeLabel(next)}」にしました。`);
    }
    await reopen();
    return;
  }

  if (chosen.id === "playlist_edit") {
    await openPlaylistMenu(player, dimension, location, catalog, reopen);
    return;
  }

  if (chosen.id === "queue_edit") {
    await openQueueMenu(player, dimension, location, catalog, reopen);
    return;
  }

  if (chosen.id === "voting") {
    const next = await askChoice(
      player,
      "投票で次の曲を決める\n§7有効にすると、曲を選んでもすぐには鳴らず投票になります。" +
        "\n§7最初の1票から少し待って、一番多い曲を鳴らします。",
      [
        { value: false, label: "しない" },
        { value: true, label: "する" },
      ],
      voting
    );
    if (next !== undefined) {
      setVotingEnabled(dimension.id, location, next);
      player.sendMessage(
        next
          ? "§a投票で次の曲を決めるようにしました。"
          : "§7投票をやめ、選んだ曲がすぐ再生されるようにしました。"
      );
    }
    await reopen();
    return;
  }

  if (chosen.id === "redstone") {
    const next = await askChoice(
      player,
      "レッドストーンで操作\n§7信号が入ると前回の曲を再生し、切れると停止します。",
      [
        { value: false, label: "しない" },
        { value: true, label: "する" },
      ],
      redstone
    );
    if (next !== undefined) {
      setRedstoneEnabled(dimension.id, location, next);
      player.sendMessage(
        next
          ? "§aレッドストーンで操作できるようにしました。"
          : "§7レッドストーンでの操作をやめました。"
      );
    }
    await reopen();
    return;
  }

  if (chosen.id === "redstone_finish") {
    const next = await askChoice(
      player,
      "信号が切れても曲を最後まで\n§7しないと、信号が切れた瞬間に曲が止まります。" +
        "\n§7すると、今鳴っている曲の終わりまで鳴らしてから止まります。",
      [
        { value: false, label: "しない" },
        { value: true, label: "する" },
      ],
      redstoneFinish
    );
    if (next !== undefined) {
      setRedstoneFinishEnabled(dimension.id, location, next);
      player.sendMessage(
        next
          ? "§a信号が切れても曲を最後まで鳴らすようにしました。"
          : "§7信号が切れたら即座に止まるようにしました。"
      );
    }
    await reopen();
    return;
  }

  if (chosen.id === "jukebox_loop" || chosen.id === "solo_loop") {
    const isJukeboxLoop = chosen.id === "jukebox_loop";
    const next = await askChoice(
      player,
      `${isJukeboxLoop ? "このジュークボックス" : "個人BGM"}のループ\n` +
        "§7「曲ごと」は生成ツールで曲ごとに決めた設定に従います。\n" +
        "§7再生中に変えた場合は、今の曲の切れ目から効きます。",
      LOOP_CHOICES,
      isJukeboxLoop ? jukeboxLoop : soloLoop
    );
    if (next !== undefined) {
      if (isJukeboxLoop) setJukeboxLoopMode(dimension.id, location, next);
      else setSoloLoopMode(player, next);
      player.sendMessage(
        `§a${isJukeboxLoop ? "ジュークボックス" : "個人BGM"}のループを` +
          `「${loopModeLabel(next)}」にしました。`
      );
    }
    await reopen();
    return;
  }

  if (chosen.id === "solo_mode") {
    const next = await askChoice(
      player,
      "個人BGMの鳴らし方\n§7鳴らない場合は playsound に戻してください。",
      [
        { value: SOLO_MODE_PLAYSOUND, label: "playsound（既定）" },
        { value: SOLO_MODE_MUSIC, label: "/music" },
      ],
      usePlaysound ? SOLO_MODE_PLAYSOUND : SOLO_MODE_MUSIC
    );
    if (next !== undefined) {
      setSoloMode(player, next);
      player.sendMessage(
        next === SOLO_MODE_PLAYSOUND
          ? "§a個人BGMを playsound 方式（既定）にしました。"
          : "§a個人BGMを /music 方式にしました。鳴らない場合は戻してください。"
      );
    }
    await reopen();
    return;
  }

  const isJukebox = chosen.id === "jukebox_volume";
  const current = isJukebox ? jukeboxVolume : soloVolume;
  const description = isJukebox
    ? "このジュークボックスの音量\n§7聞こえる範囲は 16 ブロックのまま変わりません。"
    : "個人BGMの音量（あなただけに適用されます）";

  const value = await askVolume(
    player,
    "BGMジュークボックス: 音量",
    description,
    current,
    catalog && catalog.volumeStep ? catalog.volumeStep : VOLUME_STEP_PERCENT
  );
  if (value !== undefined) {
    if (isJukebox) {
      setJukeboxVolume(dimension.id, location, value);
      player.sendMessage(
        `§aジュークボックスの音量を ${volumeLabel(value)} にしました。` +
          "§7次に再生する曲から反映されます。"
      );
    } else {
      setSoloVolume(player, value);
      player.sendMessage(`§a個人BGMの音量を ${volumeLabel(value)} にしました。`);
    }
  }
  await reopen();
}

/**
 * 曲を名前で絞り込む。
 *
 * カテゴリを跨いで探す。曲が増えると「どのカテゴリに入れたか」のほうを先に
 * 忘れるので、カテゴリを辿らせる意味が薄い。
 *
 * 大文字小文字は無視する。日本語には効かないが、英字の曲名で
 * 「Battle」と打って「battle」が出ないのは理不尽なので揃えておく。
 *
 * @returns `[{ song, category }]` を最大 limit 件
 */
export function findSongs(catalog, keyword, limit = SEARCH_RESULT_LIMIT) {
  const needle = String(keyword || "").trim().toLowerCase();
  const matches = [];
  if (!needle) return matches;
  for (const category of catalog.categories) {
    for (const song of category.songs) {
      if (!song.displayName.toLowerCase().includes(needle)) continue;
      matches.push({ song, category });
      if (matches.length >= limit) return matches;
    }
  }
  return matches;
}

/** カタログ全体の曲数。検索ボタンを出すかの判定に使う。 */
function totalSongs(catalog) {
  let count = 0;
  for (const category of catalog.categories) count += category.songs.length;
  return count;
}

async function openSearchMenu(player, dimension, location, catalog, mode, openRoot) {
  const asked = await askText(
    player,
    TITLE,
    "曲名の一部を入力してください。",
    "例: 戦闘"
  );
  if (!asked.supported) {
    player.sendMessage("§c入力欄を開けませんでした。カテゴリから選んでください。");
    return;
  }
  if (asked.value === undefined) return; // 閉じた

  const matches = findSongs(catalog, asked.value);
  if (matches.length === 0) {
    player.sendMessage(`§c「${asked.value}」に一致する曲はありません。`);
    await openCategoryMenu(player, dimension, location, catalog, mode, openRoot);
    return;
  }

  const buttons = matches.map((match) => ({
    id: "song",
    match,
    // どのカテゴリの曲かも出す。同じ名前が別カテゴリにあることがある。
    label: `${match.song.displayName}\n§7${match.category.displayName}`,
  }));
  buttons.push({ id: "back", label: "← 戻る" });

  const capped = matches.length >= SEARCH_RESULT_LIMIT;
  const chosen = await showButtons(player, {
    body: capped
      ? `「${asked.value}」: 多すぎるので ${SEARCH_RESULT_LIMIT} 件まで出しています。`
      : `「${asked.value}」: ${matches.length} 件見つかりました。`,
    buttons,
  });
  if (!chosen) return;
  if (chosen.id === "back") {
    await openCategoryMenu(player, dimension, location, catalog, mode, openRoot);
    return;
  }
  // 連続再生の対象は「その曲が入っているカテゴリ」。検索から入った場合も
  // ここを渡しておかないと、鳴り終わったときに次の曲を決められない。
  chooseSong(player, dimension, location, mode, chosen.match.song, chosen.match.category.songs);
}

/**
 * お気に入りから選ぶ。カテゴリを跨いだ横断的な一覧なので、鳴り終わったあとの
 * 連続再生の対象は渡さない（「お気に入り全部」を連続再生させると意図が読めない —
 * カテゴリ順・プレイリストのどちらとも違う第三の並びになってしまう）。
 */
async function openFavoritesMenu(player, dimension, location, catalog, mode, openRoot) {
  const ids = getFavoriteSongIds(player);
  const songs = resolveFavorites(catalog, ids);
  const missing = ids.length - songs.length;

  if (songs.length === 0) {
    player.sendMessage(
      "§7お気に入りはまだありません。§7曲を再生したあと、メインメニューの" +
        "「☆ お気に入りに追加」で登録できます。"
    );
    if (openRoot) await openRoot();
    return;
  }

  const buttons = songs.map((song) => ({ id: "song", song, label: `★ ${song.displayName}` }));
  buttons.push({ id: "back", label: "← 戻る" });

  const chosen = await showButtons(player, {
    body:
      `お気に入り（${songs.length} 曲）` +
      (missing > 0 ? `\n§c※ ${missing} 曲が今のパックに見つからないので外れています。` : ""),
    buttons,
  });
  if (!chosen) return;
  if (chosen.id === "back") {
    if (openRoot) await openRoot();
    return;
  }

  const action = await showButtons(player, {
    body: `「${chosen.song.displayName}」`,
    buttons: [
      { id: "play", label: "▶ 再生" },
      { id: "remove", label: "☆ お気に入りから外す" },
      { id: "back", label: "← 戻る" },
    ],
  });
  if (!action || action.id === "back") {
    await openFavoritesMenu(player, dimension, location, catalog, mode, openRoot);
    return;
  }
  if (action.id === "remove") {
    removeFavorite(player, chosen.song.id);
    player.sendMessage(`§7「${chosen.song.displayName}」をお気に入りから外しました。`);
    await openFavoritesMenu(player, dimension, location, catalog, mode, openRoot);
    return;
  }
  chooseSong(player, dimension, location, mode, chosen.song);
}

async function openCategoryMenu(player, dimension, location, catalog, mode, openRoot) {
  // FR-10 / AC-7: カテゴリが 1 件も無ければメッセージだけ出して曲選択には進まない。
  if (catalog.categories.length === 0) {
    player.sendMessage("§c曲が登録されていません。");
    return;
  }

  const buttons = catalog.categories.map((category) => ({
    id: "category",
    category,
    label: category.displayName,
  }));
  // 曲が少ないうちは出さない。数曲しか無いのに検索ボタンがあるほうが邪魔になる。
  if (totalSongs(catalog) >= SEARCH_MIN_SONGS) {
    buttons.unshift({ id: "search", label: "🔍 曲を名前で探す" });
  }
  if (getFavoriteSongIds(player).length > 0) {
    buttons.unshift({ id: "favorites", label: "★ お気に入りから選ぶ" });
  }
  buttons.push({ id: "back", label: "← 戻る" });

  const modeLabel = mode === MODE_SOLO ? "個人BGM" : "ジュークボックス";
  const chosen = await showButtons(player, {
    body: `${modeLabel}: カテゴリを選んでください。`,
    buttons,
  });
  if (!chosen) return;
  if (chosen.id === "back") {
    if (openRoot) await openRoot();
    return;
  }
  if (chosen.id === "search") {
    await openSearchMenu(player, dimension, location, catalog, mode, openRoot);
    return;
  }
  if (chosen.id === "favorites") {
    await openFavoritesMenu(player, dimension, location, catalog, mode, openRoot);
    return;
  }
  await openSongMenu(player, dimension, location, catalog, mode, chosen.category, openRoot);
}

async function openSongMenu(player, dimension, location, catalog, mode, category, openRoot) {
  const buttons = category.songs.map((song) => ({
    id: "song",
    song,
    label: song.displayName,
  }));
  buttons.push({ id: "back", label: "← 戻る" });

  const chosen = await showButtons(player, {
    body: `${category.displayName}: 曲を選んでください。`,
    buttons,
  });
  if (!chosen) return;
  if (chosen.id === "back") {
    await openCategoryMenu(player, dimension, location, catalog, mode, openRoot);
    return;
  }
  // 連続再生の対象は「この画面で選んだカテゴリ」。ここで渡しておかないと
  // 曲が鳴り終わったときに次の曲を決められない。
  chooseSong(player, dimension, location, mode, chosen.song, category.songs);
}
