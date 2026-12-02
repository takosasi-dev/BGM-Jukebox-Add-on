// ブロック右クリックで開く ActionForm 一式（FR-1〜FR-3、FR-5、FR-9〜FR-12）。
//
// メニュー階層: メインメニュー → カテゴリ選択 → 曲選択
// 「前回の曲」ボタンだけはカテゴリ・曲選択を飛ばして直接再生する（FR-12）。

import { system, world } from "@minecraft/server";
import {
  ActionFormData,
  ModalFormData,
  MessageFormData,
  FormCancelationReason,
} from "@minecraft/server-ui";
import {
  BLOCK_ID,
  MODE_JUKEBOX,
  MODE_SOLO,
  SOLO_MODE_MUSIC,
  SOLO_MODE_PLAYSOUND,
  JUKEBOX_RADIUS,
  MIN_RADIUS,
  MAX_RADIUS,
  RADIUS_STEP,
  RADIUS_CHOICES,
  MAX_PLAYLIST_LENGTH,
  MAX_QUEUE_LENGTH,
  MAX_FAVORITES,
  VOTE_WINDOW_TICKS,
  TICKS_PER_SECOND,
  CONDITION_KEYS,
  CONDITION_RAIN,
  CONDITION_DAY,
  CONDITION_NIGHT,
  CONDITION_COMBAT,
  CONDITION_UNDERGROUND,
  SOLO_CONDITION_KEYS,
  MAX_SONG_GAP_SECONDS,
  SONG_GAP_STEP,
  JINGLE_MIN_RADIUS,
  JINGLE_MAX_RADIUS,
  SELECTOR_PLAY,
  SELECTOR_STOP,
  SELECTOR_NEXT,
  SELECTOR_TRIGGER_OFF,
  SELECTOR_TRIGGER_NEAR,
  SELECTOR_TRIGGER_REDSTONE,
  SELECTOR_TRIGGER_BOTH,
  SELECTOR_MIN_RADIUS,
  SELECTOR_MAX_RADIUS,
  DP_AREA_LINK_PREFIX,
  DP_BROADCAST_LINK_PREFIX,
  DP_SELECTOR_LINK_PREFIX,
  DP_MUTE_LINK_PREFIX,
  MAX_ACTIVE_LIST,
  COPYABLE_JUKEBOX_PREFIXES,
  blockKey,
  parseBlockKey,
} from "./constants.js";
import {
  getJukeboxLastSong,
  getSoloLastSong,
  getSpeakerLink,
  setSpeakerLink,
  getBlockLink,
  setBlockLink,
  listLinkedTo,
  getPlayCounts,
} from "./memory.js";
import {
  requestJukeboxPlay,
  playSolo,
  stopAll,
  stopJukebox,
  stopSolo,
  getActiveSongId,
  skipJukebox,
  listenerCountOf,
  refreshLabel,
  resolveRange,
  listActiveJukeboxes,
  stopAllJukeboxes,
} from "./playback.js";
import {
  clampVolume,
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
  getSensorMode,
  setSensorMode,
  sensorModeLabel,
  SENSOR_CHOICES,
  getConditionSongs,
  setConditionSong,
  getSoloConditionSongs,
  setSoloConditionSong,
  getParticleEnabled,
  setParticleEnabled,
  getPlayerJukeboxVolume,
  setPlayerJukeboxVolume,
  getSongGapSeconds,
  setSongGapSeconds,
  getJukeboxOwner,
  setJukeboxOwner,
  canOperateJukebox,
  getLabelEnabled,
  setLabelEnabled,
  getProgressEnabled,
  setProgressEnabled,
  getJingleSongId,
  setJingleSongId,
  getJingleRadius,
  setJingleRadius,
  getJingleTrigger,
  setJingleTrigger,
  jingleTriggerLabel,
  JINGLE_TRIGGER_CHOICES,
  getSelectorSongId,
  setSelectorSongId,
  getSelectorAction,
  setSelectorAction,
  getSelectorTrigger,
  setSelectorTrigger,
  getSelectorRadius,
  setSelectorRadius,
  getLyricsEnabled,
  setLyricsEnabled,
  getCopySource,
  setCopySource,
  clearCopySource,
  copyJukeboxSettings,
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
  getHistorySongIds,
  isFavorite,
  toggleFavorite,
  removeFavorite,
  resolveFavorites,
} from "./favorites.js";
import { castVote, voteTally, castSkipVote, clearSkipVotes } from "./voting.js";
import { showRange } from "./rangeview.js";

const TITLE = "BGMジュークボックス";
const REMOTE_TITLE = "BGMリモコン";
const SPEAKER_TITLE = "BGMスピーカー";
const AREA_TITLE = "BGMエリア標";
const BROADCAST_TITLE = "BGM拡声器";
const JINGLE_TITLE = "BGMジングル装置";
const SELECTOR_TITLE = "BGM選曲装置";
const MUTE_TITLE = "BGM消音標";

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
 *
 * `playing` は「次の曲へ」を出すかどうか。鳴っていない台に「次の曲へ」は無い。
 * `playCounted` は「よく鳴っている曲」を出すかどうか。一度も鳴っていないワールドでは
 * 中身が空の画面しか開けないので、1 曲でも数えてから出す。
 *
 * `activeCount` は今このワールドで鳴っている台の数（ボタンに出す数）。
 * 出すかどうかは `activeElsewhere`（**この台以外に鳴っている台があるか**）で決める。
 * 一覧は「ほかの台」を探すための画面なので、鳴っているのが目の前のこの台 1 台だけなら
 * 出さない（一覧に出るのもこの台だけ・「全部止める」もすぐ上の「停止」と同じになる）。
 * **「2 台以上」で判定してはいけない** — 目の前の台が鳴っていないときに、
 * 遠くで鳴りっぱなしの 1 台を探せなくなる。それがこの一覧の主目的なので本末転倒になる。
 * （リモコンはワールド全体の道具なので 1 台でも出す。`buildRemoteMenuButtons` を参照）
 * `copy` は設定の写しの行。`{ canRemember, source }`。`source`（写し元の名前か座標）が
 * あるときだけ「貼る」を出す — **何を貼るのかがボタンに出ていない状態で押させない。**
 * 「覚える」は `canRemember`（写せる設定を 1 つでも持っている台）のときだけ出す。
 * 全部既定値の台を覚えて貼っても、貼り先の設定が既定値に戻るだけで写した実感が無い。
 */
export function buildMainMenuButtons({
  jukeboxLastSong,
  soloLastSong,
  jukeboxFavorited = false,
  soloFavorited = false,
  queue,
  playing = false,
  playCounted = false,
  activeCount = 0,
  activeElsewhere = false,
  copy,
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
        `前回の曲をもう一度再生: ${jukeboxLastSong.displayName}` +
        (both ? " §7[ジュークボックス]" : ""),
    });
    buttons.push({
      id: "fav_jukebox",
      songId: jukeboxLastSong.id,
      label: jukeboxFavorited
        ? `お気に入りから外す: ${jukeboxLastSong.displayName}`
        : `お気に入りに追加: ${jukeboxLastSong.displayName}`,
    });
  }
  if (soloLastSong) {
    buttons.push({
      id: "again_solo",
      songId: soloLastSong.id,
      label:
        `前回の曲をもう一度再生: ${soloLastSong.displayName}` +
        (both ? " §7[個人BGM]" : ""),
    });
    buttons.push({
      id: "fav_solo",
      songId: soloLastSong.id,
      label: soloFavorited
        ? `お気に入りから外す: ${soloLastSong.displayName}`
        : `お気に入りに追加: ${soloLastSong.displayName}`,
    });
  }

  if (queue && queue.visible) {
    buttons.push({
      id: "queue",
      label: `＋ 次に流す曲を予約 §7(${queue.length}/${MAX_QUEUE_LENGTH})`,
    });
  }
  if (playing) {
    buttons.push({ id: "skip", label: "次の曲へ" });
  }
  if (playCounted) {
    buttons.push({ id: "playcounts", label: "よく鳴っている曲" });
  }
  if (activeElsewhere) {
    buttons.push({ id: "active_list", label: `鳴っている台 §7(${activeCount} 台)` });
  }
  if (copy) {
    if (copy.canRemember) {
      buttons.push({ id: "copy_remember", label: "この台の設定を覚える" });
    }
    if (copy.source) {
      buttons.push({ id: "copy_paste", label: `覚えた設定を貼る: ${copy.source}` });
    }
  }

  buttons.push({ id: "settings", label: "音量などの設定" });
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
  player.onScreenDisplay.setActionBar(`再生中: ${song.displayName}`);
}

/**
 * ジュークボックスの呼び名。名前が付いていればそれ、無ければ座標。
 * リモコンのメニュー・ロア・チャットの文言はすべてこれを通す。
 */
export function jukeboxLabel(dimensionId, location) {
  return getJukeboxName(dimensionId, location) || formatLinkLabel(dimensionId, location);
}

// --- 「はい／やめる」の確認 ---------------------------------------------------------

/**
 * 取り消せない操作の前に挟む確認。
 *
 * `MessageFormData` はボタンが 2 つ固定で、`selection` は button1 が 0。
 * **開けない環境では undefined を返し、呼び出し側は何もしない** — 確認が出ない
 * ことを「はい」と読み替えると、他人の曲を全部止めてしまう。
 *
 * @returns {boolean|undefined} true なら実行してよい
 */
async function askConfirm(player, title, body, yesLabel) {
  let form;
  try {
    form = new MessageFormData().title(title).body(body).button1(yesLabel).button2("やめる");
  } catch (err) {
    console.warn(`[bgmjb] 確認の画面を組み立てられません: ${err}`);
    return undefined;
  }
  const response = await showForm(player, form);
  if (!response || response === FORM_FAILED || response.canceled) return undefined;
  return response.selection === 0;
}

// --- 聞こえる範囲を枠で見せる -------------------------------------------------------

/**
 * その台の鳴る範囲を枠で見せる。**範囲を触った直後にだけ呼ぶ。**
 *
 * 毎回出すと、範囲を触っていない人にも枠が出る。球なのか箱なのかは
 * エリア標・拡声器の有無で決まるので、半径ではなく `resolveRange` を通す。
 */
function showRangeFor(dimensionId, location) {
  let dimension;
  try {
    dimension = world.getDimension(dimensionId);
  } catch (err) {
    return;
  }
  if (!dimension) return;
  try {
    showRange(dimension, location, resolveRange(dimension, location));
  } catch (err) {
    // 枠は演出。出せないことで設定が入らなくなってはいけない。
    console.warn(`[bgmjb] 範囲の枠を出せません: ${err}`);
  }
}

// --- 台の設定を別の台へ写す ---------------------------------------------------------

/**
 * 覚えている写し元の呼び名。覚えていなければ undefined。
 *
 * 記録が読めない形だったときも undefined を返して覚えを消す。読めない文字列を
 * 抱えたままだと「貼る」を押しても毎回失敗する台がボタンに残り続ける。
 */
function copySourceLabel(player) {
  const key = getCopySource(player);
  if (!key) return undefined;
  const parsed = parseBlockKey(key);
  if (!parsed) {
    clearCopySource(player);
    return undefined;
  }
  return jukeboxLabel(parsed.dimensionId, parsed.location);
}

/**
 * 写せる設定を 1 つでも持っているか。
 *
 * 全部既定値の台を「覚える」→「貼る」と、貼り先の設定が既定値に戻るだけで
 * 何を写したのかが分からない。持っていない台では「覚える」自体を出さない。
 */
function hasCopyableSettings(dimensionId, location) {
  const key = blockKey(dimensionId, location);
  for (const prefix of COPYABLE_JUKEBOX_PREFIXES) {
    if (world.getDynamicProperty(prefix + key) !== undefined) return true;
  }
  return false;
}

/** 写らないものの一覧。押した人にその場で伝える（constants.js の一覧が正本）。 */
const COPY_EXCLUDED_NOTE = "§7名前・持ち主（ロック）・予約待ち・前回の曲は写りません。";

