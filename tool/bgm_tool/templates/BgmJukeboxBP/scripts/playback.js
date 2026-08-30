// 再生・停止まわり。仕様書 FR-4〜FR-8 と 6-1〜6-3、6-7、6-8 の実装。
//
// 役割分担（6-2）:
//   ジュークボックス型 = /playsound をブロック座標起点・@a[r=16] で実行（距離減衰あり）
//   個人BGM型         = /music を操作プレイヤーのコンテキストで実行（クライアントローカル）
//
// コマンド文字列を組み立てる関数は副作用を持たない純関数として export している。
// ゲーム外テストハーネス（tools/harness）がここを直接叩いて AC-10〜AC-12 を検証する。

import { system } from "@minecraft/server";
import {
  BLOCK_ID,
  JUKEBOX_RADIUS,
  FADE_SECONDS,
  REPLAY_COOLDOWN_TICKS,
  TICKS_PER_SECOND,
  LOOP_CHECK_INTERVAL_TICKS,
  SOLO_MODE_PLAYSOUND,
  PLAYLIST_SEQUENCE,
  PLAYLIST_SHUFFLE,
  PLAYLIST_CUSTOM,
  PLAYLIST_CUSTOM_SHUFFLE,
  blockKey,
} from "./constants.js";
import {
  setJukeboxLastSong,
  setSoloLastSong,
  getJukeboxLastSoundEvent,
  clearJukeboxMemory,
} from "./memory.js";
import {
  getJukeboxVolume,
  getSoloVolume,
  getSoloMode,
  getJukeboxLoopMode,
  getSoloLoopMode,
  getJukeboxRadius,
  getPlaylistMode,
  getPlaylistSongIds,
  usesCustomPlaylist,
  resolvePlaylist,
  resolveLoop,
  clearJukeboxSettings,
  effectiveVolume,
  popQueueSongId,
} from "./settings.js";

/**
 * カタログの参照。プレイリスト（自分で組んだ曲順）を曲の実体に直すのに使う。
 *
 * **ここだけ外から渡す形にしてある。** 曲の終わりに毎回読み直すので、
 * 鳴らし始めた時点の曲順を持ち回るのではなく、その場でカタログと
 * 突き合わせる必要がある（曲を入れ替えた直後でも次の曲から反映される）。
 * playback.js に import させると、コマンド組み立ての純関数だけを叩いている
 * ゲーム外テストがカタログまで用意する羽目になるので、注入にした。
 */
let catalogRef = undefined;

export function setCatalog(catalog) {
  catalogRef = catalog;
}

/**
 * 予約待ち行列の先頭を取り出して曲の実体に直す。
 *
 * **プレイリスト・ループより優先する。** 「次にこの曲を差し込みたい」という
 * その場限りの意思のほうが、恒常的な連続再生の設定より重い。
 * 曲が消えていた場合（パックを作り直した）は黙って読み飛ばし、次の1件を試す
 * （行列に無効な id が挟まったまま止まらないように）。
 */
export function popQueuedSong(dimensionId, location) {
  if (!catalogRef) return undefined;
  for (let guard = 0; guard < 8; guard++) {
    const id = popQueueSongId(dimensionId, location);
    if (id === undefined) return undefined;
    const song = catalogRef.songsById.get(id);
    if (song) return song;
  }
  return undefined;
}

/** このブロックで次に流すべき曲の並び。custom 系ならプレイリストを見る。 */
export function playlistFor(dimensionId, location, mode, fallback) {
  if (!usesCustomPlaylist(mode)) return fallback;
  if (!catalogRef) return fallback;
  const resolved = resolvePlaylist(catalogRef, getPlaylistSongIds(dimensionId, location));
  // 空なら従来どおりに倒す。プレイリストを組まずにモードだけ変えた人が
  // 「鳴らして戻ってこない」状態にならないようにする。
  return resolved.length > 0 ? resolved : fallback;
}

// --- コマンド組み立て（純関数） --------------------------------------------

/** コマンド引数用の数値整形。整数でも小数点以下を1桁残して意図を読み取りやすくする。 */
export function formatNumber(value) {
  const rounded = Math.round(value * 1000) / 1000;
  return Number.isInteger(rounded) ? rounded.toFixed(1) : String(rounded);
}

