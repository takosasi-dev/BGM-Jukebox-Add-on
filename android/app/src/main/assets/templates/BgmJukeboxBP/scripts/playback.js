// 再生・停止まわり。仕様書 FR-4〜FR-8 と 6-1〜6-3、6-7、6-8 の実装。
//
// 役割分担（6-2）:
//   ジュークボックス型 = /playsound をブロック座標起点・@a[r=16] で実行（距離減衰あり）
//   個人BGM型         = /music を操作プレイヤーのコンテキストで実行（クライアントローカル）
//
// コマンド文字列を組み立てる関数は副作用を持たない純関数として export している。
// ゲーム外テストハーネス（tools/harness）がここを直接叩いて AC-10〜AC-12 を検証する。

import { world, system } from "@minecraft/server";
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
  CONDITION_RAIN,
  CONDITION_DAY,
  CONDITION_NIGHT,
  CONDITION_COMBAT,
  CONDITION_UNDERGROUND,
  CONDITION_KEYS,
  SOLO_CONDITION_KEYS,
  COMBAT_RADIUS,
  MONSTER_FAMILY,
  UNDERGROUND_MAX_Y,
  SKY_RAY_MAX,
  NIGHT_START_TIME,
  NIGHT_END_TIME,
  MAX_RADIUS,
  PROGRESS_BAR_WIDTH,
  LABEL_Y_OFFSET,
  ENTITY_LABEL_ID,
  DP_AREA_LINK_PREFIX,
  DP_BROADCAST_LINK_PREFIX,
  DP_MUTE_LINK_PREFIX,
  PHASE_INTRO,
  PHASE_MAIN,
  LYRIC_HOLD_SECONDS,
  blockKey,
  parseBlockKey,
} from "./constants.js";
import {
  setJukeboxLastSong,
  setSoloLastSong,
  getJukeboxLastSoundEvent,
  clearJukeboxMemory,
  listSpeakersFor,
  listLinkedTo,
  bumpPlayCount,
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
  getSensorMode,
  isAreaMode,
  getConditionSongs,
  getSoloConditionSongs,
  getParticleEnabled,
  getPlayerJukeboxVolume,
  getSongGapSeconds,
  getLabelEnabled,
  getProgressEnabled,
  getLyricsEnabled,
  getJingleRadius,
  getJukeboxName,
} from "./settings.js";
import { pushHistory } from "./favorites.js";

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

/**
 * 時刻と天気から条件名を決める。**天気を時刻より先に見る**（雨の夜は「雨」）。
 * 空を見て分かる変化のほうが、プレイヤーにとって理由が分かりやすい。
 *
 * 純関数にしてあるのは、時刻も天気も版差で取れないことがあり、
 * 「取れなかった場合」をゲーム外テストから素直に作れるようにするため。
 */
export function conditionFor(timeOfDay, raining) {
  return pickCondition({ raining, timeOfDay }, [CONDITION_RAIN, CONDITION_NIGHT, CONDITION_DAY]);
}

/** 時刻だけから決まる条件。時刻が取れなければ undefined。 */
function timeCondition(timeOfDay) {
  if (typeof timeOfDay !== "number" || !Number.isFinite(timeOfDay)) return undefined;
  const t = ((timeOfDay % 24000) + 24000) % 24000;
  return t >= NIGHT_START_TIME && t < NIGHT_END_TIME ? CONDITION_NIGHT : CONDITION_DAY;
}

/**
 * 揃えた事実から条件をひとつ選ぶ。**`keys` の並びがそのまま優先順位**で、
 * 先に当てはまったものが勝つ（台とプレイヤーで選べる条件が違うので一覧を渡す形）。
 *
 * 純関数にしてあるのは、時刻も天気も敵も版差で取れないことがあり、
 * 「取れなかった場合」をゲーム外テストから素直に作れるようにするため。
 *
 * @param facts {combat, underground, raining, timeOfDay}
 */
export function pickCondition(facts, keys) {
  const source = facts || {};
  for (const key of keys) {
    if (key === CONDITION_COMBAT && source.combat) return key;
    if (key === CONDITION_UNDERGROUND && source.underground) return key;
    if (key === CONDITION_RAIN && source.raining) return key;
    if ((key === CONDITION_NIGHT || key === CONDITION_DAY) && timeCondition(source.timeOfDay) === key) {
      return key;
    }
  }
  return undefined;
}

function isRaining(dimension) {
  try {
    if (typeof dimension.getWeather !== "function") return false;
    const weather = dimension.getWeather();
    return weather === "Rain" || weather === "Thunder";
  } catch (err) {
    // 天気が取れないだけ。ほかの条件で判断する。
    return false;
  }
}

function readTimeOfDay() {
  try {
    return typeof world.getTimeOfDay === "function" ? world.getTimeOfDay() : undefined;
  } catch (err) {
    return undefined;
  }
}

/** その場所の近くに敵が居るか。取れない版では「居ない」に倒す（静かなほうが害が小さい）。 */
function hasMonstersNear(dimension, location) {
  if (!location || !dimension || typeof dimension.getEntities !== "function") return false;
  try {
    const found = dimension.getEntities({
      location,
      maxDistance: COMBAT_RADIUS,
      families: [MONSTER_FAMILY],
    });
    return found.length > 0;
  } catch (err) {
    return false;
  }
}

/**
 * 空が見えないか（地下・洞窟・屋内）。
 *
 * 本当に知りたいのは明るさではなく「空が見えるか」なので、真上へレイを飛ばして
 * 何かに当たれば屋根の下と判断する。レイが使えない版では高さで代用する
 * （代用だと屋内が拾えないが、判定できずに常に false よりはましな近似）。
 */
function isUnderground(dimension, location) {
  if (!location) return false;
  if (dimension && typeof dimension.getBlockFromRay === "function") {
    try {
      const hit = dimension.getBlockFromRay(
        { x: location.x, y: location.y + 1, z: location.z },
        { x: 0, y: 1, z: 0 },
        { maxDistance: SKY_RAY_MAX, includeLiquidBlocks: false, includePassableBlocks: false }
      );
      return hit !== undefined;
    } catch (err) {
      // レイが使えない版。下の高さで代用する。
    }
  }
  return location.y < UNDERGROUND_MAX_Y;
}

/** 今の条件。時刻も天気も敵も取れなければ undefined（＝条件による切り替えをしない）。 */
function currentCondition(dimension, location) {
  return pickCondition(
    {
      combat: hasMonstersNear(dimension, location),
      raining: isRaining(dimension),
      timeOfDay: readTimeOfDay(),
    },
    CONDITION_KEYS
  );
}

/**
 * 今の条件に割り当てられている曲。割り当てが無ければ undefined。
 * 消えた曲（パックを作り直した）は undefined 扱いにして、従来の動きへ落とす。
 */
export function conditionSongFor(dimension, location) {
  if (!catalogRef) return undefined;
  const assigned = getConditionSongs(dimension.id, location);
  // 何も割り当てていない台で毎回エンティティを数えるのは無駄なので先に抜ける。
  if (Object.keys(assigned).length === 0) return undefined;
  const condition = currentCondition(dimension, location);
  if (!condition || !assigned[condition]) return undefined;
  return catalogRef.songsById.get(assigned[condition]);
}

/**
 * 個人BGM の条件に割り当てられている曲。
 *
 * 台と違って**プレイヤーの位置と状態**で決まる。地下の条件がここでしか使えないのは
 * そのため（台は動かないので、その台にとっての「地下かどうか」は常に同じ値になる）。
 */
export function playerConditionSongFor(player) {
  if (!catalogRef || !player) return undefined;
  const assigned = getSoloConditionSongs(player);
  if (Object.keys(assigned).length === 0) return undefined;
  let dimension;
  let location;
  try {
    dimension = player.dimension;
    location = player.location;
  } catch (err) {
    return undefined;
  }
  const condition = pickCondition(
    {
      combat: hasMonstersNear(dimension, location),
      underground: isUnderground(dimension, location),
      raining: isRaining(dimension),
      timeOfDay: readTimeOfDay(),
    },
    SOLO_CONDITION_KEYS
  );
  if (!condition || !assigned[condition]) return undefined;
  return catalogRef.songsById.get(assigned[condition]);
}

/** そのカテゴリに入っている曲。カタログが無い・カテゴリが消えたなら undefined。 */
function categorySongsOf(categoryId) {
  if (!catalogRef || !Array.isArray(catalogRef.categories)) return undefined;
  if (typeof categoryId !== "string" || categoryId.length === 0) return undefined;
  for (const category of catalogRef.categories) {
    if (category && category.id === categoryId) return category.songs;
  }
  return undefined;
}