function rememberJukeboxSettings(player, dimensionId, location) {
  setCopySource(player, blockKey(dimensionId, location));
  player.sendMessage(
    `§aこの台の設定を覚えました: §f${jukeboxLabel(dimensionId, location)}\n` +
      "§7ほかの台のメニューから「覚えた設定を貼る」で写せます。\n" +
      COPY_EXCLUDED_NOTE
  );
}

/**
 * 覚えた設定を貼る。**貼る前に確認を挟む。**
 *
 * 写し元が壊されている場合は貼らずに覚えを消す（座標だけ残しておくと、
 * 何も無い場所の設定＝全部既定値を写して、貼り先の設定が黙って消える）。
 */
async function pasteJukeboxSettings(player, dimension, location) {
  const key = getCopySource(player);
  const parsed = key ? parseBlockKey(key) : undefined;
  if (!parsed) {
    clearCopySource(player);
    player.sendMessage("§c覚えた台が見つかりません。§7もう一度「覚える」から始めてください。");
    return;
  }

  // 「遠くて読み込まれていない」と「壊された」は分けて伝える（リモコンと同じ言い分け）。
  const source = resolveLinkedJukebox(parsed);
  if (!source.block) {
    if (source.dimension) clearCopySource(player);
    player.sendMessage(`§c覚えた台が見つかりません。§7${source.error}`);
    return;
  }

  const targetKey = blockKey(dimension.id, location);
  if (targetKey === key) {
    player.sendMessage("§e覚えた台と同じ台です。写すものがありません。");
    return;
  }

  const ok = await askConfirm(
    player,
    TITLE,
    `§f${jukeboxLabel(parsed.dimensionId, parsed.location)}§r の設定を\n` +
      `§f${jukeboxLabel(dimension.id, location)}§r へ写します。\n` +
      `${COPY_EXCLUDED_NOTE}\n` +
      "§7貼り先の今の設定は写し元のものに置き換わります。",
    "貼る"
  );
  if (ok !== true) return;

  // ロックは貼る直前にもう一度見る（確認を出しているあいだに掛かることがある）。
  if (!canOperateJukebox(dimension.id, location, player)) {
    const owner = getJukeboxOwner(dimension.id, location);
    player.sendMessage(
      `§cこの台は §f${owner ? owner.name : "他の人"}§c がロックしています。写せません。`
    );
    return;
  }

  const changed = copyJukeboxSettings(key, targetKey);
  if (changed === 0) {
    player.sendMessage("§7同じ設定でした。変わった項目はありません。");
    return;
  }
  player.sendMessage(
    `§a${changed} 項目を写しました。§7音量・ループは次に再生する曲から反映されます。`
  );
  // 「聞こえる範囲」も写っているので、新しい範囲をその場で見せる。
  showRangeFor(dimension.id, location);
}

// --- 鳴っている台の一覧 -------------------------------------------------------------

/** 今鳴っている台の数。ボタンに出す数と、リモコン側の判定に使う。 */
function activeJukeboxCount() {
  try {
    return listActiveJukeboxes().length;
  } catch (err) {
    // 一覧が引けないだけ。入口が出ないほうがましで、メニューが開かないのは困る。
    return 0;
  }
}

/**
 * **この台以外に**鳴っている台があるか。台のメニューに一覧の入口を出すかの判定。
 *
 * 数で見ると、目の前の台が鳴っていないときに遠くの 1 台を探せなくなる
 * （一覧はまさにそれを探すための画面）。逆に「鳴っているのはこの台だけ」のときは
 * 一覧に出るのもこの台だけなので出さない。
 */
function hasActiveElsewhere(dimensionId, location) {
  try {
    const self = blockKey(dimensionId, location);
    return listActiveJukeboxes().some((entry) => entry.key !== self);
  } catch (err) {
    return false;
  }
}

/**
 * 鳴っている台の一覧。押した台を止められる。
 *
 * 台のメニューからもリモコンからも開くので、帰り先は引数で受け取る。
 * 自分からの距離を出すのは、同じ名前の台が並んだときに「どれが近いか」でしか
 * 見分けが付かないため。**ディメンションが違う台は距離を出さない**
 * （座標の差を距離として出すと、まったく別の場所を近いと言うことになる）。
 */
export async function openActiveListMenu(player, catalog, openRoot) {
  let entries;
  try {
    entries = listActiveJukeboxes();
  } catch (err) {
    console.warn(`[bgmjb] 鳴っている台の一覧を作れません: ${err}`);
    player.sendMessage("§c鳴っている台の一覧を作れませんでした。");
    return;
  }

  if (entries.length === 0) {
    await showButtons(player, {
      body: "今どの台も鳴っていません。",
      buttons: [{ id: "back", label: "戻る" }],
    });
    if (openRoot) await openRoot();
    return;
  }

  const shown = entries.slice(0, MAX_ACTIVE_LIST);
  const buttons = shown.map((entry) => ({
    id: "stop_one",
    entry,
    label:
      // カタログから引けない曲 id は「消えた曲」なので、id をそのまま出して
      // どの台のことかだけは分かるようにする（黙って空行にすると押せなくなる）。
      `${songNameOf(catalog, entry.songId)}\n` +
      `§7${jukeboxLabel(entry.dimensionId, entry.location)} / ` +
      `${describeDistance(player, entry)}`,
  }));
  buttons.push({ id: "stop_all", label: `全部止める §7(${entries.length} 台)` });
  buttons.push({ id: "back", label: "戻る" });

  const chosen = await showButtons(player, {
    body:
      `鳴っている台: ${entries.length} 台\n` +
      (entries.length > shown.length
        ? `§7ここに出せるのは ${MAX_ACTIVE_LIST} 台までです。\n`
        : "") +
      "§7押すとその台を止めます。",
    buttons,
  });
  if (!chosen || chosen.id === "back") {
    if (openRoot) await openRoot();
    return;
  }

  if (chosen.id === "stop_one") {
    const entry = chosen.entry;
    if (!canOperateJukebox(entry.dimensionId, entry.location, player)) {
      const owner = getJukeboxOwner(entry.dimensionId, entry.location);
      player.sendMessage(
        `§cこの台は §f${owner ? owner.name : "他の人"}§c がロックしています。止められません。`
      );
    } else {
      let dimension;
      try {
        dimension = world.getDimension(entry.dimensionId);
      } catch (err) {
        dimension = undefined;
      }
      if (!dimension) {
        player.sendMessage("§cその台のディメンションが見つかりません。");
      } else {
        stopJukebox(dimension, entry.location);
        player.sendMessage(
          `§7止めました: §f${jukeboxLabel(entry.dimensionId, entry.location)}`
        );
      }
    }
    await openActiveListMenu(player, catalog, openRoot);
    return;
  }

  // マルチでは他人が聴いている曲まで止まる。確認を挟む。
  const ok = await askConfirm(
    player,
    TITLE,
    `鳴っている ${entries.length} 台を全部止めます。\n` +
      "§e他の人が聴いている曲も止まります。",
    "全部止める"
  );
  if (ok !== true) {
    await openActiveListMenu(player, catalog, openRoot);
    return;
  }
  const stopped = stopAllJukeboxes();
  player.sendMessage(`§7${stopped} 台を止めました。`);
  if (openRoot) await openRoot();
}

/** 一覧の 1 行に出す曲名。カタログから消えた曲は id をそのまま出す。 */
function songNameOf(catalog, songId) {
  const song = catalog ? resolveSong(catalog, songId) : undefined;
  if (song) return song.displayName;
  if (songId) return `§7${songId}（この曲は見つかりません）`;
  return "§7曲が分かりません";
}

/** 一覧の 1 行に出す距離。ディメンションが違えばその旨。 */
function describeDistance(player, entry) {
  const here = player.dimension;
  if (!here || here.id !== entry.dimensionId) return "§7別のディメンション";
  if (!player.location) return "§7距離は分かりません";
  const distance = Math.round(
    Math.sqrt(
      Math.pow(entry.location.x + 0.5 - player.location.x, 2) +
        Math.pow(entry.location.y - player.location.y, 2) +
        Math.pow(entry.location.z + 0.5 - player.location.z, 2)
    )
  );
  return `${distance} ブロック先`;
}

/** 音量 0% で鳴らそうとしたときの案内。黙って無音だと壊れて見える。 */
function warnMuted(player, isSolo) {
  player.sendMessage(
    `§e${isSolo ? "個人BGM" : "このジュークボックス"}の音量が 0% なので鳴らしません。` +
      "§7設定から音量を上げてください。"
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
    playing: isPlaying,
    playCounted: hasPlayCounts(),
    activeCount: activeJukeboxCount(),
    activeElsewhere: hasActiveElsewhere(dimension.id, location),
    // 「貼る」は覚えているときだけ、写し元の呼び名を添えて出す。
    copy: {
      canRemember: hasCopyableSettings(dimension.id, location),
      source: copySourceLabel(player),
    },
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
    case "skip":
      // 結果は必ずチャットへ出す（黙って閉じると押せたのかどうか分からない）。
      handleSkip(player, dimension, location, catalog);
      return;
    case "playcounts":
      await openPlayCountMenu(player, catalog, openRoot);
      return;
    case "active_list":
      await openActiveListMenu(player, catalog, openRoot);
      return;
    case "copy_remember":
      rememberJukeboxSettings(player, dimension.id, location);
      return;
    case "copy_paste":
      // ロックされた台へは写さない（メニューと同じ判定。貼る直前にもう一度見る）。
      if (!canOperateJukebox(dimension.id, location, player)) {
        const owner = getJukeboxOwner(dimension.id, location);
        player.sendMessage(
          `§cこの台は §f${owner ? owner.name : "他の人"}§c がロックしています。写せません。`
        );
        return;
      }
      await pasteJukeboxSettings(player, dimension, location);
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
    result.favorited ? "§aお気に入りに追加しました。" : "§7お気に入りから外しました。"
  );
}

// --- 次の曲へ --------------------------------------------------------------

/**
 * 1 曲飛ばす。**投票が有効な台では過半数が押すまで飛ばさない。**
 *
 * 曲選びの投票（`castVote`）とは別の帳簿を使う。あちらは「何を鳴らすか」を
 * 締め切り付きで決めるもので、こちらは「今の曲をやめるか」を締め切り無しで数える。
 *
 * **どの道を通っても必ずチャットに結果を出す。** 押しても何も起きないように見える
 * のが一番困る（票が入ったのか、次が無かったのか、台が止まっていたのかが分からない）。
 */
function handleSkip(player, dimension, location, catalog) {
  const songId = getActiveSongId(dimension.id, location);
  if (!songId) {
    player.sendMessage("§7この台は今なにも鳴っていません。");
    return;
  }

  if (getVotingEnabled(dimension.id, location)) {
    const vote = castSkipVote(
      dimension.id,
      location,
      player,
      songId,
      listenerCountOf(dimension.id, location)
    );
    if (!vote.passed) {
      player.sendMessage(
        `§a「次の曲へ」に 1 票入れました（${vote.have}/${vote.need} 人）。\n` +
          `§7あと ${Math.max(0, vote.need - vote.have)} 人で次の曲へ進みます。`
      );
      return;
    }
    const result = skipJukebox(dimension, location);
    // 実際に飛ばせたときだけ票を捨てる（飛ばせていないのに捨てると数え直しになる）。
    if (result.skipped) clearSkipVotes(dimension.id, location);
    reportSkip(player, result, catalog, true);
    return;
  }

  reportSkip(player, skipJukebox(dimension, location), catalog, false);
}

function reportSkip(player, result, catalog, byVote) {
  if (!result.skipped) {
    player.sendMessage("§7この台は今なにも鳴っていません。");
    return;
  }
  const prefix = byVote ? "§a投票が通りました。" : "";
  if (result.stopped) {
    // 「次が無い」を黙って止めると壊れて見える。どうすれば進むのかまで出す。
    player.sendMessage(
      `${prefix}§7次の曲がありません。再生を止めました。\n` +
        "§7設定の「連続再生」を設定するか、プレイリスト・予約に曲を入れておくと、" +
        "次の曲へ進めるようになります。"
    );
    return;
  }
  const song = catalog ? catalog.songsById.get(result.songId) : undefined;
  const name = song ? song.displayName : result.songId;
  player.sendMessage(
    `${prefix}§a次の曲へ進みました: 「${name}」` +
      (result.gap ? `\n§7${result.gap} 秒の間を空けてから鳴ります。` : "")
  );
}