function blockCenter(location) {
  return {
    x: Math.floor(location.x) + 0.5,
    y: Math.floor(location.y) + 0.5,
    z: Math.floor(location.z) + 0.5,
  };
}

/** 半径 JUKEBOX_RADIUS 以内のプレイヤーだけを対象にするセレクタ。 */
function radiusSelector(location, radius) {
  const c = blockCenter(location);
  return `@a[x=${c.x},y=${c.y},z=${c.z},r=${radius}]`;
}

/**
 * 到達半径をコマンドの音量引数に換算する。
 *
 * `/playsound` の音量引数は「聞こえる距離」を決めるもので、既定の 1.0 が
 * おおよそ 16 ブロックにあたる。半径を広げたいときはここを 2.0 / 4.0 と上げる
 * （近くで聞いたときの音量は sound_definitions 側の volume で決まるので、
 *  ここを上げても「うるさくなる」のではなく「遠くまで届く」だけ）。
 * セレクタの r も同じ半径にそろえないと、コマンドが届かない人が出る。
 */
export function radiusScale(radius) {
  return (radius > 0 ? radius : JUKEBOX_RADIUS) / JUKEBOX_RADIUS;
}

/**
 * FR-4 ジュークボックス型。
 * 到達範囲はセレクタの r と音量引数の両方で決める（6-1 / AC-3）。
 */
export function buildPlaySoundCommand(soundEvent, location, volume, radius = JUKEBOX_RADIUS) {
  const c = blockCenter(location);
  const level = volume * radiusScale(radius);
  return (
    `playsound ${soundEvent} ${radiusSelector(location, radius)} ` +
    `${c.x} ${c.y} ${c.z} ${formatNumber(level)} 1.0 0.0`
  );
}

/** FR-6 ジュークボックス型の停止。対象範囲は再生時と同じ 16 ブロック。 */
export function buildStopSoundCommand(soundEvent, location, radius = JUKEBOX_RADIUS) {
  return `stopsound ${radiusSelector(location, radius)} ${soundEvent}`;
}

/**
 * FR-4 / FR-8 個人BGM型。fadeSeconds は固定 2.0（6-7 / AC-12）、
 * loop 曲は repeatMode に loop を渡してネイティブにループさせる（AC-10）。
 */
export function buildMusicPlayCommand(soundEvent, volume, loop) {
  return (
    `music play ${soundEvent} ${formatNumber(volume)} ` +
    `${formatNumber(FADE_SECONDS)} ${loop ? "loop" : "play_once"}`
  );
}

/** FR-6 個人BGM型の停止。こちらも fadeSeconds は固定 2.0。 */
export function buildMusicStopCommand() {
  return `music stop ${formatNumber(FADE_SECONDS)}`;
}

/**
 * 個人BGM型の代替経路（`/music` が効かない環境向け）。
 *
 * 操作したプレイヤーのコンテキストで実行する前提で、`@s` と `~ ~ ~` を使う。
 * 最後の minimumVolume に音量と同じ値を渡すのが肝で、こうすると距離による
 * 減衰がかからず、本人にだけ一定の音量で鳴り続ける（= 位置を持たない BGM になる）。
 */
export function buildSoloPlaySoundCommand(soundEvent, volume) {
  const level = formatNumber(volume);
  return `playsound ${soundEvent} @s ~ ~ ~ ${level} 1.0 ${level}`;
}

/** 代替経路で鳴らした音を本人だけ止める。 */
export function buildSoloStopSoundCommand(soundEvent) {
  return `stopsound @s ${soundEvent}`;
}

// --- 再生状態 ---------------------------------------------------------------

/**
 * ジュークボックス型のループタイマーハンドル。5.2 のとおりメモリ上のみで保持し、
 * ワールド再読み込み・スクリプト再起動では引き継がない。
 * key -> { songId, soundEvent, timer }
 */
const active = new Map();

/** key -> 直近に再生要求を受け付けたティック（FR-11 の連打判定用）。 */
const lastRequestTick = new Map();