/**
 * このブロックで次に流すべき曲の並び。
 *
 *   custom 系          … 台に組んだプレイリスト（曲 id の並び）を曲の実体に直す
 *   sequence / shuffle … **今かかっている曲が入っているカテゴリ**をカタログから引く
 *
 * 🔴 **カテゴリは曲そのものが知っている（`song.categoryId`）。** だから連続再生の
 * 対象を別に覚えておく必要がない。鳴らし始めた時点の曲一覧を持ち回っていた頃は
 * ワールドを読み込み直すと連続再生が単曲に戻っていたが（`active` はメモリ上だけ、
 * レッドストーンや感知の経路は曲一覧を渡してこない）、曲から引けばその穴が閉じる。
 * **座標ごとにカテゴリ id を保存する手もあるが、記録を増やさずに済むほうを採った**
 * （保存するとパックを差し替えたときに宙に浮く id が残る）。
 *
 * `fallback`（呼び出し側が渡した曲一覧）に倒すのは、カタログが差し込まれていない・
 * カテゴリが消えたときだけ。そこも空なら `pickNextSong` が何も返さず単曲に倒れる。
 */
export function playlistFor(dimensionId, location, mode, fallback, song) {
  if (usesCustomPlaylist(mode)) {
    if (!catalogRef) return fallback;
    const resolved = resolvePlaylist(catalogRef, getPlaylistSongIds(dimensionId, location));
    // 空なら従来どおりに倒す。プレイリストを組まずにモードだけ変えた人が
    // 「鳴らして戻ってこない」状態にならないようにする。
    return resolved.length > 0 ? resolved : fallback;
  }
  if (mode === PLAYLIST_SEQUENCE || mode === PLAYLIST_SHUFFLE) {
    // **渡された曲一覧（曲を選んだときのカテゴリ）が先。**
    // 別のカテゴリの曲を予約で 1 曲挟んだだけで、以後の連続再生がそちらへ
    // 移ってしまわないようにする。README の予約の節が
    // 「予約を使い切ったら、それまでどおりの連続再生に戻る」と約束している。
    if (fallback && fallback.length > 0) return fallback;
    // 一覧が無いのは**ワールドを読み込み直した直後**（写しはメモリ上にしか無い）。
    // そのときだけ、今かかっている曲の所属カテゴリから引き直す。
    // これが無いと、入り直すたびに単曲へ戻って選び直しになる。
    const songs = categorySongsOf(song ? song.categoryId : undefined);
    if (songs && songs.length > 0) return songs;
  }
  return fallback;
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
 * ジュークボックス型を**そのプレイヤーひとりに**鳴らす。
 *
 * `buildPlaySoundCommand` との違いはセレクタだけで、音の性質は同じ（位置があり
 * 距離で減衰する）。一括で撃つ代わりに人ごとに撃つと、次の 3 つが同時に成り立つ:
 *   - 人ごとに違う音量段階を渡せる（自分だけ下げる）
 *   - 人ごとに違う座標から鳴らせる（一番近いスピーカー）
 *   - 誰に何のイベント名で鳴らしたかが分かるので、停止を取りこぼさない
 *
 * 本人のコンテキストで実行する前提。座標は `~` ではなく絶対座標を渡す
 * （プレイヤーの足元ではなく音源の位置から鳴らしたいため）。
 */
export function buildPlayerPlaySoundCommand(
  soundEvent,
  sourceLocation,
  volume,
  radius = JUKEBOX_RADIUS
) {
  // 音源はすでにブロック中心（x.5）で渡ってくるが、blockCenter は冪等なので
  // 生の座標を渡されても同じ結果になる。
  const c = blockCenter(sourceLocation);
  const level = volume * radiusScale(radius);
  return `playsound ${soundEvent} @s ${c.x} ${c.y} ${c.z} ${formatNumber(level)} 1.0 0.0`;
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

// --- イントロ→ループ -----------------------------------------------------------
//
// イントロを持つ曲は「イントロ → 本体」の 2 段で鳴る。ループの掛け直しは
// **本体だけ**を掛け直す（毎周イントロが鳴ると曲が伸びる）。
//
// 🔴 **イントロを鳴らすかは「どこから来たか」で決める。曲の id は見ない。**
// 「前の曲と同じ id なら飛ばす」にすると、同じ曲を選び直したときにイントロが
// 鳴らなくなる（逆に、ループの掛け直しでイントロが鳴ると曲が伸びる）。
// 判断は呼び出し側にあり、`startJukebox` は `options.skipIntro` で受け取るだけ。

/**
 * イントロが使える曲か。
 *
 * カタログ側（`catalog.js`）がイベント名と長さの片欠けを落としているので、
 * ここは念のための確認。**片方しか無い状態を通すと、鳴らない音を待って
 * 曲が始まらない**ので、疑わしければイントロ無しに倒す。
 */
function hasIntro(song) {
  return (
    typeof song.introSoundEvent === "string" &&
    song.introSoundEvent.length > 0 &&
    typeof song.introDurationSeconds === "number" &&
    song.introDurationSeconds > 0
  );
}

/**
 * その段で鳴らすサウンドイベントの一式。**本体の段では曲そのものを返す**ので、
 * 呼び出し側は段を気にせず同じ形（`soundEvent` / `volumeEvents` / `solo*`）を読める。
 * こうしておくと音量段階・エリア／位置ありの判定が 1 か所のままで済む。
 */
function phaseSound(song, phase) {
  if (phase !== PHASE_INTRO) return song;
  return {
    soundEvent: song.introSoundEvent,
    volumeEvents: song.introVolumeEvents,
    soloSoundEvent: song.introSoloSoundEvent || song.introSoundEvent,
    soloVolumeEvents: song.introSoloVolumeEvents,
  };
}

/** いま鳴っている段の長さ（秒）。イントロ中はイントロの実尺を見る。 */
function phaseDurationSeconds(entry, song) {
  if (entry && entry.phase === PHASE_INTRO && song.introDurationSeconds > 0) {
    return song.introDurationSeconds;
  }
  return song.durationSeconds;
}

// --- 歌詞（字幕） ----------------------------------------------------------------

/**
 * その経過秒に出す歌詞の行。**純関数**（ハーネスから直接叩く）。
 *
 * 出すのは `at <= 経過 < at + LYRIC_HOLD_SECONDS` かつ次の行の時刻を超えていない行。
 * 後ろから探しているので「次の行の時刻を超えていない」は自然に満たされる
 * （最後に見つかる行が、その時点で一番新しい行）。
 *
 * @param {Array<{at:number,text:string}>} lyrics 昇順（catalog.js が並べ替えている）
 * @returns {string|undefined} 出す行。出す行が無ければ undefined
 */
export function currentLyric(lyrics, elapsedSeconds) {
  if (!Array.isArray(lyrics) || lyrics.length === 0) return undefined;
  if (typeof elapsedSeconds !== "number" || !Number.isFinite(elapsedSeconds)) return undefined;
  for (let index = lyrics.length - 1; index >= 0; index--) {
    const line = lyrics[index];
    if (!line || typeof line.at !== "number" || elapsedSeconds < line.at) continue;
    // 次の行が遠いときに前の行が延々と残らないように、一定時間で消す。
    if (elapsedSeconds >= line.at + LYRIC_HOLD_SECONDS) return undefined;
    return line.text;
  }
  return undefined;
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
 *
 * **一度黙らせた人（`entry.muted`）は戻さない。** この曲のあいだ二度と鳴らないので、
 * 聞き手として数えるとバーや歌詞が出てスキップ投票の母数にも入ってしまう。
 */
function collectListeners(dimension, entry) {
  if (!entry.listeners) return;
  const targets = collectTargets(dimension, entry.sources, entry.range, entry.muteBox);
  if (!targets) return; // 取れないだけなら停止の精度が落ちるだけで、鳴らす側には影響しない。
  for (const player of targets.keys()) {
    if (entry.muted && entry.muted.has(player)) continue;
    // 鳴らし始めに撃った人は、そのとき渡したイベント名がすでに入っている。
    // 途中から範囲に入ってきた人には音が届いていないが、記録しておいても
    // 止めるときに空撃ちになるだけで害は無い（一括で撃つ経路の保険にもなる）。
    if (!entry.listeners.has(player)) entry.listeners.set(player, entry.soundEvent);
  }
}

/**
 * 箱の中へ入ってきた人を黙らせる。**止めるのは「その人に `@s` で」しかない**
 * （`/playsound` は撃ったら最後まで鳴り、位置を指定して止められない）ので、
 * 停止は `stopForListeners` の経路をそのまま通す。
 *
 * 🔴 **箱が変わるので、毎回引き直す。** 鳴らし始めた時点の写しを使い続けると、
 * 壊した標の箱が残る（2026-09-21 にスピーカーで実際に踏んだ形）。
 *
 * 止めた人は覚えておき、聞き手から外す。**同じ人に毎秒撃たない**ためと、
 * 出ても鳴り直さない以上その人はもう聞き手ではないため。
 */
function silenceInsideMuteBox(dimension, location, entry) {
  entry.muteBox = resolveMuteBox(dimension, location);
  if (!entry.muteBox || !entry.listeners) return;

  const leaving = new Map();
  for (const [player, soundEvent] of entry.listeners) {
    if (isMuted(player, entry.muteBox)) leaving.set(player, soundEvent);
  }
  if (leaving.size === 0) return;

  stopForListeners(leaving, entry.soundEvent);
  for (const player of leaving.keys()) {
    entry.muted.add(player);
    entry.listeners.delete(player);
  }
}

/**
 * 記録しておいた聞き手それぞれに、本人のコンテキストで停止を撃つ。
 *
 * **人ごとに鳴っているイベント名が違いうる**（自分だけ音量を下げていると
 * `bgmjb.s1.v50` のように別のイベントになる）ので、撃った名前をそのまま使う。
 */
function stopForListeners(listeners, fallbackEvent) {
  if (!listeners) return;
  for (const [player, soundEvent] of listeners) {
    const target = soundEvent || fallbackEvent;
    if (!target) continue;
    // ログアウト済みのプレイヤーオブジェクトは例外になるので tryRun で握る。
    tryRun(player, buildSoloStopSoundCommand(target));
  }
}

// --- 鳴る範囲 ------------------------------------------------------------------
//
// 台の範囲は 3 種類ある。**強いほうが勝つ**（拡声器 > エリア標 > 球）。
//
//   sphere … 従来どおりの半径。何も繋いでいない台
//   box    … エリア標を 2 個以上繋いだ台。標を全部囲む直方体
//   world  … 拡声器を繋いだ台。ディメンションを問わず全員
//
// **box と world は距離減衰なしで鳴らす。** 箱の隅まで同じ音量で届かないと
// 「部屋の形に合わせる」という目的を果たさないし、全体放送で遠い人に
// 聞こえないのでは意味がない。

/** 点の集まりを囲む直方体。点はブロック中心なので、半ブロックぶん広げて全体を含める。 */
export function boxOf(points) {
  const min = { x: Infinity, y: Infinity, z: Infinity };
  const max = { x: -Infinity, y: -Infinity, z: -Infinity };
  for (const point of points) {
    min.x = Math.min(min.x, point.x - 0.5);
    min.y = Math.min(min.y, point.y - 0.5);
    min.z = Math.min(min.z, point.z - 0.5);
    max.x = Math.max(max.x, point.x + 0.5);
    max.y = Math.max(max.y, point.y + 0.5);
    max.z = Math.max(max.z, point.z + 0.5);
  }
  return { min, max };
}

export function isInsideBox(location, box) {
  if (!location || !box) return false;
  return (
    location.x >= box.min.x &&
    location.x <= box.max.x &&
    location.y >= box.min.y &&
    location.y <= box.max.y &&
    location.z >= box.min.z &&
    location.z <= box.max.z
  );
}

/**
 * この台の鳴る範囲。
 *
 * エリア標も拡声器も、記録が読めない環境では黙って球に倒す
 * （範囲が狭まるだけで、鳴らなくなるよりはよい）。
 */
export function resolveRange(dimension, location) {
  const key = blockKey(dimension.id, location);

  try {
    if (listLinkedTo(DP_BROADCAST_LINK_PREFIX, key).length > 0) {
      // 全体放送。半径は「一括で撃つ経路」と停止コマンドのためだけに持つ。
      return { kind: "world", radius: MAX_RADIUS };
    }
  } catch (err) {
    // 拡声器が引けないだけ。次を見る。
  }

  try {
    // 別ディメンションの標は座標が同じでも別の場所。箱に混ぜない。
    const markers = listLinkedTo(DP_AREA_LINK_PREFIX, key).filter(
      (marker) => marker.dimensionId === dimension.id
    );
    // 1 個では箱にならないので従来どおりの球へ倒す（置き途中で鳴らなくならないように）。
    if (markers.length >= 2) {
      const box = boxOf(markers.map((marker) => blockCenter(marker.location)));
      const center = {
        x: (box.min.x + box.max.x) / 2,
        y: (box.min.y + box.max.y) / 2,
        z: (box.min.z + box.max.z) / 2,
      };
      // 中心から角までの距離。getPlayers はこの半径で引いてから箱で絞る。
      const radius = Math.ceil(
        Math.sqrt(
          Math.pow(box.max.x - center.x, 2) +
            Math.pow(box.max.y - center.y, 2) +
            Math.pow(box.max.z - center.z, 2)
        )
      );
      return { kind: "box", min: box.min, max: box.max, center, radius: Math.max(1, radius) };
    }
  } catch (err) {
    // エリア標が引けないだけ。球へ倒す。
  }

  return { kind: "sphere", radius: getJukeboxRadius(dimension.id, location) };
}

// --- 鳴らない範囲（消音標） --------------------------------------------------------
//
// エリア標の補集合。**鳴る範囲（`resolveRange`）とは別に持つ。** 一方は
// 「どこまで届くか」、もう一方は「どこで黙るか」で、強いほうが勝つ仕組みも共有しない。
// 記録も別の接頭辞一覧（`MUTE_BLOCK_KEY_PREFIXES`）で持っている。
//
// ⚠ **箱に入った人の音は止まるが、出ても鳴り直さない。** `/playsound` は途中から
// 鳴らせないので、鳴らし直すとその人の曲だけ頭に戻って他の人とずれる。
// 次の曲の切れ目で自然に戻る（2026-09-21 のスピーカー破壊と同じ割り切り）。

/**
 * この台に繋がっている消音標が作る直方体。**2 個未満なら箱にならないので undefined**
 * （エリア標が 1 個だと球に倒れるのと同じ流儀で、黙って無視する）。
 *
 * 記録が読めない環境でも undefined に倒す。**消音できないより、鳴らないほうが害が大きい。**
 */
export function resolveMuteBox(dimension, location) {
  let markers;
  try {
    // 別ディメンションの標は座標が同じでも別の場所。箱に混ぜない。
    markers = listLinkedTo(DP_MUTE_LINK_PREFIX, blockKey(dimension.id, location)).filter(
      (marker) => marker.dimensionId === dimension.id
    );
  } catch (err) {
    return undefined;
  }
  if (markers.length < 2) return undefined;
  return boxOf(markers.map((marker) => blockCenter(marker.location)));
}

/** その人が消音の箱の中に居るか。位置が読めない人は「外」に倒す（勝手に黙らせない）。 */
function isMuted(player, muteBox) {
  if (!muteBox) return false;
  try {
    return isInsideBox(player.location, muteBox);
  } catch (err) {
    return false;
  }
}

/** 消音の箱の中に居る人を対象から外す。 */
function dropMuted(targets, muteBox) {
  if (!muteBox) return targets;
  for (const player of [...targets.keys()]) {
    if (isMuted(player, muteBox)) targets.delete(player);
  }
  return targets;
}

/**
 * その台の音を出す地点すべて。本体と、繋がっているスピーカー。
 *
 * **記録が読めなければ例外を投げる。** 呼ぶ側が「本体だけに倒す」のか
 * 「今の音源のまま続ける」のかを決める。読めないことを「スピーカーが消えた」と
 * 取ると、生きているスピーカーから聞いている人を黙らせてしまう。
 */
function soundSources(dimension, location) {
  const sources = [blockCenter(location)];
  for (const speaker of listSpeakersFor(blockKey(dimension.id, location))) {
    // 別ディメンションのスピーカーは座標が同じでも別の場所。混ぜない。
    if (speaker.dimensionId !== dimension.id) continue;
    sources.push(blockCenter(speaker.location));
  }
  return sources;
}

/** `points` のうち一番近いものまでの距離の 2 乗。空なら +Infinity。 */
function nearestSquaredDistance(from, points) {
  let best = Number.POSITIVE_INFINITY;
  for (const point of points) {
    const distanceSq = squaredDistance(from, point);
    if (distanceSq < best) best = distanceSq;
  }
  return best;
}

/**
 * 壊されたスピーカーを音源から外す。
 *
 * `entry.sources` は**鳴らし始めた時点の写し**なので、鳴っている最中に
 * スピーカーを壊しても残り続ける。放っておくと何も無い空中に音符が出続け、
 * そのスピーカーから聞いていた人には曲の終わりまで幽霊の音が鳴る
 * （`/playsound` は撃ったら最後まで鳴り、位置を指定して止める手段が無い）。
 *
 * 消えた地点から聞いていた人は黙らせる。`/stopsound` は人ごとにしか効かず、
 * 鳴らし直すと曲が頭に戻ってしまうので、**割り当て直しは次の曲に任せる**
 * （その人はこの曲のあいだ無音になる）。
 *
 * 破壊イベントではなく見張りで見るのは、`/setblock`・`/fill`・爆発でも同じことが
 * 起きるため。台が消えた場合の確認と同じ場所・同じ理由。
 */
function dropRemovedSpeakers(dimension, location, entry) {
  // 繋いでいる台だけが対象。何も繋いでいなければ記録を読みに行かない。
  if (!entry.sources || entry.sources.length <= 1) return;

  let fresh;
  try {
    fresh = soundSources(dimension, location);
  } catch (err) {
    return; // 記録が読めないだけ。今の音源のまま続ける。
  }

  const kept = entry.sources.filter((source) =>
    fresh.some((point) => point.x === source.x && point.y === source.y && point.z === source.z)
  );
  if (kept.length === entry.sources.length) return;

  const removed = entry.sources.filter((source) => !kept.includes(source));
  entry.sources = kept;

  for (const [player, soundEvent] of entry.listeners) {
    try {
      // 残った音源より消えた音源のほうが近かった人＝そこから聞いていた人。
      const toRemoved = nearestSquaredDistance(player.location, removed);
      if (toRemoved >= nearestSquaredDistance(player.location, kept)) continue;
      tryRun(player, buildSoloStopSoundCommand(soundEvent || entry.soundEvent));
    } catch (err) {
      // 抜けた人の位置が読めないだけ。他の人の後始末は続ける。
    }
  }
}

/**
 * 鳴る範囲を引き直す。
 *
 * `entry.range` と `entry.radius` は**鳴らし始めた時点の写し**なので、鳴っている最中に
 * エリア標や拡声器を壊しても古い箱のまま残る（`dropRemovedSpeakers` と同じ形の問題）。
 * 標を 1 個まで壊せば球へ、繋ぎ直せば箱へ、という**種類ごと変わる**のでまとめて入れ替える。
 *
 * 🔴 **`entry.radius` も一緒に更新する。** 停止コマンドの届く範囲はこちらで決まるので、
 * 片方だけ直すと「鳴らす範囲は新しいのに、止める範囲は古い」というちぐはぐが残る。
 *
 * ⚠ **狭くなって範囲から外れた人の音は止めない。** `/playsound` は撃ったら最後まで
 * 鳴るので、ここで止めると「エリア標を 1 個動かしただけで曲が切れる」になる。
 * 新しくなるのは**「次に誰へ撃つか」と「停止をどこまで届かせるか」まで**。
 * 消音標（`silenceInsideMuteBox`）が止めるのは、あちらが明示的に黙らせる装置だから。
 *
 * `entry.area`（距離減衰なしで鳴らすか）は触らない。すでに撃った音の鳴り方は変えられず、
 * 覚えているイベント名もそちらで選んでいるので、途中で書き換えると記録だけが実際とずれる。
 */
function refreshRange(dimension, location, entry) {
  const range = resolveRange(dimension, location);
  entry.range = range;
  entry.radius = range.radius;
}

function squaredDistance(from, to) {
  // 位置が取れない環境では全部同じ扱いにして、並び順のまま最初の音源を選ばせる。
  if (!from || typeof from.x !== "number") return Number.POSITIVE_INFINITY;
  const dx = from.x - to.x;
  const dy = from.y - to.y;
  const dz = from.z - to.z;
  return dx * dx + dy * dy + dz * dz;
}

/**
 * 範囲内のプレイヤーと、その人に**一番近い**音源の対応。
 *
 * 同じ曲を複数の地点から同時に鳴らすと、わずかな位相差で濁って聞こえる。
 * 1 人につき 1 地点しか鳴らさないのはそのため。
 *
 * ⚠ 選び直すのは曲の切れ目だけ。鳴っている最中にスピーカー間を歩いても
 * 鳴る場所は変わらない（狙い直すには鳴らし直すしかなく、曲が頭に戻ってしまう）。
 *
 * `muteBox` が渡っていれば、その箱の中に居る人は**最初から対象に入れない**
 * （鳴らしてから止めると、その人にだけ頭の一瞬が聞こえてしまう）。
 *
 * @returns {Map|undefined} `getPlayers` が使えない環境では undefined（一括再生へ倒す）
 */
function collectTargets(dimension, sources, range, muteBox) {
  const nearest = new Map();

  const consider = (player, source) => {
    const distanceSq = squaredDistance(player.location, source);
    const current = nearest.get(player);
    if (current === undefined || distanceSq < current.distanceSq) {
      nearest.set(player, { source, distanceSq });
    }
  };

  // 球は音源ごとに引く（スピーカーの周りも範囲に入るのはこのため）。
  if (!range || range.kind === "sphere") {
    if (typeof dimension.getPlayers !== "function") return undefined;
    const radius = range ? range.radius : JUKEBOX_RADIUS;
    try {
      for (const source of sources) {
        for (const player of dimension.getPlayers({ location: source, maxDistance: radius })) {
          consider(player, source);
        }
      }
    } catch (err) {
      return undefined;
    }
    return dropMuted(nearest, muteBox);
  }

  // 箱と全体は「範囲に居るか」を先に決めてから、一番近い音源を割り当てる。
  let players;
  try {
    if (range.kind === "world") {
      if (typeof world.getAllPlayers !== "function") return undefined;
      players = world.getAllPlayers();
    } else {
      if (typeof dimension.getPlayers !== "function") return undefined;
      players = dimension
        .getPlayers({ location: range.center, maxDistance: range.radius })
        .filter((player) => isInsideBox(player.location, range));
    }
  } catch (err) {
    return undefined;
  }

  for (const player of players) {
    let best;
    for (const source of sources) {
      const distanceSq = squaredDistance(player.location, source);
      if (best === undefined || distanceSq < best.distanceSq) best = { source, distanceSq };
    }
    if (best) nearest.set(player, best);
  }
  return dropMuted(nearest, muteBox);
}

/**
 * 1 人に鳴らす。実際に撃ったイベント名を listeners に控える（停止で要る）。
 *
 * `area` は距離減衰なしの鳴らし方（エリアBGM）。個人BGM型と同じコマンドの形で、
 * 範囲内のどこにいても同じ音量で聞こえる。
 *
 * `sound` は**その段のイベント一式**（`phaseSound` の結果）。本体の段では曲そのもの。
 */
function emitTo(player, sound, blockVolume, source, radius, area, listeners) {
  const volume = effectiveVolume(blockVolume, getPlayerJukeboxVolume(player));
  // その人だけ 0% にしている場合は鳴らさない（控えも残さない＝止めるものが無い）。
  if (volume <= 0) return;

  const resolved = area
    ? resolveVolumeEvent(sound.soloVolumeEvents, sound.soloSoundEvent || sound.soundEvent, volume)
    : resolveVolumeEvent(sound.volumeEvents, sound.soundEvent, volume);

  tryRun(
    player,
    area
      ? buildSoloPlaySoundCommand(resolved.soundEvent, resolved.commandVolume)
      : buildPlayerPlaySoundCommand(resolved.soundEvent, source, resolved.commandVolume, radius)
  );
  if (listeners) listeners.set(player, resolved.soundEvent);
}

/**
 * 鳴っているあいだの音符パーティクル。バニラのジュークボックスに合わせた演出で、
 * 音そのものには関わらない。スピーカーがあればそこからも出す。
 */
function spawnNoteParticles(dimension, location, entry) {
  if (typeof dimension.spawnParticle !== "function") return;
  if (!getParticleEnabled(dimension.id, location)) return;
  for (const source of entry.sources || [blockCenter(location)]) {
    try {
      dimension.spawnParticle("minecraft:note_particle", {
        x: source.x,
        y: source.y + 0.8,
        z: source.z,
      });
    } catch (err) {
      // チャンク未読み込みなどで出せないだけ。音には影響しない。
    }
  }
}

// --- 再生中のバー ----------------------------------------------------------------

function formatClock(seconds) {
  const total = Math.max(0, Math.floor(seconds));
  const rest = total % 60;
  return `${Math.floor(total / 60)}:${rest < 10 ? "0" : ""}${rest}`;
}

/**
 * アクションバーに出す「曲名 [===--] 1:23 / 3:45」。
 * 経過時間はループの見張りで既に実測しているので、出すだけで足りる。
 */
export function buildProgressText(songName, elapsedSeconds, durationSeconds, width = PROGRESS_BAR_WIDTH) {
  const total = typeof durationSeconds === "number" && durationSeconds > 0 ? durationSeconds : 0;
  const elapsed = Math.min(Math.max(elapsedSeconds || 0, 0), total);
  const filled = total > 0 ? Math.min(width, Math.round((elapsed / total) * width)) : 0;
  const bar = "=".repeat(filled) + "-".repeat(Math.max(0, width - filled));
  return `${songName} [${bar}] ${formatClock(elapsed)} / ${formatClock(total)}`;
}

/**
 * 聞いている人のうち、バー表示か歌詞を入れている人にだけ出す。
 * **既定はどちらも出さない。** アクションバーは他のアドオンも使う場所なので、
 * 頼まれてもいないのに毎秒書き換えるのは行儀が悪い。
 *
 * **歌詞とバーは同じ 1 行を取り合う。** 両方入れている人には歌詞を優先し、
 * 歌詞の行が無い時間はバーへ戻る（歌詞の無い曲では今までどおりバーだけ）。
 * **イントロ中は歌詞を出さない**（歌詞の時刻は本体の頭からの秒数なので、
 * イントロの経過に当てると別の行が出る）。
 */
function updateProgress(entry, song) {
  if (!entry.listeners || entry.listeners.size === 0) return;
  const intro = entry.phase === PHASE_INTRO;
  // イントロ中のバーは「まだ 0 秒」で出す（イントロの経過を本体の長さに当てると嘘になる）。
  const elapsed = intro ? 0 : Math.min(elapsedSeconds(entry), song.durationSeconds);
  let barText;
  let lyricText;
  let lyricDone = false;
  for (const player of entry.listeners.keys()) {
    try {
      let text;
      if (!intro && getLyricsEnabled(player)) {
        // 出す行は全員同じなので 1 度だけ引く（毎秒・人数ぶん回る場所）。
        if (!lyricDone) {
          lyricText = currentLyric(song.lyrics, elapsed);
          lyricDone = true;
        }
        text = lyricText;
      }
      if (text === undefined) {
        if (!getProgressEnabled(player)) continue;
        // 1 人でも出す人が居たときだけ組み立てる。
        if (barText === undefined) {
          barText = buildProgressText(song.displayName, elapsed, song.durationSeconds);
        }
        text = barText;
      }
      player.onScreenDisplay.setActionBar(text);
    } catch (err) {
      // 出せないだけ。音には関わらない。
    }
  }
}

// --- 曲名表示（浮かぶ文字） --------------------------------------------------------
//
// ブロックには文字を出せないので、見た目の無いエンティティを台の上に置いて
// その `nameTag` に曲名を書く。**既定は OFF**（エンティティを増やす機能なので、
// 欲しい人だけが入れる形にする）。
//
// どの台の札かはエンティティ側の動的プロパティに blockKey を持たせて見分ける。
// 座標の近さだけで探すと、隣り合って置かれた台の札を取り違える。

const LABEL_KEY_PROPERTY = "bgmjb:lblkey";

function findLabel(dimension, key, location) {
  if (typeof dimension.getEntities !== "function") return undefined;
  const center = blockCenter(location);
  try {
    for (const entity of dimension.getEntities({
      type: ENTITY_LABEL_ID,
      location: center,
      maxDistance: 4,
    })) {
      if (entity.getDynamicProperty(LABEL_KEY_PROPERTY) === key) return entity;
    }
  } catch (err) {
    // 探せないだけ。音には関わらない。
  }
  return undefined;
}

/** 台の上の曲名を今の曲に合わせる。設定が OFF なら札を片付ける。 */
function updateLabel(dimension, location, song) {
  const key = blockKey(dimension.id, location);
  let enabled = false;
  try {
    enabled = getLabelEnabled(dimension.id, location);
  } catch (err) {
    return;
  }
  if (!enabled || !song) {
    removeLabel(dimension, location);
    return;
  }

  const name = getJukeboxName(dimension.id, location);
  const text = name ? `${name}\n${song.displayName}` : `${song.displayName}`;

  const existing = findLabel(dimension, key, location);
  if (existing) {
    try {
      existing.nameTag = text;
    } catch (err) {
      // 書けないだけ。音には関わらない。
    }
    return;
  }

  if (typeof dimension.spawnEntity !== "function") return;
  const center = blockCenter(location);
  try {
    const entity = dimension.spawnEntity(ENTITY_LABEL_ID, {
      x: center.x,
      y: center.y + LABEL_Y_OFFSET,
      z: center.z,
    });
    entity.setDynamicProperty(LABEL_KEY_PROPERTY, key);
    entity.nameTag = text;
  } catch (err) {
    // 出せない環境では黙って諦める。演出の失敗で音を巻き込んではいけない。
  }
}

/**
 * 今の状態に合わせて札を出し直す。**設定を変えた直後に呼ぶためのもの。**
 *
 * 札は曲を鳴らし始めるときにしか作り直さないので、これが無いと
 * 「鳴っている最中に曲名表示を切ったのに、その曲のあいだは浮いたまま」になる。
 * 5 分ごとの掃除は鳴っている台の札を残す作りなので、そちらでは拾えない。
 */
export function refreshLabel(dimension, location) {
  const entry = active.get(blockKey(dimension.id, location));
  // 曲間の間（`waiting`）は鳴っていないので札も出さない。
  const song =
    entry && !entry.waiting && catalogRef ? catalogRef.songsById.get(entry.songId) : undefined;
  updateLabel(dimension, location, song);
}

function removeLabel(dimension, location) {
  const entity = findLabel(dimension, blockKey(dimension.id, location), location);
  if (!entity) return;
  try {
    entity.remove();
  } catch (err) {
    // もう居ない。
  }
}

/**
 * 迷子の札を片付ける。
 *
 * ワールドを読み込み直すと再生状態（`active`）は空になるが、札はエンティティなので
 * ワールドに残る。読み込まれているチャンクのぶんだけが対象で、それ以外は
 * そのチャンクが読み込まれた後の掃除で拾う。
 */
export function sweepLabels(dimension) {
  if (!dimension || typeof dimension.getEntities !== "function") return { checked: 0, removed: 0 };
  let entities;
  try {
    entities = dimension.getEntities({ type: ENTITY_LABEL_ID });
  } catch (err) {
    return { checked: 0, removed: 0 };
  }
  let checked = 0;
  let removed = 0;
  for (const entity of entities) {
    checked += 1;
    let key;
    try {
      key = entity.getDynamicProperty(LABEL_KEY_PROPERTY);
    } catch (err) {
      key = undefined;
    }
    if (typeof key === "string" && active.has(key)) continue;
    try {
      entity.remove();
      removed += 1;
    } catch (err) {
      // もう居ない。
    }
  }
  return { checked, removed };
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

/**
 * その台で曲を鳴らし始める。
 *
 * @param options.skipIntro イントロを飛ばすか。**どこから来たかで決める**
 *   （ループの掛け直し・条件や連続再生での自動的な進みは飛ばす。人が選んだ・
 *    リモコン・感知・レッドストーン・スキップ・予約からは鳴らす）。
 *   曲の id で決めてはいけない理由は上の「イントロ→ループ」の節を参照。
 */
function startJukebox(dimension, location, song, playlist, options = {}) {
  const key = blockKey(dimension.id, location);
  cancelTimer(key);

  const range = resolveRange(dimension, location);
  // 停止コマンドと、一括で撃つ経路のための半径。箱と全体では「そこまで届く数値」を持つ。
  const radius = range.radius;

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
  const blockVolume = effectiveVolume(song.volume, getJukeboxVolume(dimension.id, location));

  // 音量 0% は「鳴らさない」。段階ぶんのイベントに 0% は用意していないので、
  // ここを通すと素のイベント（=最大音量の定義）にコマンド音量 0 を渡す形になり、
  // 他の段階と別の経路になってしまう。止めた状態にして終わる。
  if (blockVolume <= 0) {
    active.delete(key);
    return { played: false, reason: "muted" };
  }

  // 曲が変わったときだけ数える。ループの掛け直しで数えると、曲の長さの違いが
  // そのまま回数の差になって「よく鳴っている曲」が「短い曲の一覧」になる。
  if (!previous || previous.songId !== song.id) {
    try {
      bumpPlayCount(song.id);
    } catch (err) {
      // 数えられないだけ。再生には関わらない。
    }
  }

  // この台の鳴らし方。「どこでも同じ音量」を選んだ台は、手動でもレッドストーンでも
  // 感知でも距離減衰なしになる（鳴らし方を台の性格として一本化しておかないと、
  // 同じ台が触り方によって違う鳴り方をすることになり説明できない）。
  //
  // **エリア標と拡声器を繋いだ台も同じ扱いにする。** 箱の隅まで同じ音量で届かないと
  // 「部屋の形に合わせる」目的を果たさないし、全体放送で遠い人に聞こえないのでは
  // 意味がない。
  const area = isAreaMode(getSensorMode(dimension.id, location)) || range.kind !== "sphere";
  let sources;
  try {
    sources = soundSources(dimension, location);
  } catch (err) {
    // スピーカーの記録が読めないだけ。本体からの再生には影響しない。
    sources = [blockCenter(location)];
  }

  // イントロを鳴らすか。**呼び出し側が「どこから来たか」で決めた結果**を受け取るだけで、
  // ここで曲の id を見て決めてはいけない（上の「イントロ→ループ」の節）。
  const phase = options.skipIntro !== true && hasIntro(song) ? PHASE_INTRO : PHASE_MAIN;
  const sound = phaseSound(song, phase);

  // 代表のイベント名。音量倍率 1.0 の人が聞くもので、停止と記録に使う。
  // **距離減衰なしの鳴らし方は位置のある音とは別のイベントを鳴らす。** 代表名を
  // 位置ありのまま覚えると、ワールドを読み込み直したあとに止める名前が食い違う。
  //
  // 🔴 **イントロ中はイントロのイベント名を覚える。** `/playsound` は撃ったら最後まで
  // 鳴り、位置を指定して止める手段が無いので、ここを本体の名前にしておくと
  // イントロ中に台を壊しても音が止まらない。
  const base = area
    ? resolveVolumeEvent(sound.soloVolumeEvents, sound.soloSoundEvent || sound.soundEvent, blockVolume)
    : resolveVolumeEvent(sound.volumeEvents, sound.soundEvent, blockVolume);

  const entry = {
    songId: song.id,
    soundEvent: base.soundEvent,
    phase,
    timer: undefined,
    radius,
    range,
    area,
    sources,
    // 連続再生の対象。**ふつうはここを見ない**（カテゴリは曲が自分で知っている）。
    // 消さずに残してあるのは、カタログが差し込まれていない／カテゴリが消えたときの
    // 倒し先として。呼び出し側が明示的に渡した曲一覧のほうを尊重する。
    playlist: playlist || (previous ? previous.playlist : undefined),
    // 消音標の箱（無ければ undefined）。見張りが毎回引き直す。
    muteBox: resolveMuteBox(dimension, location),
    // 途中で箱に入って黙らせた人。**この曲のあいだは戻さない**（出ても鳴り直さない）。
    muted: new Set(),
    // 誰に何のイベント名で鳴らしたか。人ごとに音量段階が違いうるので名前も控える。
    listeners: new Map(),
    startedAtMs: wallClockMs(),
    startedAtTick: system.currentTick,
  };

  // 人ごとに撃つ（音量の倍率と、一番近いスピーカーを効かせるため）。
  // `getPlayers` が使えない環境では従来どおり一括で撃つ。その場合はスピーカーと
  // 人ごとの音量が効かないが、鳴らないよりはよい。
  const targets = collectTargets(dimension, sources, range, entry.muteBox);
  // 消音標を繋いだ台では、人が引けている限り一括で撃つ経路へ落ちない。
  // 落ちると `@a[r=...]` になり、**箱の中の人にも鳴ってしまう**（全員が箱の中なら
  // 対象は 0 人になるが、それは「誰も居ない」ではなく「全員黙らせたい」）。
  if (targets === undefined || (targets.size === 0 && !entry.muteBox)) {
    // 誰も見つからなかったときも一括で撃つ。そこに誰も居なければ当たらないので
    // 無害だが、`getPlayers` が人を取りこぼす版でも鳴るようにしておく保険になる。
    //
    // この経路には本人のコンテキストが無いので、距離減衰なしにはできない。
    // エリアBGM の台でもここだけは位置のある音に落ちる（鳴らないよりはよい）。
    // 覚える名前も実際に鳴らしたほうへ揃える。
    const broadcast = resolveVolumeEvent(sound.volumeEvents, sound.soundEvent, blockVolume);
    entry.soundEvent = broadcast.soundEvent;
    tryRun(
      dimension,
      buildPlaySoundCommand(broadcast.soundEvent, location, broadcast.commandVolume, radius)
    );
  } else {
    for (const [player, target] of targets) {
      emitTo(player, sound, blockVolume, target.source, radius, area, entry.listeners);
    }
  }

  active.set(key, entry);
  collectListeners(dimension, entry);
  updateLabel(dimension, location, song);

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

/**
 * いま鳴っている段の終わりまであと何秒か。負の値は「もう過ぎている」。
 * **イントロ中はイントロの実尺を見る**（本体の長さで待つと本体が始まらない）。
 */
function remainingSeconds(entry, song) {
  return phaseDurationSeconds(entry, song) - elapsedSeconds(entry);
}

/** その段が始まってからの経過秒。 */
function elapsedSeconds(entry) {
  const now = wallClockMs();
  if (now !== undefined && entry.startedAtMs !== undefined) {
    return (now - entry.startedAtMs) / 1000;
  }
  // 時刻が取れない環境ではティック換算で代用する。
  return (system.currentTick - entry.startedAtTick) / TICKS_PER_SECOND;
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
      stopSoundAt(dimension, location, entry.soundEvent, entry.radius, entry.listeners);
      // 曲名の札もここで片付ける。消えた台の上に文字だけ浮いたままになる
      // （掃除で拾えるのは 5 分後なので、気づくのは見た人のほう）。
      finishJukebox(dimension, location, key);
      return;
    }

    // 鳴る範囲も毎回引き直す（エリア標・拡声器を壊されても古い箱が残らないように）。
    refreshRange(dimension, location, entry);
    dropRemovedSpeakers(dimension, location, entry);
    // 鳴っている最中に消音標の箱へ入った人を黙らせる（箱も毎回引き直す）。
    silenceInsideMuteBox(dimension, location, entry);
    // 鳴っているあいだ範囲内にいた人を覚えておく（停止を確実に届けるため）。
    collectListeners(dimension, entry);
    spawnNoteParticles(dimension, location, entry);
    updateProgress(entry, song);

    if (remainingSeconds(entry, song) > 0.05) {
      scheduleWatch(dimension, location, song, key, entry);
      return;
    }

    // 🔴 イントロが鳴り終わっただけ。**曲としては終わっていない。**
    // `advanceAfterSong` を通さないので、再生回数は数え直されず、連続再生も
    // 進まず、予約も消費されない。曲名の札も同じ曲のままなので出し直すだけ。
    // 音量段階・エリア／位置ありの判定・スピーカーの扱いは startJukebox を
    // そのまま通すことで本体と同じ経路になる（イントロの音もそこで止まる）。
    if (entry.phase === PHASE_INTRO) {
      startJukebox(dimension, location, song, entry.playlist, { skipIntro: true });
      // 停止に使う名前をワールドにも書き直す。イントロの名前のままだと、
      // ワールドを読み込み直したあとに本体を止められない。
      setJukeboxLastSong(dimension.id, location, song.id, lastSoundEventOf(key, song));
      // レッドストーンの「最後まで鳴らす」印は本体へ引き継ぐ（イントロの終わりは
      // 曲の終わりではないので、ここで畳んではいけない）。
      const main = active.get(key);
      if (main && entry.stopAtEnd) main.stopAtEnd = true;
      return;
    }

    // レッドストーン信号が切れたが「最後まで鳴らす」設定で見送っていた場合、
    // ここまで来て初めて曲が終わる。予約・連続再生・ループより優先して畳む。
    if (entry.stopAtEnd) {
      finishJukebox(dimension, location, key);
      return;
    }

    advanceAfterSong(dimension, location, key, entry, song);
  }, waitTicks);
}

/** 見張りも状態も畳む（曲が終わって、次が無いとき）。 */
function finishJukebox(dimension, location, key) {
  cancelTimer(key);
  active.delete(key);
  removeLabel(dimension, location);
}

/**
 * 次の曲へ移る。**曲間の間が設定されていれば、そのぶん空けてから鳴らす。**
 *
 * 間のあいだも `active` に「待っている」印の入った状態を置いておく。空にすると、
 * 感知やレッドストーンの巡回が「止まっている」と見て頭から鳴らし直してしまう。
 */
function startNextSong(dimension, location, key, entry, nextSong, playlist, skipIntro = false) {
  const gapSeconds = getSongGapSeconds(dimension.id, location);
  if (gapSeconds <= 0) {
    startJukebox(dimension, location, nextSong, playlist, { skipIntro });
    setJukeboxLastSong(dimension.id, location, nextSong.id, lastSoundEventOf(key, nextSong));
    return { advanced: true, songId: nextSong.id };
  }

  cancelTimer(key);
  const waiting = {
    // 次に鳴る曲を入れておく（「今は無音だが、この台はこの曲で動いている」）。
    songId: nextSong.id,
    soundEvent: undefined,
    timer: undefined,
    radius: entry.radius,
    range: entry.range,
    area: entry.area,
    sources: entry.sources,
    playlist,
    listeners: new Map(),
    waiting: true,
    startedAtMs: wallClockMs(),
    startedAtTick: system.currentTick,
  };
  active.set(key, waiting);
  // 間のあいだは札も片付ける（鳴っていないのに曲名が浮いていると嘘になる）。
  removeLabel(dimension, location);

  waiting.timer = system.runTimeout(() => {
    // 待っているあいだに止められた・別の曲に差し替わったなら何もしない。
    if (active.get(key) !== waiting) return;
    active.delete(key);
    startJukebox(dimension, location, nextSong, playlist, { skipIntro });
    setJukeboxLastSong(dimension.id, location, nextSong.id, lastSoundEventOf(key, nextSong));
  }, Math.max(1, Math.round(gapSeconds * TICKS_PER_SECOND)));

  return { advanced: true, songId: nextSong.id, gap: gapSeconds };
}

/**
 * 曲が終わったあとに何を鳴らすか。優先順は **予約 → 条件 → 連続再生 → ループ**。
 *
 * スキップ（`options.skip`）でもここを通す。**同じ判断を 2 か所に書かない**ため
 * （書き分けると「曲が終わったときは予約が効くのに、スキップだと効かない」のような
 *  説明できない食い違いが生まれる）。違うのは**ループを飛ばす**ことだけで、
 * 同じ曲へ戻すのはスキップとは呼べない。
 *
 * @returns {{advanced: boolean, songId?: string, gap?: number}}
 */
function advanceAfterSong(dimension, location, key, entry, song, options = {}) {
  const skipping = options.skip === true;

  // イントロを鳴らすかは「これから鳴らす曲が、今鳴っていた曲と同じか」で決める。
  //
  // **違う曲へ移るならイントロから鳴らす。** 作った人がイントロを付けたのは
  // その曲の入りを聞かせたいからで、連続再生やプレイリストで 2 曲目以降だけ
  // イントロが消えるのでは、付けた意味が無い。
  // **同じ曲へ戻るのはループの掛け直しなので飛ばす**（毎周イントロが鳴ると曲が伸びる）。
  //
  // 人が選んだ・リモコン・感知・レッドストーンの経路は**ここを通らない**ので、
  // 同じ曲を選び直したときは常にイントロから鳴る（`startJukebox` の既定が「鳴らす」）。
  // **ここで曲の id を見てよいのは、この関数が「自動で次へ進む」経路しか扱っていないため。**
  // 入口の判断（人が鳴らしたのか、流れの続きなのか）は呼び出し側に残っている。
  const skipIntroFor = (nextSong) => nextSong.id === entry.songId;

  // 予約待ちの曲があれば、連続再生の設定より先にそちらを鳴らす。
  const queued = popQueuedSong(dimension.id, location);
  if (queued) {
    return startNextSong(
      dimension,
      location,
      key,
      entry,
      queued,
      entry.playlist,
      skipIntroFor(queued)
    );
  }

  // 条件（戦闘・天候・時刻）で曲を決めている台なら、連続再生より先にそちらを見る。
  // 「夜はこの曲」と決めた台が連続再生で勝手に別の曲へ移ると、設定した意味が無くなる。
  const conditioned = conditionSongFor(dimension, location);
  if (conditioned) {
    if (conditioned.id !== entry.songId) {
      return startNextSong(dimension, location, key, entry, conditioned, entry.playlist, skipIntroFor(conditioned));
    }
    // 条件に合う曲が今の曲そのもの。通常はループ設定だけ見て畳むが、
    // スキップなら同じ曲へ戻さず連続再生の判断へ落とす。
    if (!skipping) {
      if (resolveLoop(song.loop, getJukeboxLoopMode(dimension.id, location))) {
        return startNextSong(dimension, location, key, entry, song, entry.playlist, skipIntroFor(song));
      }
      finishJukebox(dimension, location, key);
      return { advanced: false };
    }
  }

  // 連続再生が有効なら次の曲へ。ループ設定より優先する
  // （「カテゴリを順番に」を選んでいるのに同じ曲を繰り返しても意味がない）。
  const playlistMode = getPlaylistMode(dimension.id, location);
  // 曲順は**曲の切れ目で読み直す**。鳴らしている最中に組み替えても、
  // 次の曲からちゃんと反映される。カテゴリ順・ランダムの対象は今かかっている曲の
  // カテゴリなので、曲そのものを渡す（覚えておく必要が無い）。
  const upcoming = playlistFor(dimension.id, location, playlistMode, entry.playlist, song);
  const next = pickNextSong(upcoming, entry.songId, playlistMode);
  if (next) return startNextSong(dimension, location, key, entry, next, upcoming, skipIntroFor(next));

  // ループするかは曲の切れ目で読み直す。こうすると再生中に設定を変えても
  // 「次の切れ目から」効く（鳴っている曲を途中で切らない）。
  if (!skipping && resolveLoop(song.loop, getJukeboxLoopMode(dimension.id, location))) {
    return startNextSong(dimension, location, key, entry, song, entry.playlist, skipIntroFor(song));
  }

  // ループしない曲は鳴り終わったので、見張りも状態も畳む。
  finishJukebox(dimension, location, key);
  return { advanced: false };
}

/**
 * 今の曲を打ち切って次へ進む。
 *
 * 今までは「別の曲を選ぶ」しか無く、**プレイリストや予約の順序を保ったまま
 * 1 曲飛ばす**ことができなかった。進む先の決め方は曲が自然に終わったときと
 * まったく同じで、違うのはループを飛ばすことだけ。
 *
 * @returns {{skipped: boolean, reason?: string, songId?: string, stopped?: boolean}}
 */
export function skipJukebox(dimension, location) {
  const key = blockKey(dimension.id, location);
  const entry = active.get(key);
  if (!entry || entry.waiting) return { skipped: false, reason: "idle" };

  const song = catalogRef ? catalogRef.songsById.get(entry.songId) : undefined;
  if (!song) return { skipped: false, reason: "idle" };

  cancelTimer(key);
  // **ここで止めておく。** 次の曲があれば startJukebox が掛け直す前に止めるが、
  // 次が無くて畳むだけの場合は、ここで止めないと今の曲が鳴り残る。
  stopSoundAt(dimension, location, entry.soundEvent, entry.radius, entry.listeners);

  const result = advanceAfterSong(dimension, location, key, entry, song, { skip: true });
  if (!result.advanced) return { skipped: true, stopped: true };
  return { skipped: true, songId: result.songId, gap: result.gap };
}

/** 今その台を聞いている人数。スキップ投票の過半数を数えるのに使う。 */
export function listenerCountOf(dimensionId, location) {
  const entry = active.get(blockKey(dimensionId, location));
  return entry && entry.listeners ? entry.listeners.size : 0;
}

/**
 * ジングル装置。**BGM を止めずに上へ重ねて** 1 回だけ鳴らす。
 *
 * このアドオンの音は今まで全部 BGM 扱いで、掛け直す前に必ず前の音を止めていた
 * （止めないと「混線」になる）。ジングルはその例外で、重なるのが目的なので
 * 再生状態（`active`）には一切触らない＝停止の対象にもならず、ループもしない。
 *
 * @returns {{played: boolean, reason?: string}}
 */
export function playJingle(dimension, location, song) {
  if (!song) return { played: false, reason: "nosong" };
  const radius = getJingleRadius(dimension.id, location);
  const source = blockCenter(location);

  let players;
  if (typeof dimension.getPlayers === "function") {
    try {
      players = dimension.getPlayers({ location: source, maxDistance: radius });
    } catch (err) {
      players = undefined;
    }
  }

  // 人ごとに引けない環境では一括で撃つ（自分だけの音量は効かないが、鳴らないよりはよい）。
  if (players === undefined) {
    const volume = effectiveVolume(song.volume, 1);
    const resolved = resolveVolumeEvent(song.volumeEvents, song.soundEvent, volume);
    const result = tryRun(
      dimension,
      buildPlaySoundCommand(resolved.soundEvent, location, resolved.commandVolume, radius)
    );
    return result.ok ? { played: true } : { played: false, reason: "failed" };
  }

  let reached = 0;
  for (const player of players) {
    const volume = effectiveVolume(song.volume, getPlayerJukeboxVolume(player));
    // その人だけ 0% にしているなら鳴らさない（台の音と同じ扱い）。
    if (volume <= 0) continue;
    const resolved = resolveVolumeEvent(song.volumeEvents, song.soundEvent, volume);
    tryRun(
      player,
      buildPlayerPlaySoundCommand(resolved.soundEvent, source, resolved.commandVolume, radius)
    );
    reached += 1;
  }
  return reached > 0 ? { played: true } : { played: false, reason: "nobody" };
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
  rememberPlayed(player, song.id);
  return { played: true };
}

/**
 * 「最近かけた曲」に控える。
 *
 * **人が分かる経路だけ。** 選曲装置やコマンドブロックから鳴った曲は誰の履歴か
 * 決まらないので、`player` が無ければ何もしない。
 * 書けなくても再生には関わらないので、失敗は握る（抜けた直後の人など）。
 */
function rememberPlayed(player, songId) {
  if (!player) return;
  try {
    pushHistory(player, songId);
  } catch (err) {
    // 履歴に書けないだけ。音には関わらない。
  }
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

function startSoloPlaysound(player, song, volume, options = {}) {
  cancelSoloTimer(player.id);

  // ブロック側と同じ理由で、掛け直す前に前の音を止める（playback.js の
  // startJukebox の説明を参照）。ループの繋ぎ目で二重に鳴るのを防ぐ。
  // イントロから本体へ移るときも、ここで止まるのはイントロのイベント名。
  const previous = soloActive.get(player.id);
  if (previous) {
    tryRun(player, buildSoloStopSoundCommand(previous.soundEvent));
  }

  // 台と同じで、イントロを鳴らすかは呼び出し側が決める（ループの掛け直しと
  // 条件での曲変えは飛ばし、人が選んだときは鳴らす）。
  const phase = options.skipIntro !== true && hasIntro(song) ? PHASE_INTRO : PHASE_MAIN;
  const sound = phaseSound(song, phase);
  const resolved = resolveVolumeEvent(
    sound.soloVolumeEvents,
    sound.soloSoundEvent || sound.soundEvent,
    volume
  );
  const soundEvent = resolved.soundEvent;
  const result = tryRun(
    player,
    buildSoloPlaySoundCommand(soundEvent, resolved.commandVolume)
  );

  const entry = {
    songId: song.id,
    soundEvent,
    phase,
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

      // イントロが鳴り終わっただけ。曲は続いているので、条件もループも見ない
      // （再生回数は playSolo が数えているのでここを通っても増えない）。
      if (entry.phase === PHASE_INTRO) {
        startSoloPlaysound(player, song, volume, { skipIntro: true });
        return;
      }

      // 個人BGM も条件で曲を変える。台と同じく**曲の切れ目でだけ**見る
      // （鳴っている曲を地下に入った瞬間に切ると「勝手に止まった」にしか見えない）。
      // 台と違って「地下」が使えるのは、動くのがプレイヤーのほうだから。
      const conditioned = playerConditionSongFor(player);
      if (conditioned && conditioned.id !== song.id) {
        startSoloPlaysound(
          player,
          conditioned,
          effectiveVolume(conditioned.volume, getSoloVolume(player)),
          // 条件で勝手に切り替わる曲は流れの続き。台と同じくイントロは飛ばす。
          { skipIntro: true }
        );
        setSoloLastSong(player, conditioned.id);
        return;
      }

      if (resolveLoop(song.loop, getSoloLoopMode(player))) {
        // ループはループ部だけを掛け直す（毎周イントロが鳴ると曲が伸びる）。
        startSoloPlaysound(player, song, volume, { skipIntro: true });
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

  // **`/music` 方式ではイントロを扱えない。** ループをネイティブに任せているので、
  // 「イントロを 1 回だけ鳴らしてから本体をループ」に割り込む余地が無い。
  // 黙って落とすと「イントロを付けたのに鳴らない」で終わるので理由を出す。
  if (mode !== SOLO_MODE_PLAYSOUND && hasIntro(song)) {
    console.warn(
      `[bgmjb] 個人BGMの鳴らし方が /music のため、曲 ${song.id} のイントロは鳴らしません` +
        "（/music はループをゲーム側に任せるので、途中で本体へ切り替えられません）。"
    );
  }

  const musicEvent = resolveVolumeEvent(song.soloVolumeEvents, soloEventOf(song), volume);
  const result =
    mode === SOLO_MODE_PLAYSOUND
      ? startSoloPlaysound(player, song, volume)
      : tryRun(
          player,
          buildMusicPlayCommand(musicEvent.soundEvent, musicEvent.commandVolume, loop)
        );

  setSoloLastSong(player, song.id);
  rememberPlayed(player, song.id);
  // 頼まれて鳴らしたときだけ数える。ループの掛け直し（`startSoloPlaysound` の見張り）は
  // ここを通らないので、台と同じく「曲が変わった回数」になる。
  try {
    bumpPlayCount(song.id);
  } catch (err) {
    // 数えられないだけ。再生には関わらない。
  }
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
  // 再生状態が消えている（ワールドを読み込み直した）ときは範囲を引き直す。
  // 半径で決め打ちにすると、エリア標や拡声器を繋いだ台の音が止め切れない。
  const radius = entry ? entry.radius : resolveRange(dimension, location).radius;

  cancelTimer(key);
  active.delete(key);
  removeLabel(dimension, location);

  stopSoundAt(dimension, location, soundEvent, radius, entry && entry.listeners);
  return soundEvent;
}

/**
 * 今鳴っている台の一覧。**メモリ上の再生状態（`active`）から作る。**
 *
 * **「曲間の間」で待っている台も含める。** 止める対象だし、一覧から消えると
 * 「鳴っているはずの台が出てこない」ことになる（待っている台は `phase` が入らない）。
 * ワールドを読み込み直すと `active` は空になるので、その前から鳴っていた音は
 * ここには出ない（止めるのは台のメニューから）。
 *
 * @returns {Array<{key:string, dimensionId:string, location:{x,y,z}, songId:string,
 *                  phase:string|undefined, area:boolean, listenerCount:number}>}
 */
export function listActiveJukeboxes() {
  const list = [];
  for (const [key, entry] of active) {
    const parsed = parseBlockKey(key);
    // 壊れたキーは出さない（座標が分からなければ画面にも出せない）。
    if (!parsed) continue;
    list.push({
      key,
      dimensionId: parsed.dimensionId,
      location: parsed.location,
      songId: entry.songId,
      phase: entry.phase,
      area: Boolean(entry.area),
      listenerCount: entry.listeners ? entry.listeners.size : 0,
    });
  }
  return list;
}

/**
 * 鳴っている台を全部止める。
 *
 * **止め方は書き分けず、台ごとに `stopJukebox` を呼ぶ。** 停止は「半径で撃つぶん」と
 * 「覚えている聞き手ごとに撃つぶん」の両方が要るうえ、札の片付けとタイマーの
 * 取り消しも付いてくる。ここに 2 つ目の止め方を書くと、片方だけ直す日が来る。
 *
 * @returns {number} 止めた台の数
 */
export function stopAllJukeboxes() {
  let stopped = 0;
  // `stopJukebox` は反復中の `active` から要素を消すので、キーの写しを先に取る。
  for (const key of [...active.keys()]) {
    const parsed = parseBlockKey(key);
    if (!parsed) {
      active.delete(key);
      continue;
    }
    try {
      stopJukebox(world.getDimension(parsed.dimensionId), parsed.location);
      stopped += 1;
    } catch (err) {
      // そのディメンションが引けないだけ。他の台は止める。
      console.warn(`[bgmjb] 台を止められませんでした: ${key} (${err})`);
    }
  }
  return stopped;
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
    for (const player of entry.listeners.keys()) {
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
  const radius = entry ? entry.radius : resolveRange(dimension, location).radius;

  cancelTimer(key);
  active.delete(key);
  removeLabel(dimension, location);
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