// --- よく鳴っている曲 --------------------------------------------------------

/** 「よく鳴っている曲」に出す件数。 */
const PLAY_COUNT_TOP = 10;

/** 1 曲でも数えているか。数えていないうちはメインメニューに入口を出さない。 */
function hasPlayCounts() {
  try {
    return getPlayCounts().size > 0;
  } catch (err) {
    return false;
  }
}

/**
 * 再生回数の一覧。多い順に 10 件と、一度も鳴っていない曲の数。
 *
 * **並べるだけで、ここから再生はさせない。** 「よく鳴っている曲」は今の台とは
 * 無関係にワールド全体を数えたもので、どの台・どのモードで鳴らすのかがこの画面では
 * 決まらない（再生したいならメインメニューの選曲を通る）。
 */
export async function openPlayCountMenu(player, catalog, openRoot) {
  const counts = getPlayCounts();
  const ranked = [...counts.entries()]
    .sort((a, b) => b[1] - a[1])
    .slice(0, PLAY_COUNT_TOP)
    .map(([songId, count], index) => {
      const song = catalog ? catalog.songsById.get(songId) : undefined;
      // 消えた曲も数は残る。「今のパックには無い」と分かる形で出す。
      const name = song ? song.displayName : `${songId} §7(この曲は見つかりません)`;
      return `§f${index + 1}. ${name} §7— ${count} 回`;
    });

  let never = 0;
  if (catalog) {
    for (const category of catalog.categories) {
      for (const song of category.songs) {
        if (!counts.has(song.id)) never += 1;
      }
    }
  }

  const body =
    (ranked.length === 0
      ? "まだ 1 曲も鳴っていません。"
      : `よく鳴っている曲（多い順）\n${ranked.join("\n")}`) +
    (never > 0 ? `\n\n§7一度も鳴っていない曲が ${never} 曲あります。` : "");

  const chosen = await showButtons(player, {
    body,
    buttons: [{ id: "back", label: "戻る" }],
  });
  if (chosen && chosen.id === "back" && openRoot) await openRoot();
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
  buttons.push({ id: "back", label: "戻る" });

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
  songButtons.push({ id: "back", label: "戻る" });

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
  locked = false,
  activeCount = 0,
}) {
  const buttons = [];
  // **ロックされた台の行は出さない。** ブロックを右クリックする経路だけ塞いでも、
  // 登録済みのリモコンから触れてしまってはロックの意味が無い。
  // 「リンクを解除」は残す（自分のリモコンを自由にできなくなるのは筋が違う）。
  if (link && !locked) {
    buttons.push({ id: "play_jukebox", label: "ジュークボックスで再生" });
    buttons.push({ id: "stop_jukebox", label: "ジュークボックスを停止" });
    if (jukeboxLastSong) {
      buttons.push({
        id: "again_jukebox",
        songId: jukeboxLastSong.id,
        label: `前回の曲: ${jukeboxLastSong.displayName} §7[ジュークボックス]`,
      });
      buttons.push({
        id: "fav_jukebox",
        songId: jukeboxLastSong.id,
        label: jukeboxFavorited
          ? `お気に入りから外す: ${jukeboxLastSong.displayName}`
          : `お気に入りに追加: ${jukeboxLastSong.displayName}`,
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
      buttons.push({ id: "switch", label: `操作する台を選ぶ （${linkCount} 台）` });
    }
  }
  buttons.push({ id: "play_solo", label: "個人BGMを再生" });
  buttons.push({ id: "stop_solo", label: "個人BGMを停止" });
  if (soloLastSong) {
    buttons.push({
      id: "again_solo",
      songId: soloLastSong.id,
      label: `前回の曲: ${soloLastSong.displayName} §7[個人BGM]`,
    });
    buttons.push({
      id: "fav_solo",
      songId: soloLastSong.id,
      label: soloFavorited
        ? `お気に入りから外す: ${soloLastSong.displayName}`
        : `お気に入りに追加: ${soloLastSong.displayName}`,
    });
  }
  // 「鳴っている台」はリンク先に関係ないワールド全体の話なので、
  // ロックにも未リンクにも左右されない位置に置く。
  if (activeCount > 0) {
    buttons.push({ id: "active_list", label: `鳴っている台 §7(${activeCount} 台)` });
  }
  buttons.push({ id: "settings", label: "音量などの設定" });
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
  const locked = Boolean(link) && !canOperateJukebox(link.dimensionId, link.location, player);
  const buttons = buildRemoteMenuButtons({
    link,
    locked,
    jukeboxLastSong,
    soloLastSong,
    linkCount: links.length,
    jukeboxFavorited: jukeboxLastSong ? isFavorite(player, jukeboxLastSong.id) : false,
    soloFavorited: soloLastSong ? isFavorite(player, soloLastSong.id) : false,
    queue: linkedActive
      ? { visible: true, length: getQueueSongIds(link.dimensionId, link.location).length }
      : undefined,
    activeCount: activeJukeboxCount(),
  });

  let body;
  if (link) {
    const label = jukeboxLabel(link.dimensionId, link.location);
    const named = Boolean(getJukeboxName(link.dimensionId, link.location));
    // 名前が付いていれば名前を主役にして座標は補足に回す。無ければ従来どおり座標だけ。
    body = named
      ? `リンク先: §f${label}\n§7${formatLinkLabel(link.dimensionId, link.location)}`
      : `リンク先: §f${label}`;
    if (locked) {
      // 黙って行が消えると、壊れたのかロックなのかが区別できない。
      const owner = getJukeboxOwner(link.dimensionId, link.location);
      body += `\n§cこの台は §f${owner ? owner.name : "他の人"}§c がロックしています。`;
    }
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
      // ロックされた台は「未登録のリモコン」と同じ扱いにする。台に紐づく行が
      // 出なくなるだけで、自分の設定（個人BGMの音量など）はそのまま触れる。
      const target = link && !locked ? resolveLinkedJukebox(link) : undefined;
      await openSettings(player, {
        dimension: target ? target.dimension : undefined,
        location: target ? link.location : undefined,
        catalog,
        openRoot,
      });
      return;
    }
    case "active_list":
      await openActiveListMenu(player, catalog, openRoot);
      return;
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
      `${index === 0 ? "§a> " : ""}${jukeboxLabel(entry.dimensionId, entry.location)}` +
      `\n§7${formatLinkLabel(entry.dimensionId, entry.location)}`,
  }));
  buttons.push({ id: "back", label: "戻る" });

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
  choices.push({ id: "back", label: "戻る" });
  const picked = await showButtons(player, { body: description, buttons: choices });
  return picked && picked.id === "radius" ? picked.value : undefined;
}

/** スライダーが使えない環境向けの「曲間の間」の代表値（秒）。 */
export const SONG_GAP_CHOICES = [0, 1, 2, 3, 5, 10, MAX_SONG_GAP_SECONDS];

/** 曲と曲のあいだ（秒）。スライダーが駄目なら代表値のボタン選択に落とす。 */
async function askSongGap(player, current) {
  const description =
    "曲と曲のあいだに空ける時間\n" +
    "§70 秒だと切れ目なく次の曲へ移ります。流しっぱなしにすると曲が詰まって聞こえるときに。";
  const viaSlider = await askNumberWithSlider(
    player,
    "BGMジュークボックス: 曲間の間",
    `${description}\n間 (秒)`,
    { min: 0, max: MAX_SONG_GAP_SECONDS, step: SONG_GAP_STEP, value: current }
  );
  if (viaSlider.supported) return viaSlider.value;

  const choices = SONG_GAP_CHOICES.map((value) => ({
    id: "gap",
    value,
    label: `${value} 秒${value === current ? "  §7(現在)" : ""}`,
  }));
  choices.push({ id: "back", label: "戻る" });
  const picked = await showButtons(player, { body: description, buttons: choices });
  return picked && picked.id === "gap" ? picked.value : undefined;
}

/** ジングル装置の鳴る範囲（ブロック）。作法は `askRadius` と同じ。 */
/**
 * 単体で置くブロック（ジングル装置・選曲装置）の範囲を聞く。
 *
 * つまみが使えない版のためのボタン一覧への退避も同じ形で要る。題と説明だけを
 * 差し替えて共用する（別々に書くと、片方だけ直したときに食い違う）。
 */
async function askBlockRadius(player, title, description, { min, max, current }) {
  const viaSlider = await askNumberWithSlider(
    player,
    `${title}: 鳴る範囲`,
    `${description}\n範囲 (ブロック)`,
    { min, max, step: 1, value: current }
  );
  if (viaSlider.supported) return viaSlider.value;

  const choices = [1, 2, 4, 8, 16, max].map((value) => ({
    id: "radius",
    value,
    label: `${value} ブロック${value === current ? "  §7(現在)" : ""}`,
  }));
  choices.push({ id: "back", label: "戻る" });
  const picked = await showButtons(player, {
    title,
    body: description,
    buttons: choices,
  });
  return picked && picked.id === "radius" ? picked.value : undefined;
}

async function askJingleRadius(player, current) {
  return askBlockRadius(
    player,
    JINGLE_TITLE,
    "このジングル装置が聞こえる範囲\n" +
      "§7「人が入ったら」で発火する範囲でもあります（鳴る範囲と揃えています）。",
    { min: JINGLE_MIN_RADIUS, max: JINGLE_MAX_RADIUS, current }
  );
}

/** 選曲装置が人を見る範囲。音は繋ぎ先の台から鳴るので「聞こえる範囲」ではない。 */
async function askSelectorRadius(player, current) {
  return askBlockRadius(
    player,
    SELECTOR_TITLE,
    "この選曲装置が人を見る範囲\n" +
      "§7発火を「人が入ったら」にしたときだけ効きます。",
    { min: SELECTOR_MIN_RADIUS, max: SELECTOR_MAX_RADIUS, current }
  );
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
    label: `${choice.value === current ? "§a> " : ""}${choice.label}`,
  }));
  buttons.push({ id: "back", label: "戻る" });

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
  choices.push({ id: "back", label: "戻る" });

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
  buttons.push({ id: "back", label: "戻る" });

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
      { id: "up", label: "上へ" },
      { id: "down", label: "下へ" },
      { id: "remove", label: "§c取り外す" },
      { id: "back", label: "戻る" },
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
  buttons.push({ id: "back", label: "戻る" });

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
      { id: "back", label: "戻る" },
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
      { id: "back", label: "戻る" },
    ],
  });
  if (!chosenSong || chosenSong.id === "back") return undefined;
  return category.songs[chosenSong.index];
}

// --- 見た目（ブロック状態） ------------------------------------------------------
//
// 見た目だけは動的プロパティではなく**ブロック状態**に持たせている。
// ブロックを壊せば状態も一緒に消えるので、孤立した記録の掃除がいらない
// （`JUKEBOX_BLOCK_KEY_PREFIXES` に足す必要も無い）。
//
// 変える手段をクラフトではなく設定にしたのは、置いたあとに現地で変えたいため。
// 色違いを 4 種類クラフトさせると、置き直しと設定のやり直しが要る。

/** ブロック状態の名前。ブロック JSON 側の綴りと揃えること。 */
const STYLE_STATE = "bgmjb:style";

/** 添字がそのままブロック状態の値。0 が既定（今までのテクスチャ）。 */
export const STYLE_LABELS = ["木製（既定）", "黒", "白", "真鍮"];

export const STYLE_CHOICES = STYLE_LABELS.map((label, value) => ({ value, label }));

/**
 * 今の見た目。**読めなければ既定（木製）扱い。**
 *
 * `getState` は状態を持たない古いブロック（更新前に置いた台）では例外になる。
 * そこで設定画面ごと開けなくなるのは割に合わないので、0 に丸めて先へ進む。
 */