/**
 * 経過時間の測り方。
 *
 * ループの再生し直しは「曲が終わった実時間」に合わせたいが、`system.runTimeout` が
 * 数えるのはティックで、サーバーが重いとティックは実時間より遅れる。
 * 実行環境に `Date` があればそちらを基準にし、無ければティック換算にフォールバックする。
 * テストからは差し替えられるようにしてある（ハーネスはティックから時刻を作る）。
 */
let wallClockMs =
  typeof Date !== "undefined" && typeof Date.now === "function" ? () => Date.now() : () => undefined;

/** テスト用。時刻の取得方法を差し替える。 */
export function setWallClockForTesting(fn) {
  wallClockMs = fn;
}

/**
 * コマンド実行。A-3 のとおり、未再生時に stopsound / music stop を撃っても
 * エラーで処理を止めない。ただし失敗した事実は握りつぶさず、呼び出し側が
 * プレイヤーへ知らせられるよう結果を返す。
 */
function tryRun(runner, command) {
  try {
    runner.runCommand(command);
    return { ok: true, command };
  } catch (err) {
    console.warn(`[bgmjb] コマンド失敗: ${command} (${err})`);
    return { ok: false, command, error: String(err) };
  }
}

function cancelTimer(key) {
  const entry = active.get(key);
  if (entry && entry.timer !== undefined) {
    system.clearRun(entry.timer);
    entry.timer = undefined;
  }
}

/**
 * その時点で範囲内にいるプレイヤーを記録に足す。
 *
 * 停止を `@a[r=...]` だけで撃つと、**鳴っている最中に範囲外へ出た人に届かない**。
 * その人のクライアントでは音源が生きたままなので、戻ってきたら止めたはずの曲が
 * 聞こえる。かといって停止だけ広い半径にすると、同じ曲を鳴らしている別の
 * ジュークボックスまで巻き添えで止めてしまう。
 * そこで「一度でも範囲内にいた人」を覚えておき、その人には `@s` で個別に止める。
 *
 * `getPlayers` が使えない環境では黙って諦める（従来どおり半径での停止だけになる）。
 */
function collectListeners(dimension, location, radius, listeners) {
  if (!listeners) return;
  try {
    if (typeof dimension.getPlayers !== "function") return;
    const players = dimension.getPlayers({ location: blockCenter(location), maxDistance: radius });
    for (const player of players) listeners.add(player);
  } catch (err) {
    // 取れないだけなら停止の精度が落ちるだけで、鳴らす側には影響しない。
  }
}

/** 記録しておいた聞き手それぞれに、本人のコンテキストで停止を撃つ。 */
function stopForListeners(listeners, soundEvent) {
  if (!listeners || !soundEvent) return;
  for (const player of listeners) {
    // ログアウト済みのプレイヤーオブジェクトは例外になるので tryRun で握る。
    tryRun(player, buildSoloStopSoundCommand(soundEvent));
  }
}

/**
 * その場所で鳴っている音を止める。
 * 半径で撃つぶんと、覚えている聞き手それぞれに撃つぶんの両方。
 */
function stopSoundAt(dimension, location, soundEvent, radius, listeners) {
  if (!soundEvent) return;
  tryRun(dimension, buildStopSoundCommand(soundEvent, location, radius));
  stopForListeners(listeners, soundEvent);
}