function readStyle(block) {
  try {
    const value = block.permutation.getState(STYLE_STATE);
    return typeof value === "number" && STYLE_LABELS[value] !== undefined ? value : 0;
  } catch (err) {
    return 0;
  }
}

/**
 * 見た目を変える。`setPermutation` は版差で落ちうるので必ず包む。
 *
 * **失敗を黙って飲み込まない。** 選んだのに何も変わらないと、押し間違えたのか
 * 効かないのかが本人に分からない。
 * @returns {boolean} 変えられたか
 */
function applyStyle(player, block, value) {
  try {
    block.setPermutation(block.permutation.withState(STYLE_STATE, value));
    return true;
  } catch (err) {
    console.warn(`[bgmjb] 見た目を変えられません: ${err}`);
    player.sendMessage("§c見た目を変えられませんでした。");
    return false;
  }
}

/** 聞こえる範囲を描く円周上の点の数。多すぎても円には見えず、負荷だけ増える。 */
const RADIUS_PREVIEW_POINTS = 16;

/**
 * 聞こえる範囲を円で見せる。
 *
 * 「32 ブロック」と言われても、その場に立って何処までかは掴めない。決めた直後に
 * 円周をなぞって目で見せる。中心は**ブロックの中心**で、操作した人の立ち位置ではない
 * （基準がずれると、見えている円と実際に聞こえる範囲が食い違う）。
 *
 * `spawnParticle` は無い環境・例外を投げる環境があるので包む。ここは演出なので、
 * 失敗しても黙って諦める（設定の変更そのものを巻き添えにしない）。
 */
function previewRadius(dimension, location, radius) {
  try {
    const x = Math.floor(location.x) + 0.5;
    const y = Math.floor(location.y) + 1;
    const z = Math.floor(location.z) + 0.5;
    for (let i = 0; i < RADIUS_PREVIEW_POINTS; i++) {
      const angle = (Math.PI * 2 * i) / RADIUS_PREVIEW_POINTS;
      dimension.spawnParticle("minecraft:villager_happy", {
        x: x + Math.cos(angle) * radius,
        y,
        z: z + Math.sin(angle) * radius,
      });
    }
  } catch (err) {
    console.warn(`[bgmjb] 範囲のプレビューを出せません: ${err}`);
  }
}

// --- 設定画面（スイッチ・つまみ・選択）-------------------------------------------
//
// **以前はこれらが 1 項目 1 画面のボタンだった。** ON/OFF を 1 つ変えるのに
// 「行を押す → OFF/ON の画面 → 押す → 戻る」で 2 タップ・画面 2 枚かかっていた。
//
// **設定を開いたら、最初からこの画面。** 一度はボタンの一覧を出して、その先頭に
// 「まとめて変える」を置く形にしたが、2026-09-20 に本人から
// **「だからトグルスイッチで切り替えられるようにしろ」**（スイッチの画像つき）。
// 入口がボタンの一覧である限り、押した人が見るのはボタンの画面であって、
// スイッチが 1 タップ先にあることは画面を見ても分からない。**入口を変える。**
//
// **名前つきの選択肢（ループ・連続再生・感知・見た目）もここに入れた。**
// 2026-08-05 の「選択肢は全部並べて 1 タップ」はボタン一覧での話。同じ日に
// 本人がループの画面を指して「ここにスイッチ置いてくれ」と言われたので移した。
// 1 タップで選べること自体はドロップダウンでも変わらない。
//
// 説明文つきの 1 項目 1 画面は消していない（`ModalFormData` に本文が無く、
// 長い説明が載らない）。下の「ほかの設定を開く」から行ける。

const BULK_TITLE = "BGMジュークボックス: 設定";

// 変更した行をまとめて出す 1 通の前置きと区切り。
const BULK_APPLIED_PREFIX = "§a設定を変えました:\n§f";
const BULK_APPLIED_SEP = "\n§f";

/**
 * 多択の 1 行を作る。
 *
 * `value` は**選択肢の番号**（`ModalFormData` が返すのも番号）。生の設定値は
 * `choices` に同じ並びで持たせ、書き戻すときだけ引く。記録が壊れていて現在値が
 * 見つからない場合は先頭にする — 見つからないまま出すと、触っていないのに
 * 別の値が書き込まれる。
 */
function dropdownField(id, name, choices, current) {
  const index = choices.findIndex((choice) => choice.value === current);
  return {
    id,
    kind: "dropdown",
    name,
    label: name,
    options: choices.map((choice) => choice.label),
    choices: choices.map((choice) => choice.value),
    value: index < 0 ? 0 : index,
  };
}

/**
 * 設定画面に並べる行。
 *
 * **この配列 1 本が正本。** `ModalFormData` は値を「並び順の配列」で返すので、
 * 組み立てる側と読み取る側が別々に順番を決めていると、リモコンが未リンクで
 * 台の行が消えた瞬間に**全部 1 つずつずれて、台の設定に自分の音量が書き込まれる**。
 * 組み立ても読み取りも必ずここを通す。
 *
 * 純関数にしてあるのはそのため（フォームを開かずに並びを検査できる）。
 */
export function buildBulkFields(state) {
  const {
    hasJukebox = false,
    volumeStep = VOLUME_STEP_PERCENT,
    jukeboxVolume = 1,
    radius = JUKEBOX_RADIUS,
    songGap = 0,
    jukeboxLoop,
    playlist,
    sensor,
    style = 0,
    soloLoop,
    openTargets,
    redstone = false,
    redstoneFinish = false,
    voting = false,
    particles = true,
    locked = false,
    lockedByOther = false,
    labelOn = false,
    soloVolume = 1,
    myJukeboxVolume = 1,
    usePlaysound = true,
    progress = false,
    lyrics,
  } = state || {};

  const fields = [];
  if (hasJukebox) {
    fields.push(dropdownField("jukebox_loop", "ループ", LOOP_CHOICES, jukeboxLoop));
    fields.push(dropdownField("playlist", "連続再生", PLAYLIST_CHOICES, playlist));
    fields.push(dropdownField("sensor", "人が近づいたら鳴らす", SENSOR_CHOICES, sensor));
    fields.push(dropdownField("style", "見た目", STYLE_CHOICES, style));
    fields.push({
      id: "jukebox_volume",
      kind: "slider",
      name: "この台の音量",
      label: "この台の音量 (%)",
      min: 0,
      max: 100,
      step: volumeStep,
      value: Math.round(clampVolume(jukeboxVolume) * 100),
    });
    fields.push({
      id: "radius",
      kind: "slider",
      name: "聞こえる範囲",
      label: "聞こえる範囲 (ブロック)",
      min: MIN_RADIUS,
      max: MAX_RADIUS,
      step: RADIUS_STEP,
      value: radius,
    });
    fields.push({
      id: "song_gap",
      kind: "slider",
      name: "曲間の間",
      label: "曲間の間 (秒) — 0 なら切れ目なし",
      min: 0,
      max: MAX_SONG_GAP_SECONDS,
      step: SONG_GAP_STEP,
      value: songGap,
    });
    fields.push({
      id: "redstone",
      kind: "toggle",
      name: "レッドストーンで操作",
      label: "レッドストーンで操作する",
      value: redstone,
    });
    fields.push({
      id: "redstone_finish",
      kind: "toggle",
      name: "信号が切れる・人が離れても曲を最後まで",
      label: "信号が切れる・人が離れても曲を最後まで鳴らす",
      value: redstoneFinish,
    });
    fields.push({
      id: "voting",
      kind: "toggle",
      name: "投票で次の曲を決める",
      label: "投票で次の曲を決める",
      value: voting,
    });
    fields.push({
      id: "particles",
      kind: "toggle",
      name: "音符を出す",
      label: "音符を出す",
      value: particles,
    });
    // 他人がロックしている台では、このスイッチ自体を出さない
    // （押せるのに何も起きないより、無いほうが分かる）。
    if (!lockedByOther) {
      fields.push({
        id: "lock",
        kind: "toggle",
        name: "自分だけが操作できる",
        label: "この台を自分だけが操作できるようにする（壊されるのは止まりません）",
        value: locked,
      });
    }
    fields.push({
      id: "label",
      kind: "toggle",
      name: "曲名を表示する",
      label: "台の上に曲名を表示する",
      value: labelOn,
    });
  }

  // ここから下は台に紐づかない本人の設定。リモコンが未リンクでも出す。
  fields.push(dropdownField("solo_loop", "個人BGMのループ", LOOP_CHOICES, soloLoop));
  fields.push({
    id: "solo_volume",
    kind: "slider",
    name: "個人BGMの音量",
    label: "個人BGMの音量 (%)",
    min: 0,
    max: 100,
    step: volumeStep,
    value: Math.round(clampVolume(soloVolume) * 100),
  });
  fields.push({
    id: "my_jukebox_volume",
    kind: "slider",
    name: "ジュークボックスの音量（自分だけ）",
    label: "ジュークボックスの音量・自分だけ (%)",
    min: 0,
    max: 100,
    step: volumeStep,
    value: Math.round(clampVolume(myJukeboxVolume) * 100),
  });
  fields.push({
    id: "solo_mode",
    kind: "toggle",
    name: "個人BGMの鳴らし方",
    label: "個人BGMを playsound で鳴らす（切ると /music）",
    value: usePlaysound,
  });
  fields.push({
    id: "progress",
    kind: "toggle",
    name: "再生中のバーを表示",
    label: "再生中のバーを表示する（自分だけ）",
    value: progress,
  });
  // 歌詞は再生中のバーとまったく同じ持ち方（自分だけ・既定 OFF・出す場所も同じ）
  // なので、バーの隣に置く。**`lyrics` を渡さない呼び出しでは行を出さない** —
  // この配列は `readBulkValues` と 1 本で対応していて、並びを固定して検査している
  // 経路があるため、既定で 1 行増やすとそこが全部ずれる。画面（openSettings）は
  // 常に渡すので、押した人には必ず出る。
  if (lyrics !== undefined) {
    fields.push({
      id: "lyrics",
      kind: "toggle",
      name: "歌詞を出す",
      label: "歌詞を出す（自分だけ・バーより優先）",
      value: Boolean(lyrics),
    });
  }

  // 画面を移る行。**設定ではない。** `ModalFormData` には送信ボタンしか無いので、
  // 名前の入力やプレイリストの編集といった別画面への入口はここにしか置けない。
  // 既定は「開かない」なので、触らなければ送信して終わる。
  if (Array.isArray(openTargets) && openTargets.length > 1) {
    fields.push(dropdownField("open", "ほかの設定を開く", openTargets, ""));
  }
  return fields;
}

/**
 * 送信された値を読む。**並びも型も合わなければ読まない。**
 *
 * 引数の形が版で違うと、値が返らない・数値でない形で表面化する
 * （スライダー単体で一度踏んでいる）。ここで弾いて、呼び出し側が
 * 従来の 1 項目 1 画面へ落とせるようにする。
 *
 * @returns {{ok: boolean, changed?: Array}} changed は変わった項目だけ
 */
export function readBulkValues(fields, values) {
  if (!Array.isArray(values) || values.length !== fields.length) return { ok: false };
  const changed = [];
  for (let i = 0; i < fields.length; i++) {
    const field = fields[i];
    const raw = values[i];
    if (field.kind === "slider") {
      if (typeof raw !== "number" || !Number.isFinite(raw)) return { ok: false };
      const next = Math.min(field.max, Math.max(field.min, Math.round(raw)));
      if (next !== field.value) changed.push({ field, next });
    } else if (field.kind === "dropdown") {
      if (typeof raw !== "number" || !Number.isFinite(raw)) return { ok: false };
      const next = Math.round(raw);
      // 範囲外は読まない。番号がずれたまま書くと、選んでいない設定が入る。
      if (next < 0 || next >= field.options.length) return { ok: false };
      if (next !== field.value) changed.push({ field, next });
    } else {
      if (typeof raw !== "boolean") return { ok: false };
      if (raw !== Boolean(field.value)) changed.push({ field, next: raw });
    }
  }
  return { ok: true, changed };
}