function startJukebox(dimension, location, song, playlist) {
  const key = blockKey(dimension.id, location);
  cancelTimer(key);

  const radius = getJukeboxRadius(dimension.id, location);

  // **掛け直す前に必ず前の曲を止める。**
  // `/playsound` は同じ対象に何重にでも音を積めるので、止めずに次を鳴らすと
  // 2 曲が同時に聞こえる。マルチで 1 台のジュークボックスを複数人が触ると
  // これが「混線」として表面化する（後から押した人の曲に差し替わらない）。
  // ループの掛け直しでも、曲の長さの見積もりが実尺より短ければ同じことが起きる。
  //
  // 直前に鳴らしたイベント名はメモリ上の再生状態から取る。ワールド再読み込みで
  // 消えている場合はワールド動的プロパティに残した名前で代用する。
  const previous = active.get(key);
  const playing = previous
    ? previous.soundEvent
    : getJukeboxLastSoundEvent(dimension.id, location);
  if (playing) {
    stopSoundAt(dimension, location, playing, radius, previous && previous.listeners);
  }

  // 曲データの音量に、ゲーム内で設定されたブロックごとの音量を掛ける。
  const volume = effectiveVolume(song.volume, getJukeboxVolume(dimension.id, location));

  // 音量 0% は「鳴らさない」。段階ぶんのイベントに 0% は用意していないので、
  // ここを通すと素のイベント（=最大音量の定義）にコマンド音量 0 を渡す形になり、
  // 他の段階と別の経路になってしまう。止めた状態にして終わる。
  if (volume <= 0) {
    active.delete(key);
    return { played: false, reason: "muted" };
  }

  const resolved = resolveVolumeEvent(song.volumeEvents, song.soundEvent, volume);
  tryRun(
    dimension,
    buildPlaySoundCommand(resolved.soundEvent, location, resolved.commandVolume, radius)
  );

  const entry = {
    songId: song.id,
    soundEvent: resolved.soundEvent,
    timer: undefined,
    radius,
    // 連続再生の対象（メモリ上のみ。ワールド再読み込みで単曲に戻る）。
    playlist: playlist || (previous ? previous.playlist : undefined),
    listeners: new Set(),
    startedAtMs: wallClockMs(),
    startedAtTick: system.currentTick,
  };
  active.set(key, entry);
  collectListeners(dimension, location, radius, entry.listeners);

  // 鳴っているあいだは短い間隔で見張る。役目は 3 つ:
  //   1. 6-3: /playsound には繰り返し再生のパラメータが無いので、
  //      duration_seconds 経過後に自前で撃ち直す（ループ・連続再生）
  //   2. ブロックが消えていないかの確認。破壊イベントの飛ばない
  //      /setblock や /fill でも、鳴り残さずに止められるようにする
  //   3. 範囲内にいるプレイヤーの記録（停止を確実に届けるため）
  scheduleWatch(dimension, location, song, key, entry);
  return { played: true };
}

/**
 * 連続再生で次に鳴らす曲。
 * @returns {object|undefined} 次の曲。連続再生でなければ undefined。
 */
export function pickNextSong(playlist, currentSongId, mode, random = Math.random) {
  if (!playlist || playlist.length === 0) return undefined;
  if (mode === PLAYLIST_SHUFFLE || mode === PLAYLIST_CUSTOM_SHUFFLE) {
    if (playlist.length === 1) return playlist[0];
    // 同じ曲が続くと「止まった」ように見えるので、今の曲は候補から外す。
    const candidates = playlist.filter((s) => s.id !== currentSongId);
    return candidates[Math.min(candidates.length - 1, Math.floor(random() * candidates.length))];
  }
  if (mode === PLAYLIST_SEQUENCE || mode === PLAYLIST_CUSTOM) {
    const index = playlist.findIndex((s) => s.id === currentSongId);
    return playlist[(index < 0 ? 0 : index + 1) % playlist.length];
  }
  return undefined;
}

/** 曲の終わりまであと何秒か。負の値は「もう過ぎている」。 */
function remainingSeconds(entry, song) {
  const now = wallClockMs();
  if (now !== undefined && entry.startedAtMs !== undefined) {
    return song.durationSeconds - (now - entry.startedAtMs) / 1000;
  }
  // 時刻が取れない環境ではティック換算で代用する。
  const elapsedTicks = system.currentTick - entry.startedAtTick;
  return song.durationSeconds - elapsedTicks / TICKS_PER_SECOND;
}

function scheduleWatch(dimension, location, song, key, entry) {
  const remaining = remainingSeconds(entry, song);
  const remainingTicks = Math.max(1, Math.round(remaining * TICKS_PER_SECOND));
  // 残りが長くても最大 LOOP_CHECK_INTERVAL_TICKS で一度起きて測り直す。
  // これでティックが実時間より遅れていても、遅れがその間隔ぶんまでに収まる。
  const waitTicks = Math.min(remainingTicks, LOOP_CHECK_INTERVAL_TICKS);

  entry.timer = system.runTimeout(() => {
    const current = active.get(key);
    if (current !== entry) return; // 別の曲に差し替わっている
    entry.timer = undefined;

    // 7-3 / AC-6: ブロックが無くなっていたらループを続けない。
    // 破壊イベントを取りこぼした場合（爆発・チャンクのアンロード等）の保険でもある。
    //
    // **「壊れた」と「チャンクが読み込まれていなくて判定できない」は別物**（main.js の
    // isJukeboxAt / pollRedstone と同じ区別）。プレイヤーが動作チャンクの外に出ると
    // getBlock は失敗するが、それだけでブロックが消えたことにはならない。ここを混同すると
    // 範囲外に出ただけで再生状態が消え、戻ってきても何も再開しなくなる。
    let block;
    try {
      block = dimension.getBlock(location);
    } catch (err) {
      block = undefined;
    }
    if (block === undefined) {
      // 判定できないだけ。状態はそのまま維持し、次の間隔でもう一度確かめる。
      scheduleWatch(dimension, location, song, key, entry);
      return;
    }
    if (block.typeId !== BLOCK_ID) {
      // 破壊イベント経由なら onJukeboxRemoved が既に止めているが、
      // /setblock や /fill で消された場合はここが最初の気づきどころなので、
      // 鳴っている音もここで止める（タイマーを止めるだけだと 1 曲ぶん鳴り残る）。
      active.delete(key);
      stopSoundAt(dimension, location, entry.soundEvent, entry.radius, entry.listeners);
      return;
    }

    // 鳴っているあいだ範囲内にいた人を覚えておく（停止を確実に届けるため）。
    collectListeners(dimension, location, entry.radius, entry.listeners);

    if (remainingSeconds(entry, song) > 0.05) {
      scheduleWatch(dimension, location, song, key, entry);
      return;
    }

    // レッドストーン信号が切れたが「最後まで鳴らす」設定で見送っていた場合、
    // ここまで来て初めて曲が終わる。予約・連続再生・ループより優先して畳む。
    if (entry.stopAtEnd) {
      active.delete(key);
      return;
    }

    // 予約待ちの曲があれば、連続再生の設定より先にそちらを鳴らす。
    const queued = popQueuedSong(dimension.id, location);
    if (queued) {
      startJukebox(dimension, location, queued, entry.playlist);
      setJukeboxLastSong(dimension.id, location, queued.id, lastSoundEventOf(key, queued));
      return;
    }

    // 連続再生が有効なら次の曲へ。ループ設定より優先する
    // （「カテゴリを順番に」を選んでいるのに同じ曲を繰り返しても意味がない）。
    const playlistMode = getPlaylistMode(dimension.id, location);
    // 曲順は**曲の切れ目で読み直す**。鳴らしている最中に組み替えても、
    // 次の曲からちゃんと反映される。
    const upcoming = playlistFor(dimension.id, location, playlistMode, entry.playlist);
    const next = pickNextSong(upcoming, entry.songId, playlistMode);
    if (next) {
      startJukebox(dimension, location, next, upcoming);
      setJukeboxLastSong(dimension.id, location, next.id, lastSoundEventOf(key, next));
      return;
    }

    // ループするかは曲の切れ目で読み直す。こうすると再生中に設定を変えても
    // 「次の切れ目から」効く（鳴っている曲を途中で切らない）。
    if (resolveLoop(song.loop, getJukeboxLoopMode(dimension.id, location))) {
      startJukebox(dimension, location, song, entry.playlist);
      return;
    }
    // ループしない曲は鳴り終わったので、見張りも状態も畳む。
    active.delete(key);
  }, waitTicks);
}

/**
 * FR-4 ジュークボックス型の再生要求。常に後着優先で、既存のループタイマーを止めて
 * 新しい曲に差し替える（鳴っていた音は startJukebox が止める）。
 *
 * FR-11 / 6-8 の「1 秒未満の連打は無視」は**同じプレイヤーからの要求だけ**に効かせる。
 * ブロック単位で効かせると、マルチで 2 人が続けて操作したときに後の人の操作が
 * 黙って捨てられ、「押しても反応しない」になる。連打よけが防ぎたいのは
 * 1 人の二重押しなので、人ごとに数えれば足りる。
 *
 * @param player 操作したプレイヤー（省略可。省略時は 1 つの枠を共有する）
 * @returns {{played: boolean, reason?: string}}
 */