/** 変わった 1 項目を実際に書く。チャットに出す 1 行を返す。 */
function applyBulkChange(player, dimension, location, field, next) {
  switch (field.id) {
    case "jukebox_loop": {
      const mode = field.choices[next];
      setJukeboxLoopMode(dimension.id, location, mode);
      return `${field.name}: ${loopModeLabel(mode)}`;
    }
    case "solo_loop": {
      const mode = field.choices[next];
      setSoloLoopMode(player, mode);
      return `${field.name}: ${loopModeLabel(mode)}`;
    }
    case "playlist": {
      const mode = field.choices[next];
      setPlaylistMode(dimension.id, location, mode);
      return `${field.name}: ${playlistModeLabel(mode)}`;
    }
    case "sensor": {
      const mode = field.choices[next];
      setSensorMode(dimension.id, location, mode);
      return `${field.name}: ${sensorModeLabel(mode)}`;
    }
    case "style": {
      // 見た目だけはブロックそのものを書き換える。選んでいる間に壊されている
      // ことがあるので、書き込む直前に取り直す。
      const target = getJukeboxBlock(dimension, location);
      const value = field.choices[next];
      if (!target || !applyStyle(player, target, value)) return undefined;
      return `${field.name}: ${STYLE_LABELS[value]}`;
    }
    case "jukebox_volume":
      setJukeboxVolume(dimension.id, location, next / 100);
      return `${field.name}: ${next}%`;
    case "radius": {
      const applied = setJukeboxRadius(dimension.id, location, next);
      // 決めた広さをその場で見せる（置いてから聴いて確かめる状態を作らない）。
      // **変わったときしか通らない経路**なので、範囲を触っていない人に枠は出ない。
      previewRadius(dimension, location, applied);
      showRangeFor(dimension.id, location);
      return `${field.name}: ${applied} ブロック`;
    }
    case "song_gap":
      setSongGapSeconds(dimension.id, location, next);
      return `${field.name}: ${next} 秒`;
    case "redstone":
      setRedstoneEnabled(dimension.id, location, next);
      return `${field.name}: ${next ? "ON" : "OFF"}`;
    case "redstone_finish":
      setRedstoneFinishEnabled(dimension.id, location, next);
      return `${field.name}: ${next ? "ON" : "OFF"}`;
    case "voting":
      setVotingEnabled(dimension.id, location, next);
      return `${field.name}: ${next ? "ON" : "OFF"}`;
    case "particles":
      setParticleEnabled(dimension.id, location, next);
      return `${field.name}: ${next ? "ON" : "OFF"}`;
    case "lock":
      setJukeboxOwner(dimension.id, location, next ? player : undefined);
      return `${field.name}: ${next ? "ON" : "OFF"}`;
    case "label":
      setLabelEnabled(dimension.id, location, next);
      // 札は曲を鳴らし始めるときにしか作り直さないので、ここで出し直す。
      refreshLabel(dimension, location);
      return `${field.name}: ${next ? "ON" : "OFF"}`;
    case "solo_volume":
      setSoloVolume(player, next / 100);
      return `${field.name}: ${next}%`;
    case "my_jukebox_volume":
      setPlayerJukeboxVolume(player, next / 100);
      return `${field.name}: ${next}%`;
    case "solo_mode":
      setSoloMode(player, next ? SOLO_MODE_PLAYSOUND : SOLO_MODE_MUSIC);
      return `${field.name}: ${next ? "playsound" : "/music"}`;
    case "progress":
      setProgressEnabled(player, next);
      return `${field.name}: ${next ? "ON" : "OFF"}`;
    case "lyrics":
      setLyricsEnabled(player, next);
      return `${field.name}: ${next ? "ON" : "OFF"}`;
    default:
      return undefined;
  }
}

/**
 * スイッチとつまみを 1 枚で変える。
 *
 * 組み立て・表示・戻り値のどこかで失敗したら `supported: false` を返し、
 * 呼び出し側が従来の 1 項目 1 画面へ落とす（「開いても何も起きない」を作らない）。
 *
 * @returns {{supported: boolean}}
 */