export function requestJukeboxPlay(block, song, player, playlist) {
  const dimension = block.dimension;
  const location = block.location;
  const key = blockKey(dimension.id, location);
  const requestKey = `${key}|${player && player.id ? player.id : ""}`;
  const now = system.currentTick;

  const last = lastRequestTick.get(requestKey);
  if (last !== undefined && now - last < REPLAY_COOLDOWN_TICKS) {
    return { played: false, reason: "cooldown" };
  }
  lastRequestTick.set(requestKey, now);

  const started = startJukebox(dimension, location, song, playlist);
  if (!started.played) return started; // 音量 0% など

  // 停止に使う名前は「実際に鳴らしたイベント」でなければならない。
  // 音量段階を使っていると素の名前とは別物になる（例 bgmjb.s1.v50）。
  setJukeboxLastSong(dimension.id, location, song.id, lastSoundEventOf(key, song));
  return { played: true };
}

/** いま鳴らしているイベント名（記録が無ければ曲の素の名前）。 */
function lastSoundEventOf(key, song) {
  const entry = active.get(key);
  return entry ? entry.soundEvent : song.soundEvent;
}

// --- 個人BGM型 --------------------------------------------------------------

/** playerId -> { songId, soundEvent, timer, startedAtMs, startedAtTick }（playsound 方式のみ） */
const soloActive = new Map();

function cancelSoloTimer(playerId) {
  const entry = soloActive.get(playerId);
  if (entry && entry.timer !== undefined) {
    system.clearRun(entry.timer);
    entry.timer = undefined;
  }
}

/** 個人BGM型で鳴らすサウンドイベント（非位置版。無ければ位置ありで代用）。 */
function soloEventOf(song) {
  return song.soloSoundEvent || song.soundEvent;
}

/**
 * 音量に応じて鳴らすサウンドイベントとコマンドの音量引数を決める。
 *
 * `/playsound` の音量引数は主に「聞こえる距離」を決めるもので、音量そのものは
 * sound_definitions 側の `volume` で決まる。段階ぶんのイベントが用意されていれば
 * そちらを選び、コマンドには 1.0 を渡す（こうすると音量を下げても半径 16 ブロックの
 * ままにできる）。用意されていない古いパックではコマンド引数に落とす。
 */
export function resolveVolumeEvent(events, baseEvent, volume) {
  const percent = Math.round(volume * 100);
  if (percent >= 100) {
    return { soundEvent: (events && events[100]) || baseEvent, commandVolume: 1 };
  }
  if (events && events[percent]) {
    return { soundEvent: events[percent], commandVolume: 1 };
  }
  return { soundEvent: baseEvent, commandVolume: volume };
}

function startSoloPlaysound(player, song, volume) {
  cancelSoloTimer(player.id);

  // ブロック側と同じ理由で、掛け直す前に前の音を止める（playback.js の
  // startJukebox の説明を参照）。ループの繋ぎ目で二重に鳴るのを防ぐ。
  const previous = soloActive.get(player.id);
  if (previous) {
    tryRun(player, buildSoloStopSoundCommand(previous.soundEvent));
  }

  const resolved = resolveVolumeEvent(song.soloVolumeEvents, soloEventOf(song), volume);
  const soundEvent = resolved.soundEvent;
  const result = tryRun(
    player,
    buildSoloPlaySoundCommand(soundEvent, resolved.commandVolume)
  );

  const entry = {
    songId: song.id,
    soundEvent,
    timer: undefined,
    startedAtMs: wallClockMs(),
    startedAtTick: system.currentTick,
  };
  soloActive.set(player.id, entry);

  const scheduleSoloWatch = () => {
    const remaining = remainingSeconds(entry, song);
    const waitTicks = Math.min(
      Math.max(1, Math.round(remaining * TICKS_PER_SECOND)),
      LOOP_CHECK_INTERVAL_TICKS
    );
    entry.timer = system.runTimeout(() => {
      if (soloActive.get(player.id) !== entry) return;
      entry.timer = undefined;
      if (remainingSeconds(entry, song) > 0.05) {
        scheduleSoloWatch();
        return;
      }
      if (resolveLoop(song.loop, getSoloLoopMode(player))) {
        startSoloPlaysound(player, song, volume);
        return;
      }
      soloActive.delete(player.id);
    }, waitTicks);
  };
  scheduleSoloWatch();

  return result;
}