async function openBulkSettings(player, { dimension, location, state }) {
  const fields = buildBulkFields(state);

  let form;
  try {
    form = new ModalFormData().title(BULK_TITLE);
    for (const field of fields) {
      if (field.kind === "slider") {
        form.slider(field.label, field.min, field.max, {
          valueStep: field.step,
          defaultValue: Math.min(field.max, Math.max(field.min, Math.round(field.value))),
        });
      } else if (field.kind === "dropdown") {
        form.dropdown(field.label, field.options, { defaultValueIndex: field.value });
      } else {
        form.toggle(field.label, { defaultValue: Boolean(field.value) });
      }
    }
  } catch (err) {
    console.warn(`[bgmjb] まとめて設定を組み立てられません: ${err}`);
    return { supported: false };
  }

  const response = await showForm(player, form);
  if (response === FORM_FAILED) return { supported: false };
  if (!response || response.canceled) return { supported: true };

  const read = readBulkValues(fields, response.formValues);
  if (!read.ok) {
    console.warn(`[bgmjb] まとめて設定の値を読めません: ${JSON.stringify(response.formValues)}`);
    return { supported: false };
  }

  let open;
  const applied = [];
  for (const { field, next } of read.changed) {
    // 「ほかの設定を開く」は設定ではないので、書かずに行き先だけ受け取る。
    if (field.id === "open") {
      open = field.choices[next];
      continue;
    }
    const line = applyBulkChange(player, dimension, location, field, next);
    if (line) applied.push(line);
  }
  if (applied.length === 0) {
    // 画面を移るだけのときに「変更はありません」と出すと、
    // 移った先で何か失敗したように見える。黙って移る。
    if (!open) player.sendMessage("§7変更はありません。");
    return { supported: true, open };
  }
  // 何が変わったかを全部出す。まとめて変えられる以上、
  // 「押した覚えのない項目が変わっていた」に気づける形でなければいけない。
  player.sendMessage(BULK_APPLIED_PREFIX + applied.join(BULK_APPLIED_SEP));
  return { supported: true, open };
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
export async function openSettings(
  player,
  { dimension, location, catalog, openRoot, individual = false } = {}
) {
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
  const sensor = hasJukebox ? getSensorMode(dimension.id, location) : undefined;
  const particles = hasJukebox ? getParticleEnabled(dimension.id, location) : true;
  const conditionCount = hasJukebox
    ? Object.keys(getConditionSongs(dimension.id, location)).length
    : 0;
  const songGap = hasJukebox ? getSongGapSeconds(dimension.id, location) : 0;
  const owner = hasJukebox ? getJukeboxOwner(dimension.id, location) : undefined;
  const labelOn = hasJukebox ? getLabelEnabled(dimension.id, location) : false;
  const progress = getProgressEnabled(player);
  const lyrics = getLyricsEnabled(player);
  const soloConditionCount = Object.keys(getSoloConditionSongs(player)).length;
  const playlistLength = hasJukebox ? getPlaylistSongIds(dimension.id, location).length : 0;
  const queueLength = hasJukebox ? getQueueSongIds(dimension.id, location).length : 0;
  // 見た目だけはブロック状態にあるので、記録ではなくブロックそのものから読む。
  // 取れなければ既定（木製）として出す — 画面が開かないほうが困る。
  const styleBlock = hasJukebox ? getJukeboxBlock(dimension, location) : undefined;
  const style = styleBlock ? readStyle(styleBlock) : 0;
  const soloLoop = getSoloLoopMode(player);
  const myJukeboxVolume = getPlayerJukeboxVolume(player);

  // まとめて設定に載せる項目。**ここに挙げた id は通常の一覧には出さない**
  // （出すと同じ設定への入口が 2 つ並んで、どちらが効くのか分からなくなる）。
  const bulkIds = new Set([
    "jukebox_loop",
    "playlist",
    "sensor",
    "style",
    "solo_loop",
    "jukebox_volume",
    "radius",
    "song_gap",
    "redstone",
    "redstone_finish",
    "voting",
    "particles",
    "lock",
    "label",
    "solo_volume",
    "my_jukebox_volume",
    "solo_mode",
    "progress",
    "lyrics",
  ]);

  // 「ほかの設定を開く」の行き先。`ModalFormData` には送信ボタンしか無いので、
  // 名前の入力やプレイリストの編集へはここからしか行けない。
  const openTargets = [{ value: "", label: "開かない" }];
  if (hasJukebox) {
    // 今の名前はここにしか出ない（ボタンの一覧が入口ではなくなったため）。
    openTargets.push({
      value: "rename",
      label: jukeboxName ? `名前: ${jukeboxName}` : "名前をつける",
    });
    openTargets.push({ value: "playlist_edit", label: `プレイリストを編集 (${playlistLength} 曲)` });
    if (queueLength > 0) {
      openTargets.push({ value: "queue_edit", label: `予約待ちの曲を編集 (${queueLength} 曲)` });
    }
    openTargets.push({
      value: "conditions",
      label: `時刻・天候で曲を変える (${conditionCount} 件)`,
    });
  }
  openTargets.push({
    value: "solo_conditions",
    label: `個人BGMを条件で変える (${soloConditionCount} 件)`,
  });
  openTargets.push({ value: "individual", label: "1つずつ変える（説明つき）" });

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
      label: `プレイリストを編集 §7(${playlistLength} 曲)`,
    });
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
      label: `信号が切れる・人が離れても曲を最後まで: ${redstoneFinish ? "する" : "§7しない"}`,
    });
    buttons.push({
      id: "voting",
      label: `投票で次の曲を決める: ${voting ? "する" : "§7しない"}`,
    });
    buttons.push({
      id: "sensor",
      label: `人が近づいたら鳴らす: ${sensorModeLabel(sensor)}`,
    });
    buttons.push({ id: "style", label: `見た目: ${STYLE_LABELS[style]}` });
    buttons.push({
      id: "conditions",
      label: `時刻・天候で曲を変える §7(${conditionCount} 件)`,
    });
    buttons.push({
      id: "particles",
      label: `音符を出す: ${particles ? "出す" : "§7出さない"}`,
    });
    buttons.push({ id: "song_gap", label: `曲間の間: ${songGap} 秒` });
    buttons.push({
      id: "lock",
      label:
        `この台を自分だけが操作できるようにする: ${owner ? "ON" : "§7OFF"}` +
        (owner ? ` §7(${owner.name})` : ""),
    });
    buttons.push({ id: "label", label: `曲名を表示する: ${labelOn ? "ON" : "§7OFF"}` });
  }
  buttons.push({ id: "solo_loop", label: `個人BGMのループ: ${loopModeLabel(soloLoop)}` });
  buttons.push({ id: "solo_volume", label: `個人BGMの音量: ${volumeLabel(soloVolume)}` });
  // 台ごとの音量（上）と違い、こちらは**自分にだけ**効く倍率。どの台にも掛かるので
  // リンクしていないリモコンから開いた場合でも出す。
  buttons.push({
    id: "my_jukebox_volume",
    label: `ジュークボックスの音量（自分だけ）: ${volumeLabel(myJukeboxVolume)}`,
  });
  buttons.push({
    id: "solo_mode",
    label: `個人BGMの鳴らし方: ${usePlaysound ? "playsound（既定）" : "/music"}`,
  });
  buttons.push({ id: "progress", label: `再生中のバーを表示: ${progress ? "ON" : "§7OFF"}` });
  buttons.push({ id: "lyrics", label: `歌詞を出す: ${lyrics ? "ON" : "§7OFF"}` });
  buttons.push({
    id: "solo_conditions",
    label: `個人BGMを条件で変える §7(${soloConditionCount} 件)`,
  });
  buttons.push({ id: "back", label: "戻る" });

  // --- 設定を開いたら、まずスイッチ・つまみ・選択の 1 枚 ------------------------
  //
  // ボタンの一覧を先に出すと、押した人が見るのはボタンの画面であって、
  // スイッチが 1 タップ先にあることは画面を見ても分からない（2026-09-20）。
  let chosen;
  if (!individual) {
    const result = await openBulkSettings(player, {
      dimension,
      location,
      state: {
        hasJukebox,
        volumeStep: catalog && catalog.volumeStep ? catalog.volumeStep : VOLUME_STEP_PERCENT,
        jukeboxVolume,
        radius,
        songGap,
        jukeboxLoop,
        playlist,
        sensor,
        style,
        soloLoop,
        redstone,
        redstoneFinish,
        voting,
        particles,
        locked: Boolean(owner),
        // 他人がロックしている台では、そのスイッチ自体を出さない
        // （押せるのに何も起きないより、無いほうが分かる）。
        lockedByOther: Boolean(owner) && owner.id !== player.id,
        labelOn,
        soloVolume,
        myJukeboxVolume,
        usePlaysound,
        progress,
        lyrics,
        openTargets,
      },
    });
    if (!result.supported) {
      // 「開いても何も起きない」を作らない。全部ボタンで並べた画面へ落とす。
      player.sendMessage(
        "§c設定の画面を開けませんでした。§7ボタンで 1 つずつ変える画面に切り替えます。"
      );
      individual = "all";
    } else if (result.open === "individual") {
      await openSettings(player, { dimension, location, catalog, openRoot, individual: true });
      return;
    } else if (result.open) {
      // 「ほかの設定を開く」で選ばれた画面は、ボタンで押されたのと同じ扱いにする
      // （行き先ごとの処理をもう一組書くと、片方だけ直す食い違いが生まれる）。
      chosen = { id: result.open };
    } else {
      if (openRoot) await openRoot();
      return;
    }
  }

  // スイッチの画面に載せた項目は、1 つずつの画面でだけ並べる。
  // `"all"` はスイッチの画面が開けなかったときの退避で、全部ボタンで出す。
  // **`individual` が確定してから絞る**（上の退避で書き換わるため）。
  const shown = buttons.filter(
    (button) =>
      button.id === "back" || individual === "all" || bulkIds.has(button.id) === individual
  );

  if (!chosen) {
    chosen = await showButtons(player, {
      body:
        (individual === "all"
          ? "ボタンで 1 つずつ変える画面です。\n"
          : "1 つずつ変える画面です。\n§7スイッチでまとめて変えるなら「戻る」から。\n") +
        "§7音量とループはこのあと再生する曲（ループは今の曲の切れ目）から反映されます。" +
        // ロックは「なぜ触れないのか」がその場で分かることが肝心なので、
        // 掛けた本人にも他人にも同じ 1 行を出す。
        (owner ? `\n§eこの台は ${owner.name} がロックしています。` : ""),
      buttons: shown,
    });
  }
  // 閉じられた場合はそこで終わり。ここでメインメニューを開き直すと、
  // 「閉じる → 開く」を延々と繰り返す輪ができてしまう。
  if (!chosen) return;
  if (chosen.id === "back") {
    // 1 つずつの画面からは、メインメニューではなくスイッチの画面へ戻る。
    // `"all"` はそのスイッチの画面が開けなかった結果なので、戻ると輪になる。
    if (individual === true) {
      await openSettings(player, { dimension, location, catalog, openRoot });
      return;
    }
    if (openRoot) await openRoot();
    return;
  }

  const reopen = () =>
    openSettings(player, { dimension, location, catalog, openRoot, individual });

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
      // 決めた直後に円を描いて、どこまで届くのかをその場で見せる。
      previewRadius(dimension, location, next);
      showRangeFor(dimension.id, location);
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
      "信号が切れる・人が離れても曲を最後まで\n§7しないと、信号が切れた瞬間に曲が止まります。" +
        "\n§7すると、今鳴っている曲の終わりまで鳴らしてから止まります。" +
        "\n§7レッドストーンの信号が切れたときと、感知で人が離れたときの両方に効きます。",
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

  if (chosen.id === "sensor") {
    const next = await askChoice(
      player,
      "人が近づいたら鳴らす\n" +
        "§7感知する距離は「聞こえる範囲」と同じです。専用の距離は増やしていません。\n" +
        "§7近づいた人には前回の曲を鳴らします。一度も鳴らしていない台では何も起きません。\n" +
        "§7人が居なくなったら止まります（「人が離れても曲を最後まで」が有効なら曲の終わりまで）。",
      SENSOR_CHOICES,
      sensor
    );
    if (next !== undefined) {
      setSensorMode(dimension.id, location, next);
      player.sendMessage(`§a人が近づいたときの動きを「${sensorModeLabel(next)}」にしました。`);
    }
    await reopen();
    return;
  }

  if (chosen.id === "style") {
    const block = getJukeboxBlock(dimension, location);
    if (!block) {
      player.sendMessage("§cブロックが見つかりません。");
      await reopen();
      return;
    }
    const next = await askChoice(
      player,
      "見た目\n§7色が変わるだけで、音や設定は変わりません。",
      STYLE_CHOICES,
      readStyle(block)
    );
    if (next !== undefined) {
      // 選んでいる間に壊されていることがあるので、書き込む直前にもう一度取り直す。
      const target = getJukeboxBlock(dimension, location);
      if (!target) {
        player.sendMessage("§cブロックが見つかりません。");
      } else if (applyStyle(player, target, next)) {
        player.sendMessage(`§a見た目を「${STYLE_LABELS[next]}」にしました。`);
      }
    }
    await reopen();
    return;
  }

  if (chosen.id === "conditions") {
    await openConditionMenu(player, dimension, location, catalog, reopen);
    return;
  }

  if (chosen.id === "solo_conditions") {
    await openSoloConditionMenu(player, catalog, reopen);
    return;
  }

  if (chosen.id === "song_gap") {
    const value = await askSongGap(player, songGap);
    if (value !== undefined) {
      const next = setSongGapSeconds(dimension.id, location, value);
      player.sendMessage(
        next === 0
          ? "§7曲と曲のあいだを空けないようにしました。"
          : `§a曲と曲のあいだを ${next} 秒にしました。§7次の曲の切れ目から効きます。`
      );
    }
    await reopen();
    return;
  }

  if (chosen.id === "lock") {
    // 人の掛けたロックを画面から奪えてしまっては、掛ける意味が無い。
    if (owner && owner.id !== player.id) {
      player.sendMessage(
        `§cこの台は ${owner.name} がロックしています。解除できるのは本人だけです。`
      );
      await reopen();
      return;
    }
    const next = await askChoice(
      player,
      "この台を自分だけが操作できるようにする\n" +
        "§7ON にすると、あなた以外はこの台を操作できなくなります" +
        "（ブロック・リモコン・ディスクのどれからでも）。\n" +
        "§c壊されるのは止められません。それはワールドの保護設定の役目です。",
      [
        { value: false, label: "OFF" },
        { value: true, label: "ON" },
      ],
      Boolean(owner)
    );
    if (next !== undefined) {
      const applied = setJukeboxOwner(dimension.id, location, next ? player : undefined);
      player.sendMessage(
        applied
          ? `§aこの台を ${applied.name} だけが操作できるようにしました。`
          : "§7この台のロックを解除しました。"
      );
    }
    await reopen();
    return;
  }

  if (chosen.id === "label") {
    const next = await askChoice(
      player,
      "曲名を表示する\n§7鳴っているあいだ、台の上に今の曲名が浮かびます。",
      [
        { value: false, label: "OFF" },
        { value: true, label: "ON" },
      ],
      labelOn
    );
    if (next !== undefined) {
      setLabelEnabled(dimension.id, location, next);
      // 札は曲を鳴らし始めるときにしか作り直さないので、ここで出し直す。
      // これが無いと「切ったのに今の曲のあいだは浮いたまま」になる。
      refreshLabel(dimension, location);
      player.sendMessage(
        next
          ? "§a台の上に曲名を出すようにしました。"
          : "§7台の上の曲名を出さないようにしました。"
      );
    }
    await reopen();
    return;
  }

  if (chosen.id === "progress") {
    const next = await askChoice(
      player,
      "再生中のバーを表示\n" +
        "§7画面下のアクションバーに、今の曲名と進み具合を出します。\n" +
        "§7この設定はあなたにだけ効きます。",
      [
        { value: false, label: "OFF" },
        { value: true, label: "ON" },
      ],
      progress
    );
    if (next !== undefined) {
      setProgressEnabled(player, next);
      player.sendMessage(
        next ? "§a再生中のバーを出すようにしました。" : "§7再生中のバーを出さないようにしました。"
      );
    }
    await reopen();
    return;
  }

  if (chosen.id === "lyrics") {
    const next = await askChoice(
      player,
      "歌詞を出す\n" +
        "§7曲に歌詞が入っていれば、アクションバーに今の行を出します。\n" +
        "§7再生中のバーと同じ場所なので、両方 ON なら歌詞を先に出します。\n" +
        "§7歌詞の無い曲・行の無いところではバーに戻ります。\n" +
        "§7この設定はあなたにだけ効きます。",
      [
        { value: false, label: "OFF" },
        { value: true, label: "ON" },
      ],
      lyrics
    );
    if (next !== undefined) {
      setLyricsEnabled(player, next);
      player.sendMessage(
        next ? "§a歌詞を出すようにしました。" : "§7歌詞を出さないようにしました。"
      );
    }
    await reopen();
    return;
  }

  if (chosen.id === "particles") {
    const next = await askChoice(
      player,
      "音符を出す\n§7鳴っているあいだ、ジュークボックス（とスピーカー）の上に音符が飛びます。",
      [
        { value: false, label: "出さない" },
        { value: true, label: "出す" },
      ],
      particles
    );
    if (next !== undefined) {
      setParticleEnabled(dimension.id, location, next);
      player.sendMessage(
        next ? "§a音符を出すようにしました。" : "§7音符を出さないようにしました。"
      );
    }
    await reopen();
    return;
  }

  // 台ごとの音量（jukebox_volume）とは別物なので、下の共通処理には流さない。
  if (chosen.id === "my_jukebox_volume") {
    const value = await askVolume(
      player,
      "BGMジュークボックス: 音量",
      "ジュークボックスの音量（自分だけ）\n" +
        "§7この設定は自分にだけ効きます。次に鳴る曲から反映されます。\n" +
        "§7台の音量と掛け合わさります。0% にすると、どの台の音も自分には聞こえません。",
      myJukeboxVolume,
      catalog && catalog.volumeStep ? catalog.volumeStep : VOLUME_STEP_PERCENT
    );
    if (value !== undefined) {
      setPlayerJukeboxVolume(player, value);
      player.sendMessage(
        `§aジュークボックスの音量（自分だけ）を ${volumeLabel(value)} にしました。`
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

// --- 時刻・天候で曲を変える --------------------------------------------------------

/**
 * 条件の見出し。並びは `CONDITION_KEYS`（雨 → 昼 → 夜）に従う。
 * 雨を先頭に置いているのは、実際の判定でも雨が時刻より優先されるため
 * （画面の並びと判定の順を揃えておくと、なぜ雨が勝つのかを説明しなくて済む）。
 */
const CONDITION_LABELS = {
  [CONDITION_COMBAT]: "戦闘中",
  [CONDITION_UNDERGROUND]: "地下",
  [CONDITION_RAIN]: "雨・雷雨",
  [CONDITION_DAY]: "昼",
  [CONDITION_NIGHT]: "夜",
};

/**
 * 時刻・天候ごとに流す曲を割り当てる。
 *
 * 3 つしか条件が無いので、一覧・割り当て・取り消しを 1 画面ずつで済ませる。
 * 曲の選び方は**プレイリスト編集と同じ導線**（`pickSongForPlaylist`）を使い回す —
 * 「カテゴリ→曲」の画面をもう一組作ると、片方だけ検索が付く等の食い違いが生まれる。
 */
export async function openConditionMenu(player, dimension, location, catalog, openRoot) {
  await runConditionMenu(player, catalog, openRoot, {
    keys: CONDITION_KEYS,
    read: () => getConditionSongs(dimension.id, location),
    write: (condition, songId) => setConditionSong(dimension.id, location, condition, songId),
    body:
      "条件に合う曲があれば、その曲に切り替えます。\n" +
      "§7雨のときは時刻より雨が優先されます。\n" +
      "§7切り替わるのは曲の切れ目です。鳴っている曲を途中で止めることはありません。",
    reopen: () => openConditionMenu(player, dimension, location, catalog, openRoot),
  });
}

/**
 * 個人BGM の条件（`openConditionMenu` の個人版）。
 *
 * **地下はここにしか出さない。** 台は動かないので、その台にとって「地下かどうか」は
 * 常に同じ値になり条件として意味を持たない（それなら最初からその曲を選べばよい）。
 */
export async function openSoloConditionMenu(player, catalog, openRoot) {
  await runConditionMenu(player, catalog, openRoot, {
    keys: SOLO_CONDITION_KEYS,
    read: () => getSoloConditionSongs(player),
    write: (condition, songId) => setSoloConditionSong(player, condition, songId),
    body:
      "自分の個人BGMを条件で切り替えます。\n" +
      "§7上にあるものほど優先します（戦闘中、地下、雨、夜、昼 の順）。\n" +
      "§7切り替わるのは曲の切れ目です。鳴っている曲を途中で止めることはありません。",
    reopen: () => openSoloConditionMenu(player, catalog, openRoot),
  });
}

/**
 * 条件ごとの割り当て画面の中身。台用と個人BGM用で**同じ 1 本**を使う。
 *
 * 画面を 2 つに分けて書くと、片方にだけ「消えた曲」の断りが付く等の食い違いが
 * 生まれる（条件の数と読み書きの先だけが違い、操作は完全に同じ）。
 */
async function runConditionMenu(player, catalog, openRoot, spec) {
  const assigned = spec.read();

  const buttons = spec.keys.map((condition) => {
    const songId = assigned[condition];
    const song = resolveSong(catalog, songId);
    // 「まだ決めていない」と「決めたが曲が消えた」は別物。パックを作り直したときに
    // 黙って未設定へ戻すと、消えたことに気づけないまま条件が効かなくなる。
    let value;
    if (!songId) value = "§7未設定";
    else if (!song) value = "§7(この曲は見つかりません)";
    else value = song.displayName;
    return { id: "condition", condition, label: `${CONDITION_LABELS[condition]}: ${value}` };
  });
  buttons.push({ id: "back", label: "戻る" });

  const chosen = await showButtons(player, { body: spec.body, buttons });
  if (!chosen) return;
  if (chosen.id === "back") {
    if (openRoot) await openRoot();
    return;
  }

  const reopen = spec.reopen;
  const heading = CONDITION_LABELS[chosen.condition];

  const action = await showButtons(player, {
    body: `${heading} に流す曲`,
    buttons: [
      { id: "pick", label: "§a曲を選ぶ" },
      { id: "clear", label: "§c割り当てを消す" },
      { id: "back", label: "戻る" },
    ],
  });
  if (!action || action.id === "back") {
    await reopen();
    return;
  }

  if (action.id === "clear") {
    spec.write(chosen.condition, undefined);
    player.sendMessage(`§7${heading} の割り当てを消しました。`);
    await reopen();
    return;
  }

  // 「← 戻る」で抜けた場合は pickSongForPlaylist 側が reopen を呼ぶので、ここでは何もしない。
  const picked = await pickSongForPlaylist(player, catalog, reopen);
  if (!picked) return;
  spec.write(chosen.condition, picked.id);
  player.sendMessage(`§a${heading} に「${picked.displayName}」を割り当てました。`);
  await reopen();
}

// --- スピーカー ----------------------------------------------------------------

/**
 * スピーカーを素手で右クリックしたときの画面。
 *
 * **繋ぐ操作はここには無い**（リモコンで右クリックする main.js 側の経路）。
 * ここは「今どこに繋がっているか」の確認と解除だけに絞る — スピーカー側から
 * 台を選ばせると、リモコンと二通りの繋ぎ方ができて、どちらが正かが曖昧になる。
 *
 * `catalog` は受け取るだけで使っていない。ほかのメニューと呼び出しの形を揃えておく
 * （曲名を出したくなったときの差し込み先でもある）。
 */
export async function openSpeakerMenu(player, dimension, location, catalog) {
  const key = getSpeakerLink(dimension.id, location);

  if (!key) {
    await showButtons(player, {
      title: SPEAKER_TITLE,
      body:
        "繋ぎ先: §c未設定\n" +
        "§7リモコンを持ってこのスピーカーを右クリックすると、" +
        "リモコンが操作している台に繋がります。",
      buttons: [{ id: "back", label: "閉じる" }],
    });
    return;
  }

  const link = parseBlockKey(key);
  let body;
  if (!link) {
    // 記録は残っているのに読めない。解除の道だけは残す（でないと外す手段が無くなる）。
    body = "繋ぎ先: §c記録が読めません\n§7一度リンクを解除してから繋ぎ直してください。";
  } else {
    // 「遠くて読み込まれていない」と「壊された」は原因も対処も違う。
    // リモコンと同じ言い分け（resolveLinkedJukebox）をそのまま出す。
    const target = resolveLinkedJukebox(link);
    body =
      `繋ぎ先: §f${jukeboxLabel(link.dimensionId, link.location)}\n` +
      `§7${formatLinkLabel(link.dimensionId, link.location)}` +
      (target.block ? "" : `\n§c${target.error}`);
  }

  const chosen = await showButtons(player, {
    title: SPEAKER_TITLE,
    body,
    buttons: [
      { id: "unlink", label: "§c リンクを解除" },
      { id: "back", label: "閉じる" },
    ],
  });
  if (!chosen || chosen.id !== "unlink") return;

  setSpeakerLink(dimension.id, location, undefined);
  player.sendMessage("§7スピーカーのリンクを解除しました。");
}

// --- エリア標・拡声器 -------------------------------------------------------------

/**
 * 台に繋ぐブロック（エリア標・拡声器）を素手で右クリックしたときの画面。
 *
 * **スピーカーとまったく同じ作り**にしてある — 繋ぐのはリモコン、ここは
 * 「今どこに繋がっているか」の確認と解除だけ。3 種類で導線が違うと、
 * どれがどの繋ぎ方だったかを覚えていられない。
 */
/**
 * 繋ぎ先の行。**エリア標・拡声器・消音標・選曲装置で同じ文面を使う。**
 *
 * 「遠くて読み込まれていない」と「壊された」は原因も対処も違うので、
 * リモコンと同じ言い分け（`resolveLinkedJukebox`）をそのまま出す。
 *
 * @returns {{link: object|undefined, body: string}}
 */
function linkedTargetBody(key) {
  const link = parseBlockKey(key);
  if (!link) {
    // 記録は残っているのに読めない。解除の道だけは残す（でないと外す手段が無くなる）。
    return {
      link: undefined,
      body: "繋ぎ先: §c記録が読めません\n§7一度リンクを解除してから繋ぎ直してください。",
    };
  }
  const target = resolveLinkedJukebox(link);
  return {
    link,
    body:
      `繋ぎ先: §f${jukeboxLabel(link.dimensionId, link.location)}\n` +
      `§7${formatLinkLabel(link.dimensionId, link.location)}` +
      (target.block ? "" : `\n§c${target.error}`),
  };
}

async function openLinkedBlockMenu(player, dimension, location, spec) {
  const key = getBlockLink(spec.prefix, dimension.id, location);

  if (!key) {
    await showButtons(player, {
      title: spec.title,
      body:
        "繋ぎ先: §c未設定\n" +
        `§7リモコンを持ってこの${spec.noun}を右クリックすると、` +
        "リモコンが操作している台に繋がります。" +
        (spec.hint ? `\n§7${spec.hint}` : ""),
      buttons: [{ id: "back", label: "閉じる" }],
    });
    return;
  }

  const described = linkedTargetBody(key);
  const link = described.link;
  const body = link && spec.describe ? `${described.body}\n${spec.describe(key)}` : described.body;

  const chosen = await showButtons(player, {
    title: spec.title,
    body,
    buttons: [
      { id: "unlink", label: "§c リンクを解除" },
      { id: "back", label: "閉じる" },
    ],
  });
  if (!chosen || chosen.id !== "unlink") {
    // 閉じた直後に、繋ぎ先の台が今どこまで鳴るのかを枠で見せる。
    // **標を何個置いたかは数だけでは分からない** — 箱になっているかは形で確かめる。
    if (link) showRangeFor(link.dimensionId, link.location);
    return;
  }

  setBlockLink(spec.prefix, dimension.id, location, undefined);
  player.sendMessage(`§7${spec.noun}のリンクを解除しました。`);
}

/**
 * エリア標。**同じ台に繋がっている標が今何個あるか**をここで出す。
 *
 * 1 個だけでは箱にならず従来どおりの球に倒れる（置き途中で鳴らなくならないための
 * 仕様）。それを知らずに 1 個置いて「効かない」と見えるのが一番困るので、
 * 画面に数を出して、あと何個要るのかが分かるようにする。
 */
export async function openAreaMenu(player, dimension, location, catalog) {
  await openLinkedBlockMenu(player, dimension, location, {
    title: AREA_TITLE,
    noun: "エリア標",
    prefix: DP_AREA_LINK_PREFIX,
    hint: "2 個以上を同じ台に繋ぐと、その全部を囲む直方体が鳴る範囲になります。",
    describe: (key) => {
      let count;
      try {
        count = listLinkedTo(DP_AREA_LINK_PREFIX, key).length;
      } catch (err) {
        // 記録を舐められないだけ。数が出ないことより、画面が開かないほうが困る。
        return "§7この台に繋がっているエリア標の数を数えられませんでした。";
      }
      return count >= 2
        ? `§aこの台には ${count} 個のエリア標が繋がっています。\n` +
            "§7その全部を囲む直方体が、この台の鳴る範囲です。"
        : `§eこの台に繋がっているエリア標は ${count} 個です。\n` +
            "§7もう 1 個以上繋ぐまでは、今までどおりの「聞こえる範囲」（球）で鳴ります。";
    },
  });
}

/** 拡声器。繋いだ台はディメンションを問わず全員に届く（エリア標より強い）。 */
export async function openBroadcastMenu(player, dimension, location, catalog) {
  await openLinkedBlockMenu(player, dimension, location, {
    title: BROADCAST_TITLE,
    noun: "拡声器",
    prefix: DP_BROADCAST_LINK_PREFIX,
    hint: "繋いだ台は、ディメンションを問わず全員に同じ音量で鳴ります。",
    describe: () =>
      "§7この台はディメンションを問わず全員に鳴ります。\n" +
      "§7エリア標も繋いである場合は拡声器が勝ちます。",
  });
}

/**
 * 消音標。エリア標の補集合で、**繋ぎ方も画面もエリア標とまったく同じ**。
 *
 * ここは「繋いで、外せて、数が分かる」までを持つ。実際に黙らせるのは再生側
 * （`playback.js`）で、2 個以上ないと直方体にならないのもエリア標と同じ理由。
 */
export async function openMuteMenu(player, dimension, location, catalog) {
  await openLinkedBlockMenu(player, dimension, location, {
    title: MUTE_TITLE,
    noun: "消音標",
    prefix: DP_MUTE_LINK_PREFIX,
    hint: "2 個以上を同じ台に繋ぐと、その全部を囲む直方体の中にいる人には鳴りません。",
    describe: (key) => {
      let count;
      try {
        count = listLinkedTo(DP_MUTE_LINK_PREFIX, key).length;
      } catch (err) {
        // 記録を舐められないだけ。数が出ないことより、画面が開かないほうが困る。
        return "§7この台に繋がっている消音標の数を数えられませんでした。";
      }
      return count >= 2
        ? `§aこの台には ${count} 個の消音標が繋がっています。\n` +
            "§7その全部を囲む直方体の中にいる人には鳴りません。"
        : `§eこの台に繋がっている消音標は ${count} 個です。\n` +
            "§7もう 1 個以上繋ぐまでは、どこも静かになりません。";
    },
  });
}

// --- 選曲装置 -------------------------------------------------------------------

/** 動作の名前。**記号は使わない**（実機のフォントに無い文字は □ になる）。 */
export function selectorActionLabel(action) {
  if (action === SELECTOR_STOP) return "止める";
  if (action === SELECTOR_NEXT) return "次の曲へ";
  return "曲を鳴らす";
}

const SELECTOR_ACTION_CHOICES = [
  { value: SELECTOR_PLAY, label: "曲を鳴らす" },
  { value: SELECTOR_STOP, label: "止める" },
  { value: SELECTOR_NEXT, label: "次の曲へ" },
];

/**
 * 発火条件の名前。**値はジングル装置と同じだが言葉は別**にしてある —
 * あちらの「鳴らさない」は、動作が「止める」の選曲装置では意味が通らない。
 */
export function selectorTriggerLabel(trigger) {
  if (trigger === SELECTOR_TRIGGER_NEAR) return "人が入ったら";
  if (trigger === SELECTOR_TRIGGER_REDSTONE) return "信号が入ったら";
  if (trigger === SELECTOR_TRIGGER_BOTH) return "人か信号が入ったら";
  return "何もしない";
}

const SELECTOR_TRIGGER_CHOICES = [
  { value: SELECTOR_TRIGGER_OFF, label: "何もしない" },
  { value: SELECTOR_TRIGGER_NEAR, label: "人が入ったら" },
  { value: SELECTOR_TRIGGER_REDSTONE, label: "信号が入ったら" },
  { value: SELECTOR_TRIGGER_BOTH, label: "人か信号が入ったら" },
];

/**
 * 選曲装置を素手で右クリックしたときの画面。
 *
 * 繋ぎ方はスピーカーたちと同じ（リモコンで右クリック）。違うのは、ここが
 * **繋ぎ先へ出す指示**（曲・動作・発火・範囲）まで持つところ。
 *
 * ジングル装置の画面と作りを揃えてある（曲を選ぶ導線・閉じ方・戻り方）。
 * 並べる順は「何を・どうする・いつ」で、繋ぎ先は本文に出す。
 */
export async function openSelectorMenu(player, dimension, location, catalog) {
  const key = getBlockLink(DP_SELECTOR_LINK_PREFIX, dimension.id, location);
  const songId = getSelectorSongId(dimension.id, location);
  const song = resolveSong(catalog, songId);
  const action = getSelectorAction(dimension.id, location);
  const trigger = getSelectorTrigger(dimension.id, location);
  const radius = getSelectorRadius(dimension.id, location);

  // 「まだ決めていない」と「決めたが曲が消えた」は別物（ジングル装置と同じ言い分け）。
  let songValue;
  if (!songId) songValue = "§7未設定";
  else if (!song) songValue = "§7(この曲は見つかりません)";
  else songValue = song.displayName;

  const head = key
    ? linkedTargetBody(key).body
    : "繋ぎ先: §c未設定\n" +
      "§7リモコンを持ってこの選曲装置を右クリックすると、" +
      "リモコンが操作している台に繋がります。";

  const buttons = [
    { id: "song", label: `曲: ${songValue}` },
    { id: "action", label: `動作: ${selectorActionLabel(action)}` },
    { id: "trigger", label: `発火: ${selectorTriggerLabel(trigger)}` },
    { id: "radius", label: `人を見る範囲: ${radius} ブロック` },
  ];
  if (songId) buttons.push({ id: "clear", label: "§c曲の割り当てを消す" });
  if (key) buttons.push({ id: "unlink", label: "§c リンクを解除" });
  buttons.push({ id: "back", label: "閉じる" });

  const chosen = await showButtons(player, {
    title: SELECTOR_TITLE,
    body:
      `${head}\n` +
      "§7発火すると、繋ぎ先の台にここで決めた指示を出します。\n" +
      "§7繋ぎ先と発火の両方を決めるまでは何も起きません。",
    buttons,
  });
  if (!chosen || chosen.id === "back") return;

  const reopen = () => openSelectorMenu(player, dimension, location, catalog);

  if (chosen.id === "unlink") {
    setBlockLink(DP_SELECTOR_LINK_PREFIX, dimension.id, location, undefined);
    player.sendMessage("§7選曲装置のリンクを解除しました。");
    await reopen();
    return;
  }

  if (chosen.id === "clear") {
    setSelectorSongId(dimension.id, location, undefined);
    player.sendMessage("§7選曲装置の曲を消しました。");
    await reopen();
    return;
  }

  if (chosen.id === "song") {
    // 「戻る」で抜けた場合は pickSongForPlaylist 側が reopen を呼ぶ。
    const picked = await pickSongForPlaylist(player, catalog, reopen);
    if (!picked) return;
    setSelectorSongId(dimension.id, location, picked.id);
    player.sendMessage(`§a選曲装置に「${picked.displayName}」を割り当てました。`);
    await reopen();
    return;
  }

  if (chosen.id === "action") {
    const next = await askChoice(
      player,
      "動作\n" +
        "§7「曲を鳴らす」は、ここで選んだ曲を繋ぎ先の台で鳴らします。\n" +
        "§7「止める」と「次の曲へ」は曲を選ばなくても使えます。",
      SELECTOR_ACTION_CHOICES,
      action
    );
    if (next !== undefined) {
      setSelectorAction(dimension.id, location, next);
      player.sendMessage(`§a選曲装置の動作を「${selectorActionLabel(next)}」にしました。`);
    }
    await reopen();
    return;
  }

  if (chosen.id === "radius") {
    const value = await askSelectorRadius(player, radius);
    if (value !== undefined) {
      const next = setSelectorRadius(dimension.id, location, value);
      player.sendMessage(`§a選曲装置が人を見る範囲を ${next} ブロックにしました。`);
      previewRadius(dimension, location, next);
    }
    await reopen();
    return;
  }

  const next = await askChoice(
    player,
    "発火\n" +
      "§7「人が入ったら」は、見る範囲に誰かが入った瞬間に 1 回だけです" +
      "（居続けても繰り返しません）。\n" +
      "§7「信号が入ったら」はレッドストーンの信号が入った瞬間です。",
    SELECTOR_TRIGGER_CHOICES,
    trigger
  );
  if (next !== undefined) {
    setSelectorTrigger(dimension.id, location, next);
    player.sendMessage(`§a選曲装置の発火を「${selectorTriggerLabel(next)}」にしました。`);
  }
  await reopen();
}

// --- ジングル装置 -----------------------------------------------------------------

/**
 * ジングル装置を素手で右クリックしたときの画面。
 *
 * 台とは無関係に単体で動く。BGM を止めずに上へ重ねて 1 回だけ鳴らすので、
 * ここに「停止」も「ループ」も無い（止める対象がそもそも無い）。
 */
export async function openJingleMenu(player, dimension, location, catalog) {
  const songId = getJingleSongId(dimension.id, location);
  const song = resolveSong(catalog, songId);
  const radius = getJingleRadius(dimension.id, location);
  const trigger = getJingleTrigger(dimension.id, location);

  // 「まだ決めていない」と「決めたが曲が消えた」は別物（条件の画面と同じ言い分け）。
  let songValue;
  if (!songId) songValue = "§7未設定";
  else if (!song) songValue = "§7(この曲は見つかりません)";
  else songValue = song.displayName;

  const buttons = [
    { id: "song", label: `曲: ${songValue}` },
    { id: "radius", label: `鳴る範囲: ${radius} ブロック` },
    { id: "trigger", label: `発火: ${jingleTriggerLabel(trigger)}` },
  ];
  if (songId) buttons.push({ id: "clear", label: "§c曲の割り当てを消す" });
  buttons.push({ id: "back", label: "閉じる" });

  const chosen = await showButtons(player, {
    title: JINGLE_TITLE,
    body:
      "BGM を止めずに、短い音を 1 回だけ重ねて鳴らします。\n" +
      "§7曲と発火の両方を決めるまでは鳴りません。",
    buttons,
  });
  if (!chosen || chosen.id === "back") return;

  const reopen = () => openJingleMenu(player, dimension, location, catalog);

  if (chosen.id === "clear") {
    setJingleSongId(dimension.id, location, undefined);
    player.sendMessage("§7ジングル装置の曲を消しました。");
    await reopen();
    return;
  }

  if (chosen.id === "song") {
    // 「← 戻る」で抜けた場合は pickSongForPlaylist 側が reopen を呼ぶ。
    const picked = await pickSongForPlaylist(player, catalog, reopen);
    if (!picked) return;
    setJingleSongId(dimension.id, location, picked.id);
    player.sendMessage(`§aジングル装置に「${picked.displayName}」を割り当てました。`);
    await reopen();
    return;
  }

  if (chosen.id === "radius") {
    const value = await askJingleRadius(player, radius);
    if (value !== undefined) {
      const next = setJingleRadius(dimension.id, location, value);
      player.sendMessage(`§aジングル装置の鳴る範囲を ${next} ブロックにしました。`);
      previewRadius(dimension, location, next);
    }
    await reopen();
    return;
  }

  const next = await askChoice(
    player,
    "発火\n" +
      "§7「人が入ったら」は、鳴る範囲に誰かが入った瞬間に 1 回だけ鳴ります" +
      "（居続けても鳴り続けません）。\n" +
      "§7「信号が入ったら」はレッドストーンの信号が入った瞬間です。",
    JINGLE_TRIGGER_CHOICES,
    trigger
  );
  if (next !== undefined) {
    setJingleTrigger(dimension.id, location, next);
    player.sendMessage(`§aジングル装置の発火を「${jingleTriggerLabel(next)}」にしました。`);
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
  buttons.push({ id: "back", label: "戻る" });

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
 * 最近かけた曲から選ぶ。新しい順。お気に入りと同じ作りで、違いは
 * 「外す」が無いこと（勝手に溜まるものを手で消させても、次に鳴らせば戻る）。
 * 連続再生の対象はお気に入りと同じ理由で渡さない。
 */
async function openHistoryMenu(player, dimension, location, catalog, mode, openRoot) {
  // パックを作り直して消えた曲は落とす。そのまま鳴らすと未定義のサウンドイベントになる。
  const ids = getHistorySongIds(player);
  const songs = resolveFavorites(catalog, ids);

  if (songs.length === 0) {
    player.sendMessage("§7最近かけた曲はまだありません。");
    if (openRoot) await openRoot();
    return;
  }

  const buttons = songs.map((song) => ({ id: "song", song, label: song.displayName }));
  buttons.push({ id: "back", label: "戻る" });

  const chosen = await showButtons(player, {
    body: `最近かけた曲（新しい順・${songs.length} 曲）`,
    buttons,
  });
  if (!chosen) return;
  if (chosen.id === "back") {
    if (openRoot) await openRoot();
    return;
  }
  chooseSong(player, dimension, location, mode, chosen.song);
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
        "「お気に入りに追加」で登録できます。"
    );
    if (openRoot) await openRoot();
    return;
  }

  const buttons = songs.map((song) => ({ id: "song", song, label: `${song.displayName}` }));
  buttons.push({ id: "back", label: "戻る" });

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
      { id: "play", label: "再生" },
      { id: "remove", label: "お気に入りから外す" },
      { id: "back", label: "戻る" },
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
    buttons.unshift({ id: "search", label: "曲を名前で探す" });
  }
  if (getFavoriteSongIds(player).length > 0) {
    buttons.unshift({ id: "favorites", label: "お気に入りから選ぶ" });
  }
  // 1 曲でも履歴があるときだけ、先頭に出す。
  if (getHistorySongIds(player).length > 0) {
    buttons.unshift({ id: "history", label: "最近かけた曲" });
  }
  buttons.push({ id: "back", label: "戻る" });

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
  if (chosen.id === "history") {
    await openHistoryMenu(player, dimension, location, catalog, mode, openRoot);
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
  buttons.push({ id: "back", label: "戻る" });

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