/**
 * FR-4 個人BGM型の再生。
 *
 * **既定は `/playsound` を本人だけに距離減衰なしで鳴らす方式**（settings.js の
 * `DEFAULT_SOLO_MODE`）。仕様書 FR-4 / FR-8 は `/music play` と書いているが、実機で
 * 鳴らなかったため既定を入れ替えてある（理由は settings.js の DEFAULT_SOLO_MODE を参照）。
 * この方式ではループはブロック側と同じ自前タイマーで回す。
 * プレイヤーが再生方式を music に切り替えている場合だけ `/music play` を使い、
 * そのときはループをネイティブ任せにできるのでタイマーは張らない（FR-8）。
 *
 * @returns {{played: boolean, mode: string, command: string, error?: string}}
 */
export function playSolo(player, song) {
  const volume = effectiveVolume(song.volume, getSoloVolume(player));
  const mode = getSoloMode(player);

  // 音量 0% は「鳴らさない」（startJukebox と同じ理由）。鳴っていたものは止める。
  if (volume <= 0) {
    stopSolo(player);
    return { played: false, reason: "muted", mode, command: "" };
  }

  // 方式を切り替えたときに前の方式の音が残らないようにする。
  // /music は「直前の再生を自動的に置き換える」仕様（8章）なので、
  // music 方式のときに明示的な music stop は撃たない（余計なフェードが挟まるだけ）。
  const previous = soloActive.get(player.id);
  cancelSoloTimer(player.id);
  soloActive.delete(player.id);
  if (previous) {
    tryRun(player, buildSoloStopSoundCommand(previous.soundEvent));
  }
  if (mode === SOLO_MODE_PLAYSOUND) {
    tryRun(player, buildMusicStopCommand());
  }

  const loop = resolveLoop(song.loop, getSoloLoopMode(player));
  const musicEvent = resolveVolumeEvent(song.soloVolumeEvents, soloEventOf(song), volume);
  const result =
    mode === SOLO_MODE_PLAYSOUND
      ? startSoloPlaysound(player, song, volume)
      : tryRun(
          player,
          buildMusicPlayCommand(musicEvent.soundEvent, musicEvent.commandVolume, loop)
        );

  setSoloLastSong(player, song.id);
  return { played: result.ok, mode, command: result.command, error: result.error };
}

/** 個人BGM型の停止。両方式ぶんを撃つ（どちらで鳴らしたか分からなくても止まるように）。 */
export function stopSolo(player, soundEventHint) {
  const entry = soloActive.get(player.id);

  // どのイベントで鳴っているか分からない場合に備えて、
  // 位置あり版と非位置版の両方を止める（ワールド再読み込み後など）。
  const events = new Set();
  if (entry) events.add(entry.soundEvent);
  if (soundEventHint) {
    events.add(soundEventHint);
    if (soundEventHint.endsWith(".solo")) {
      events.add(soundEventHint.slice(0, -".solo".length));
    } else {
      events.add(`${soundEventHint}.solo`);
    }
  }

  cancelSoloTimer(player.id);
  soloActive.delete(player.id);

  for (const soundEvent of events) {
    tryRun(player, buildSoloStopSoundCommand(soundEvent));
  }
  return tryRun(player, buildMusicStopCommand());
}

/**
 * レッドストーン信号が切れたが「最後まで鳴らす」設定のとき、即座には止めず
 * 印だけ付ける。今の曲が終わる scheduleWatch の中で本当に停止する（上を参照）。
 * 何も鳴っていなければ何もしない（止めるものが無い）。
 */
export function markStopAtEnd(dimension, location) {
  const entry = active.get(blockKey(dimension.id, location));
  if (entry) entry.stopAtEnd = true;
}

/**
 * 曲が終わる前に信号が戻った場合に呼ぶ。印を取り消し、鳴っている曲を
 * 途切れさせずに続ける。
 */
export function cancelStopAtEnd(dimension, location) {
  const entry = active.get(blockKey(dimension.id, location));
  if (entry) entry.stopAtEnd = false;
}

/**
 * ジュークボックス型だけを止める（リモコンの「ジュークボックスを停止」）。
 *
 * ブロックそのものは要らない。壊された後でも鳴り残しを止められるよう、
 * ディメンションと座標さえあれば /stopsound を撃てるようにしてある。
 *
 * @returns {string|undefined} 止めたサウンドイベント名（分からなければ undefined）
 */
export function stopJukebox(dimension, location) {
  const key = blockKey(dimension.id, location);
  const entry = active.get(key);
  const soundEvent = entry ? entry.soundEvent : getJukeboxLastSoundEvent(dimension.id, location);
  const radius = entry ? entry.radius : getJukeboxRadius(dimension.id, location);

  cancelTimer(key);
  active.delete(key);

  stopSoundAt(dimension, location, soundEvent, radius, entry && entry.listeners);
  return soundEvent;
}

/**
 * FR-6 停止。モードを問わず /stopsound と /music stop の両方を毎回実行する。
 * stopsound に渡すサウンドイベント名は、メモリ上の再生状態が無ければ
 * ワールド動的プロパティに残した直前の名前を使う。
 */
export function stopAll(player, dimension, location) {
  const soundEvent = stopJukebox(dimension, location);
  stopSolo(player, soundEvent);
}

/** テスト・デバッグ用。あるプレイヤーの個人BGMで再生中の曲 id。 */
export function getActiveSoloSongId(playerId) {
  const entry = soloActive.get(playerId);
  return entry ? entry.songId : undefined;
}

/**
 * プレイヤーが抜けたときの後始末。
 *
 * これをやらないと、ループ再生中に退出した人のタイマーが回り続ける。
 * 相手はもう居ないので毎周コマンドが失敗し、警告を出しながら永久に残る
 * （人の出入りが多いサーバーほど溜まる）。
 *
 * 鳴っている音を止める必要は無い。クライアントは切断時に音を落とすし、
 * そもそも本人がもう居ないのでコマンドを送る先が無い。
 */
export function onPlayerLeft(playerId) {
  cancelSoloTimer(playerId);
  soloActive.delete(playerId);

  // ジュークボックス型の「聞き手」の記録からも外す。無効なプレイヤーオブジェクトを
  // 抱えたままだと、停止のたびに例外を握り潰すことになる。
  for (const entry of active.values()) {
    if (!entry.listeners) continue;
    for (const player of entry.listeners) {
      if (player && player.id === playerId) entry.listeners.delete(player);
    }
  }

  // 連打よけの枠も落とす。
  for (const requestKey of [...lastRequestTick.keys()]) {
    if (requestKey.endsWith(`|${playerId}`)) lastRequestTick.delete(requestKey);
  }
}

/**
 * 7-3: ブロックが壊されたらループを必ず止める。鳴っている音も同時に止める。
 * ブロックに紐づくワールド動的プロパティも残さず消す。
 */
export function onJukeboxRemoved(dimension, location) {
  const key = blockKey(dimension.id, location);
  const entry = active.get(key);
  const soundEvent = entry ? entry.soundEvent : getJukeboxLastSoundEvent(dimension.id, location);
  const radius = entry ? entry.radius : getJukeboxRadius(dimension.id, location);

  cancelTimer(key);
  active.delete(key);
  // 連打よけはプレイヤーごとに枠を持つので、このブロックのぶんをまとめて捨てる。
  for (const requestKey of [...lastRequestTick.keys()]) {
    if (requestKey === key || requestKey.startsWith(`${key}|`)) {
      lastRequestTick.delete(requestKey);
    }
  }

  stopSoundAt(dimension, location, soundEvent, radius, entry && entry.listeners);
  clearJukeboxMemory(dimension.id, location);
  clearJukeboxSettings(dimension.id, location);
}

/** テスト・デバッグ用。あるブロックで再生中の曲 id を返す。 */
export function getActiveSongId(dimensionId, location) {
  const entry = active.get(blockKey(dimensionId, location));
  return entry ? entry.songId : undefined;
}

/** テスト用。モジュール内の再生状態を初期化する。 */
export function resetPlaybackState() {
  for (const key of active.keys()) cancelTimer(key);
  active.clear();
  for (const playerId of soloActive.keys()) cancelSoloTimer(playerId);
  soloActive.clear();
  lastRequestTick.clear();
}
