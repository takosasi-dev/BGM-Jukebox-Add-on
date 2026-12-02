// ゲーム内で変えられる設定。
//
// 仕様書 6-6 は音量調整 UI を却下しているが、実運用で必要になったため入れた。
// 却下理由は「音源ごとのラウンドネス差は制作側で正規化すれば済む」というもので、
// その正規化自体は生成ツール側に実装済み。ここで足すのは、出来上がったアドオンを
// 作り直さずに現地で音量を下げたい、という別の要求に対するもの。
//
// 保存先は「前回の曲」と同じ方針:
//   ジュークボックス型の音量 … ブロックごと（ワールド動的プロパティ 1ブロック1キー）
//   個人BGM型の音量・再生方式 … プレイヤーごと（プレイヤー動的プロパティ）
//
// ジュークボックス型をブロックごとにしたのは、その場の全員に聞こえる音なので
// 「設置した側が決める」のが自然なため。プレイヤーごとにすると誰の値で鳴らすかが
// 決まらない。

import { world } from "@minecraft/server";
import {
  DP_JUKEBOX_VOLUME_PREFIX,
  DP_JUKEBOX_NAME_PREFIX,
  DP_JUKEBOX_LOOP_PREFIX,
  DP_JUKEBOX_RADIUS_PREFIX,
  DP_JUKEBOX_REDSTONE_PREFIX,
  DP_JUKEBOX_REDSTONE_FINISH_PREFIX,
  DP_JUKEBOX_PLAYLIST_PREFIX,
  DP_JUKEBOX_SONGLIST_PREFIX,
  DP_JUKEBOX_QUEUE_PREFIX,
  DP_JUKEBOX_VOTE_PREFIX,
  DP_JUKEBOX_SENSOR_PREFIX,
  DP_JUKEBOX_CONDITION_PREFIX,
  DP_JUKEBOX_PARTICLE_PREFIX,
  DP_JUKEBOX_GAP_PREFIX,
  DP_JUKEBOX_OWNER_PREFIX,
  DP_JUKEBOX_LABEL_PREFIX,
  DP_JINGLE_SONG_PREFIX,
  DP_JINGLE_RADIUS_PREFIX,
  DP_JINGLE_TRIGGER_PREFIX,
  JINGLE_BLOCK_KEY_PREFIXES,
  JINGLE_TRIGGER_OFF,
  JINGLE_TRIGGER_NEAR,
  JINGLE_TRIGGER_REDSTONE,
  JINGLE_TRIGGER_BOTH,
  JINGLE_RADIUS_DEFAULT,
  JINGLE_MIN_RADIUS,
  JINGLE_MAX_RADIUS,
  DP_SELECTOR_SONG_PREFIX,
  DP_SELECTOR_ACTION_PREFIX,
  DP_SELECTOR_TRIGGER_PREFIX,
  DP_SELECTOR_RADIUS_PREFIX,
  SELECTOR_PLAY,
  SELECTOR_ACTIONS,
  SELECTOR_TRIGGER_OFF,
  SELECTOR_TRIGGER_NEAR,
  SELECTOR_TRIGGER_REDSTONE,
  SELECTOR_TRIGGER_BOTH,
  SELECTOR_RADIUS_DEFAULT,
  SELECTOR_MIN_RADIUS,
  SELECTOR_MAX_RADIUS,
  MAX_SONG_GAP_SECONDS,
  MAX_PLAYLIST_LENGTH,
  MAX_QUEUE_LENGTH,
  DP_PLAYER_VOLUME,
  DP_PLAYER_SOLO_MODE,
  DP_PLAYER_JUKEBOX_VOLUME,
  DP_PLAYER_LOOP,
  DP_PLAYER_CONDITION,
  DP_PLAYER_PROGRESS,
  DP_PLAYER_LYRICS,
  DP_PLAYER_COPY_SOURCE,
  COPYABLE_JUKEBOX_PREFIXES,
  SENSOR_OFF,
  SENSOR_NEAR,
  SENSOR_AREA,
  CONDITION_KEYS,
  SOLO_CONDITION_KEYS,
  MAX_JUKEBOX_NAME_LENGTH,
  SOLO_MODE_MUSIC,
  SOLO_MODE_PLAYSOUND,
  LOOP_DEFAULT,
  LOOP_ON,
  LOOP_OFF,
  PLAYLIST_OFF,
  PLAYLIST_SEQUENCE,
  PLAYLIST_SHUFFLE,
  PLAYLIST_CUSTOM,
  PLAYLIST_CUSTOM_SHUFFLE,
  JUKEBOX_RADIUS,
  RADIUS_CHOICES,
  MIN_RADIUS,
  MAX_RADIUS,
  RADIUS_STEP,
  blockKey,
} from "./constants.js";

export function clampVolume(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return 1;
  if (value < 0) return 0;
  if (value > 1) return 1;
  return value;
}

function readNumber(holder, key, fallback) {
  const value = holder.getDynamicProperty(key);
  return typeof value === "number" && Number.isFinite(value) ? clampVolume(value) : fallback;
}

/** ブロックごとの音量（既定 1.0）。 */
export function getJukeboxVolume(dimensionId, location) {
  return readNumber(world, DP_JUKEBOX_VOLUME_PREFIX + blockKey(dimensionId, location), 1);
}

export function setJukeboxVolume(dimensionId, location, value) {
  const key = DP_JUKEBOX_VOLUME_PREFIX + blockKey(dimensionId, location);
  const volume = clampVolume(value);
  // 既定値なら記録を残さない。動的プロパティのキーを無駄に増やさないため。
  world.setDynamicProperty(key, volume === 1 ? undefined : volume);
}

export function clearJukeboxSettings(dimensionId, location) {
  const key = blockKey(dimensionId, location);
  world.setDynamicProperty(DP_JUKEBOX_VOLUME_PREFIX + key, undefined);
  world.setDynamicProperty(DP_JUKEBOX_NAME_PREFIX + key, undefined);
  world.setDynamicProperty(DP_JUKEBOX_LOOP_PREFIX + key, undefined);
  world.setDynamicProperty(DP_JUKEBOX_RADIUS_PREFIX + key, undefined);
  world.setDynamicProperty(DP_JUKEBOX_REDSTONE_PREFIX + key, undefined);
  world.setDynamicProperty(DP_JUKEBOX_REDSTONE_FINISH_PREFIX + key, undefined);
  world.setDynamicProperty(DP_JUKEBOX_PLAYLIST_PREFIX + key, undefined);
  world.setDynamicProperty(DP_JUKEBOX_SONGLIST_PREFIX + key, undefined);
  world.setDynamicProperty(DP_JUKEBOX_QUEUE_PREFIX + key, undefined);
  world.setDynamicProperty(DP_JUKEBOX_VOTE_PREFIX + key, undefined);
  world.setDynamicProperty(DP_JUKEBOX_SENSOR_PREFIX + key, undefined);
  world.setDynamicProperty(DP_JUKEBOX_CONDITION_PREFIX + key, undefined);
  world.setDynamicProperty(DP_JUKEBOX_PARTICLE_PREFIX + key, undefined);
  world.setDynamicProperty(DP_JUKEBOX_GAP_PREFIX + key, undefined);
  world.setDynamicProperty(DP_JUKEBOX_OWNER_PREFIX + key, undefined);
  world.setDynamicProperty(DP_JUKEBOX_LABEL_PREFIX + key, undefined);
}

// --- 到達半径 ----------------------------------------------------------------

/** 保存してよい半径に丸める。範囲外は端に寄せ、刻みに合わせる。 */
export function clampRadius(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return JUKEBOX_RADIUS;
  const stepped = Math.round(value / RADIUS_STEP) * RADIUS_STEP;
  return Math.min(MAX_RADIUS, Math.max(MIN_RADIUS, stepped));
}

/** ブロックごとの到達半径（既定 16）。 */
export function getJukeboxRadius(dimensionId, location) {
  const value = world.getDynamicProperty(DP_JUKEBOX_RADIUS_PREFIX + blockKey(dimensionId, location));
  return typeof value === "number" && Number.isFinite(value) ? clampRadius(value) : JUKEBOX_RADIUS;
}

export function setJukeboxRadius(dimensionId, location, radius) {
  const value = clampRadius(radius);
  world.setDynamicProperty(
    DP_JUKEBOX_RADIUS_PREFIX + blockKey(dimensionId, location),
    value === JUKEBOX_RADIUS ? undefined : value
  );
  return value;
}

/** スライダーが使えない環境向け。代表値を順に回す。 */
export function nextRadius(radius) {
  const index = RADIUS_CHOICES.indexOf(radius);
  if (index >= 0) return RADIUS_CHOICES[(index + 1) % RADIUS_CHOICES.length];
  // 代表値以外（スライダーで細かく決めた値）なら、次に大きい代表値へ。
  return RADIUS_CHOICES.find((choice) => choice > radius) || RADIUS_CHOICES[0];
}

// --- レッドストーン連動 --------------------------------------------------------

/** 既定は無効。設置しただけのブロックが近くの信号で勝手に鳴り出さないため。 */
export function getRedstoneEnabled(dimensionId, location) {
  return (
    world.getDynamicProperty(DP_JUKEBOX_REDSTONE_PREFIX + blockKey(dimensionId, location)) === true
  );
}

export function setRedstoneEnabled(dimensionId, location, enabled) {
  world.setDynamicProperty(
    DP_JUKEBOX_REDSTONE_PREFIX + blockKey(dimensionId, location),
    enabled ? true : undefined
  );
  return Boolean(enabled);
}

/** 既定は無効（信号が切れたら即座に停止、従来どおりの動き）。 */
export function getRedstoneFinishEnabled(dimensionId, location) {
  return (
    world.getDynamicProperty(DP_JUKEBOX_REDSTONE_FINISH_PREFIX + blockKey(dimensionId, location)) ===
    true
  );
}

export function setRedstoneFinishEnabled(dimensionId, location, enabled) {
  world.setDynamicProperty(
    DP_JUKEBOX_REDSTONE_FINISH_PREFIX + blockKey(dimensionId, location),
    enabled ? true : undefined
  );
  return Boolean(enabled);
}

// --- 人が近づいたら鳴らす（感知） -------------------------------------------------
//
// レッドストーン連動の兄弟。トリガーが「信号」か「人の出入り」かの違いしかないので、
// 鳴らす曲（前回の曲）も、切れたときに畳むかどうかの設定も、あちらと共用する。
//
// 感知する距離は「聞こえる範囲」をそのまま使う。専用の設定を作ると
// 「反応するのに聞こえない」「聞こえるのに反応しない」という状態を人が作れてしまう。

const SENSOR_MODES = [SENSOR_OFF, SENSOR_NEAR, SENSOR_AREA];

/** 既定は off。設置しただけのブロックが人影で鳴り出さないため（レッドストーンと同じ）。 */
export function getSensorMode(dimensionId, location) {
  const value = world.getDynamicProperty(DP_JUKEBOX_SENSOR_PREFIX + blockKey(dimensionId, location));
  return SENSOR_MODES.indexOf(value) >= 0 ? value : SENSOR_OFF;
}

export function setSensorMode(dimensionId, location, mode) {
  const value = SENSOR_MODES.indexOf(mode) >= 0 ? mode : SENSOR_OFF;
  world.setDynamicProperty(
    DP_JUKEBOX_SENSOR_PREFIX + blockKey(dimensionId, location),
    value === SENSOR_OFF ? undefined : value
  );
  return value;
}

export function sensorModeLabel(mode) {
  if (mode === SENSOR_NEAR) return "鳴らす";
  if (mode === SENSOR_AREA) return "鳴らす（範囲内どこでも同じ音量）";
  return "しない";
}

export const SENSOR_CHOICES = [
  { value: SENSOR_OFF, label: "しない" },
  { value: SENSOR_NEAR, label: "鳴らす（近いほど大きい）" },
  { value: SENSOR_AREA, label: "鳴らす（範囲内どこでも同じ音量）" },
];

/** 距離減衰なしで鳴らすモードか。playback 側が鳴らし方を選ぶのに使う。 */
export function isAreaMode(mode) {
  return mode === SENSOR_AREA;
}

// --- 時刻・天候で曲を変える --------------------------------------------------------
//
// 保存は 1 キーに `"rain=<id>,day=<id>,night=<id>"`。条件ごとに別キーにすると、
// 3 つ設定しただけで台 1 つあたり 3 キー増える（プレイリストを 1 キーにしたのと同じ理由）。
//
// **評価するのは曲の切れ目と鳴らし始めだけ。** 鳴っている曲を夜になった瞬間に
// 切り替えると、その場に居る人には「勝手に止まった」としか見えない。

// 台（ワールド動的プロパティ）と個人BGM（プレイヤー動的プロパティ）で、持ち主と
// 選べる条件が違うだけで形はまったく同じなので、読み書きは共用にしてある。

function readConditionMap(holder, key, allowed) {
  const value = holder.getDynamicProperty(key);
  const map = {};
  if (typeof value !== "string" || value.length === 0) return map;
  for (const pair of value.split(",")) {
    const index = pair.indexOf("=");
    if (index <= 0) continue;
    const condition = pair.slice(0, index);
    const songId = pair.slice(index + 1);
    if (allowed.indexOf(condition) >= 0 && songId.length > 0) map[condition] = songId;
  }
  return map;
}

function writeConditionSong(holder, key, allowed, condition, songId) {
  const map = readConditionMap(holder, key, allowed);
  if (allowed.indexOf(condition) < 0) return map;
  if (typeof songId === "string" && songId.length > 0) map[condition] = songId;
  else delete map[condition];

  // 並びを一覧に固定しておくと、同じ設定なら常に同じ文字列になる。
  const parts = allowed.filter((name) => map[name]).map((name) => `${name}=${map[name]}`);
  holder.setDynamicProperty(key, parts.length === 0 ? undefined : parts.join(","));
  return map;
}

/** 設定されている条件と曲 id の対応。設定が無ければ空のオブジェクト。 */
export function getConditionSongs(dimensionId, location) {
  return readConditionMap(
    world,
    DP_JUKEBOX_CONDITION_PREFIX + blockKey(dimensionId, location),
    CONDITION_KEYS
  );
}

/** 1 つの条件に曲を割り当てる。songId に undefined を渡すとその条件を消す。 */
export function setConditionSong(dimensionId, location, condition, songId) {
  return writeConditionSong(
    world,
    DP_JUKEBOX_CONDITION_PREFIX + blockKey(dimensionId, location),
    CONDITION_KEYS,
    condition,
    songId
  );
}

/** 条件が 1 つでも設定されているか。UI の表示と、切れ目での判定の早期脱出に使う。 */
export function hasConditionSongs(dimensionId, location) {
  return Object.keys(getConditionSongs(dimensionId, location)).length > 0;
}

/**
 * 個人BGM の条件。台と違って「地下」が選べる（`SOLO_CONDITION_KEYS`）。
 *
 * 台は動かないので、その台にとって「地下かどうか」は常に同じ値になり条件にならない。
 * 動くのはプレイヤーのほうなので、地下はここでだけ意味を持つ。
 */
export function getSoloConditionSongs(player) {
  return readConditionMap(player, DP_PLAYER_CONDITION, SOLO_CONDITION_KEYS);
}

export function setSoloConditionSong(player, condition, songId) {
  return writeConditionSong(player, DP_PLAYER_CONDITION, SOLO_CONDITION_KEYS, condition, songId);
}

export function hasSoloConditionSongs(player) {
  return Object.keys(getSoloConditionSongs(player)).length > 0;
}

// --- 音符パーティクル ------------------------------------------------------------

/** 既定は出す（バニラのジュークボックスに合わせる）。うるさければ切れる。 */
export function getParticleEnabled(dimensionId, location) {
  return (
    world.getDynamicProperty(DP_JUKEBOX_PARTICLE_PREFIX + blockKey(dimensionId, location)) !== false
  );
}

export function setParticleEnabled(dimensionId, location, enabled) {
  // 既定が true なので、「出さない」ときだけ値を残す。
  world.setDynamicProperty(
    DP_JUKEBOX_PARTICLE_PREFIX + blockKey(dimensionId, location),
    enabled ? undefined : false
  );
  return Boolean(enabled);
}

// --- 曲と曲のあいだ ---------------------------------------------------------------
//
// 既定 0（今までどおり切れ目なしで次へ移る）。環境 BGM のように流しっぱなしにする
// 用途だと、曲が詰まって聞こえるので間を空けたくなる。

export function clampSongGap(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return 0;
  return Math.min(MAX_SONG_GAP_SECONDS, Math.max(0, Math.round(value)));
}

export function getSongGapSeconds(dimensionId, location) {
  const value = world.getDynamicProperty(DP_JUKEBOX_GAP_PREFIX + blockKey(dimensionId, location));
  return typeof value === "number" && Number.isFinite(value) ? clampSongGap(value) : 0;
}

export function setSongGapSeconds(dimensionId, location, seconds) {
  const value = clampSongGap(seconds);
  world.setDynamicProperty(
    DP_JUKEBOX_GAP_PREFIX + blockKey(dimensionId, location),
    value === 0 ? undefined : value
  );
  return value;
}

// --- 台のロック -----------------------------------------------------------------
//
// マルチで人の置いた台を勝手に触られるのを防ぐ。**壊すのは止められない**
// （それはワールドの保護設定の仕事で、このアドオンが半端に真似ると
//  「壊せないと思って油断する」ほうが危ない）。
// ロックした本人が二度と来なくなっても、壊せば記録ごと消えるので詰みはしない。

/** ロックしている人。掛かっていなければ undefined。 */
export function getJukeboxOwner(dimensionId, location) {
  const value = world.getDynamicProperty(DP_JUKEBOX_OWNER_PREFIX + blockKey(dimensionId, location));
  if (typeof value !== "string" || value.length === 0) return undefined;
  const index = value.indexOf("|");
  // 名前は表示のためだけに一緒に持つ（id だけだと「誰がロックしたか」を出せない）。
  if (index < 0) return { id: value, name: value };
  return { id: value.slice(0, index), name: value.slice(index + 1) || value.slice(0, index) };
}

/** player に undefined を渡すとロックを外す。 */
export function setJukeboxOwner(dimensionId, location, player) {
  const key = DP_JUKEBOX_OWNER_PREFIX + blockKey(dimensionId, location);
  if (!player || !player.id) {
    world.setDynamicProperty(key, undefined);
    return undefined;
  }
  const name = sanitizeJukeboxName(player.name || "") || String(player.id);
  world.setDynamicProperty(key, `${player.id}|${name}`);
  return { id: player.id, name };
}

/**
 * この人がこの台を操作してよいか。ロックが掛かっていなければ誰でもよい。
 *
 * **判定できないときは通す。** プレイヤーオブジェクトが取れないような場面で
 * 一律に断ると、ロックを掛けていない台まで触れなくなる。
 */
export function canOperateJukebox(dimensionId, location, player) {
  const owner = getJukeboxOwner(dimensionId, location);
  if (!owner) return true;
  if (!player || !player.id) return true;
  return owner.id === player.id;
}

// --- 曲名表示 ------------------------------------------------------------------

/** 既定は出さない。エンティティを増やす機能なので、欲しい人だけが入れる形にする。 */
export function getLabelEnabled(dimensionId, location) {
  return (
    world.getDynamicProperty(DP_JUKEBOX_LABEL_PREFIX + blockKey(dimensionId, location)) === true
  );
}

export function setLabelEnabled(dimensionId, location, enabled) {
  world.setDynamicProperty(
    DP_JUKEBOX_LABEL_PREFIX + blockKey(dimensionId, location),
    enabled ? true : undefined
  );
  return Boolean(enabled);
}

// --- 再生中のバー ----------------------------------------------------------------

/**
 * 既定は出さない。アクションバーは他のアドオンも使う場所なので、
 * 頼まれてもいないのに毎秒書き換えるのは行儀が悪い。
 */
export function getProgressEnabled(player) {
  return player.getDynamicProperty(DP_PLAYER_PROGRESS) === true;
}

export function setProgressEnabled(player, enabled) {
  player.setDynamicProperty(DP_PLAYER_PROGRESS, enabled ? true : undefined);
  return Boolean(enabled);
}

// --- 歌詞（字幕） ----------------------------------------------------------------
//
// 再生中のバーとまったく同じ持ち方（プレイヤーごと・既定 OFF）。
// 出す場所も同じアクションバーなので、両方 ON の人には歌詞を優先して出す
// （歌詞の無い曲・行の無い時間はバーが出る。詳細は playback.js 側）。

export function getLyricsEnabled(player) {
  return player.getDynamicProperty(DP_PLAYER_LYRICS) === true;
}

export function setLyricsEnabled(player, enabled) {
  player.setDynamicProperty(DP_PLAYER_LYRICS, enabled ? true : undefined);
  return Boolean(enabled);
}

// --- 台の設定を別の台へ写す ------------------------------------------------------
//
// 台を何台も並べると、同じ設定を台数ぶん手で繰り返すことになる。
// 生成ツール側の「音の設定を他の曲へ配る」と同じ発想で、1 台で詰めて配れるようにする。

/** 覚えている写し元（blockKey 文字列）。覚えていなければ undefined。 */
export function getCopySource(player) {
  const value = player.getDynamicProperty(DP_PLAYER_COPY_SOURCE);
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

export function setCopySource(player, key) {
  player.setDynamicProperty(DP_PLAYER_COPY_SOURCE, key || undefined);
  return key;
}

export function clearCopySource(player) {
  player.setDynamicProperty(DP_PLAYER_COPY_SOURCE, undefined);
}

/**
 * 写し元の設定を貼り先へ写す。引数はどちらも blockKey 文字列。
 *
 * **写し元に無い設定は貼り先でも消す。** 「写す」と言われて一部だけ残ると、
 * 2 台の設定が違うままになり、見比べても理由が分からない。
 * 動的プロパティに undefined を書くと消える（既定値に戻る）ので、それで足りる。
 *
 * @returns {number} 実際に変わった項目の数
 */
export function copyJukeboxSettings(sourceKey, targetKey) {
  if (!sourceKey || !targetKey || sourceKey === targetKey) return 0;
  let changed = 0;
  for (const prefix of COPYABLE_JUKEBOX_PREFIXES) {
    const value = world.getDynamicProperty(prefix + sourceKey);
    const current = world.getDynamicProperty(prefix + targetKey);
    if (value === current) continue;
    world.setDynamicProperty(prefix + targetKey, value);
    changed++;
  }
  return changed;
}

// --- 選曲装置 --------------------------------------------------------------------
//
// ジングル装置とほぼ同じ持ち方（ブロックごと・既定は何もしない）。違うのは
// **繋ぎ先の台に指示を出す**ところで、繋ぎ先そのものは memory.js の
// `getBlockLink` / `setBlockLink` が接頭辞を引数に取る形で共用している。

export function getSelectorSongId(dimensionId, location) {
  const value = world.getDynamicProperty(DP_SELECTOR_SONG_PREFIX + blockKey(dimensionId, location));
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

export function setSelectorSongId(dimensionId, location, songId) {
  world.setDynamicProperty(
    DP_SELECTOR_SONG_PREFIX + blockKey(dimensionId, location),
    songId || undefined
  );
  return songId;
}

/** 動作（鳴らす / 止める / 次の曲へ）。既定は「鳴らす」。 */
export function getSelectorAction(dimensionId, location) {
  const value = world.getDynamicProperty(
    DP_SELECTOR_ACTION_PREFIX + blockKey(dimensionId, location)
  );
  return SELECTOR_ACTIONS.includes(value) ? value : SELECTOR_PLAY;
}

export function setSelectorAction(dimensionId, location, action) {
  const next = SELECTOR_ACTIONS.includes(action) ? action : SELECTOR_PLAY;
  world.setDynamicProperty(
    DP_SELECTOR_ACTION_PREFIX + blockKey(dimensionId, location),
    // 既定と同じ値は書かない（記録を無駄に増やさない。他の設定と同じ規則）。
    next === SELECTOR_PLAY ? undefined : next
  );
  return next;
}

/**
 * 発火条件。**既定は `off`。** 置いただけのブロックが勝手に鳴り出さないため
 * （レッドストーン連動・感知・ジングル装置と同じ）。
 */
export function getSelectorTrigger(dimensionId, location) {
  const value = world.getDynamicProperty(
    DP_SELECTOR_TRIGGER_PREFIX + blockKey(dimensionId, location)
  );
  return [
    SELECTOR_TRIGGER_NEAR,
    SELECTOR_TRIGGER_REDSTONE,
    SELECTOR_TRIGGER_BOTH,
  ].includes(value)
    ? value
    : SELECTOR_TRIGGER_OFF;
}

export function setSelectorTrigger(dimensionId, location, trigger) {
  const allowed = [
    SELECTOR_TRIGGER_OFF,
    SELECTOR_TRIGGER_NEAR,
    SELECTOR_TRIGGER_REDSTONE,
    SELECTOR_TRIGGER_BOTH,
  ];
  const next = allowed.includes(trigger) ? trigger : SELECTOR_TRIGGER_OFF;
  world.setDynamicProperty(
    DP_SELECTOR_TRIGGER_PREFIX + blockKey(dimensionId, location),
    next === SELECTOR_TRIGGER_OFF ? undefined : next
  );
  return next;
}

export function clampSelectorRadius(value) {
  const number = Math.round(Number(value));
  if (!Number.isFinite(number)) return SELECTOR_RADIUS_DEFAULT;
  return Math.min(SELECTOR_MAX_RADIUS, Math.max(SELECTOR_MIN_RADIUS, number));
}

export function getSelectorRadius(dimensionId, location) {
  return clampSelectorRadius(
    readNumber(
      world,
      DP_SELECTOR_RADIUS_PREFIX + blockKey(dimensionId, location),
      SELECTOR_RADIUS_DEFAULT
    )
  );
}

export function setSelectorRadius(dimensionId, location, radius) {
  const next = clampSelectorRadius(radius);
  world.setDynamicProperty(
    DP_SELECTOR_RADIUS_PREFIX + blockKey(dimensionId, location),
    next === SELECTOR_RADIUS_DEFAULT ? undefined : next
  );
  return next;
}

// --- ジングル装置 ----------------------------------------------------------------
//
// 台とは無関係に単体で動くブロック。BGM を止めずに短い音を 1 回重ねる。

export function getJingleSongId(dimensionId, location) {
  const value = world.getDynamicProperty(DP_JINGLE_SONG_PREFIX + blockKey(dimensionId, location));
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

export function setJingleSongId(dimensionId, location, songId) {
  world.setDynamicProperty(
    DP_JINGLE_SONG_PREFIX + blockKey(dimensionId, location),
    typeof songId === "string" && songId.length > 0 ? songId : undefined
  );
  return songId;
}

export function clampJingleRadius(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return JINGLE_RADIUS_DEFAULT;
  return Math.min(JINGLE_MAX_RADIUS, Math.max(JINGLE_MIN_RADIUS, Math.round(value)));
}

export function getJingleRadius(dimensionId, location) {
  const value = world.getDynamicProperty(DP_JINGLE_RADIUS_PREFIX + blockKey(dimensionId, location));
  return typeof value === "number" && Number.isFinite(value)
    ? clampJingleRadius(value)
    : JINGLE_RADIUS_DEFAULT;
}

export function setJingleRadius(dimensionId, location, radius) {
  const value = clampJingleRadius(radius);
  world.setDynamicProperty(
    DP_JINGLE_RADIUS_PREFIX + blockKey(dimensionId, location),
    value === JINGLE_RADIUS_DEFAULT ? undefined : value
  );
  return value;
}

const JINGLE_TRIGGERS = [
  JINGLE_TRIGGER_OFF,
  JINGLE_TRIGGER_NEAR,
  JINGLE_TRIGGER_REDSTONE,
  JINGLE_TRIGGER_BOTH,
];

/** 既定は off。置いただけのブロックが鳴り出さないため（レッドストーン連動と同じ）。 */
export function getJingleTrigger(dimensionId, location) {
  const value = world.getDynamicProperty(DP_JINGLE_TRIGGER_PREFIX + blockKey(dimensionId, location));
  return JINGLE_TRIGGERS.indexOf(value) >= 0 ? value : JINGLE_TRIGGER_OFF;
}

export function setJingleTrigger(dimensionId, location, trigger) {
  const value = JINGLE_TRIGGERS.indexOf(trigger) >= 0 ? trigger : JINGLE_TRIGGER_OFF;
  world.setDynamicProperty(
    DP_JINGLE_TRIGGER_PREFIX + blockKey(dimensionId, location),
    value === JINGLE_TRIGGER_OFF ? undefined : value
  );
  return value;
}

export function jingleTriggerLabel(trigger) {
  if (trigger === JINGLE_TRIGGER_NEAR) return "人が入ったら";
  if (trigger === JINGLE_TRIGGER_REDSTONE) return "信号が入ったら";
  if (trigger === JINGLE_TRIGGER_BOTH) return "人か信号が入ったら";
  return "鳴らさない";
}

export const JINGLE_TRIGGER_CHOICES = [
  { value: JINGLE_TRIGGER_OFF, label: "鳴らさない" },
  { value: JINGLE_TRIGGER_NEAR, label: "人が入ったら" },
  { value: JINGLE_TRIGGER_REDSTONE, label: "信号が入ったら" },
  { value: JINGLE_TRIGGER_BOTH, label: "人か信号が入ったら" },
];

export function clearJingleSettings(dimensionId, location) {
  const key = blockKey(dimensionId, location);
  for (const prefix of JINGLE_BLOCK_KEY_PREFIXES) {
    world.setDynamicProperty(prefix + key, undefined);
  }
}

// --- 連続再生 ------------------------------------------------------------------

const PLAYLIST_MODES = [
  PLAYLIST_OFF,
  PLAYLIST_SEQUENCE,
  PLAYLIST_SHUFFLE,
  PLAYLIST_CUSTOM,
  PLAYLIST_CUSTOM_SHUFFLE,
];

export function getPlaylistMode(dimensionId, location) {
  const value = world.getDynamicProperty(
    DP_JUKEBOX_PLAYLIST_PREFIX + blockKey(dimensionId, location)
  );
  return PLAYLIST_MODES.indexOf(value) >= 0 ? value : PLAYLIST_OFF;
}

export function setPlaylistMode(dimensionId, location, mode) {
  const value = PLAYLIST_MODES.indexOf(mode) >= 0 ? mode : PLAYLIST_OFF;
  world.setDynamicProperty(
    DP_JUKEBOX_PLAYLIST_PREFIX + blockKey(dimensionId, location),
    value === PLAYLIST_OFF ? undefined : value
  );
  return value;
}

export function playlistModeLabel(mode) {
  if (mode === PLAYLIST_SEQUENCE) return "カテゴリを順番に";
  if (mode === PLAYLIST_SHUFFLE) return "カテゴリからランダム";
  if (mode === PLAYLIST_CUSTOM) return "プレイリストを順番に";
  if (mode === PLAYLIST_CUSTOM_SHUFFLE) return "プレイリストからランダム";
  return "選んだ曲だけ";
}

/** 自分で組んだ曲順を使うモードか。 */
export function usesCustomPlaylist(mode) {
  return mode === PLAYLIST_CUSTOM || mode === PLAYLIST_CUSTOM_SHUFFLE;
}

export const PLAYLIST_CHOICES = [
  { value: PLAYLIST_OFF, label: "選んだ曲だけ" },
  { value: PLAYLIST_SEQUENCE, label: "カテゴリを順番に" },
  { value: PLAYLIST_SHUFFLE, label: "カテゴリからランダム" },
  { value: PLAYLIST_CUSTOM, label: "プレイリストを順番に" },
  { value: PLAYLIST_CUSTOM_SHUFFLE, label: "プレイリストからランダム" },
];

// --- プレイリスト（自分で組んだ曲順） -------------------------------------------
//
// カテゴリ順・ランダムは「そのカテゴリ全部」しか選べないので、
// 「この 5 曲だけを、この順で」が作れなかった。曲 id をカンマで並べて持つ。
//
// **保存するのは曲 id だけ。** 曲そのものを持つとパックを作り直したときに
// 食い違うので、読むたびにカタログと突き合わせて、無くなった曲は落とす。

export function getPlaylistSongIds(dimensionId, location) {
  const value = world.getDynamicProperty(
    DP_JUKEBOX_SONGLIST_PREFIX + blockKey(dimensionId, location)
  );
  if (typeof value !== "string" || value.length === 0) return [];
  return value.split(",").filter((id) => id.length > 0);
}

export function setPlaylistSongIds(dimensionId, location, songIds) {
  const unique = [];
  for (const id of songIds || []) {
    // 同じ曲を二重に入れない。入れても「次の曲」の探し方が
    // 最初の 1 つしか見ないので、入れた本人に説明できない動きになる。
    if (typeof id === "string" && id.length > 0 && unique.indexOf(id) < 0) {
      unique.push(id);
    }
    if (unique.length >= MAX_PLAYLIST_LENGTH) break;
  }
  world.setDynamicProperty(
    DP_JUKEBOX_SONGLIST_PREFIX + blockKey(dimensionId, location),
    unique.length === 0 ? undefined : unique.join(",")
  );
  return unique;
}

/**
 * プレイリストを曲の実体に直す。**無くなった曲は落とす。**
 *
 * パックを作り直して曲が消えると id だけが残る。そのまま鳴らそうとすると
 * 「未定義のサウンドイベント」になるので、ここで振るい落とす。
 */
export function resolvePlaylist(catalog, songIds) {
  const byId = new Map();
  for (const category of catalog.categories) {
    for (const song of category.songs) byId.set(song.id, song);
  }
  const resolved = [];
  for (const id of songIds) {
    const song = byId.get(id);
    if (song) resolved.push(song);
  }
  return resolved;
}

// --- 次の曲リクエストキュー ------------------------------------------------------
//
// プレイリスト（自分で組んだ曲順）とは別物。プレイリストは「鳴り終わったら
// 次はこの並びで」という**恒常的な設定**だが、こちらは「次の1曲だけ差し込みたい」
// という**その場限りの予約**。マルチで複数人が触るジュークボックスだと、
// 曲を選ぶたびに今の曲が強制的に差し替わるので、鳴っている曲を止めずに
// 次の曲を予約できる経路が要る。
//
// 保存の形はプレイリストと同じ（曲 id をカンマで並べる）。

export function getQueueSongIds(dimensionId, location) {
  const value = world.getDynamicProperty(DP_JUKEBOX_QUEUE_PREFIX + blockKey(dimensionId, location));
  if (typeof value !== "string" || value.length === 0) return [];
  return value.split(",").filter((id) => id.length > 0);
}

export function setQueueSongIds(dimensionId, location, songIds) {
  const capped = (songIds || []).filter((id) => typeof id === "string" && id.length > 0).slice(0, MAX_QUEUE_LENGTH);
  world.setDynamicProperty(
    DP_JUKEBOX_QUEUE_PREFIX + blockKey(dimensionId, location),
    capped.length === 0 ? undefined : capped.join(",")
  );
  return capped;
}

/**
 * 予約に 1 曲足す。
 * @returns {{ok: boolean, reason?: string, position?: number}}
 */
export function enqueueSong(dimensionId, location, songId) {
  const ids = getQueueSongIds(dimensionId, location);
  if (ids.indexOf(songId) >= 0) return { ok: false, reason: "duplicate" };
  if (ids.length >= MAX_QUEUE_LENGTH) return { ok: false, reason: "full" };
  setQueueSongIds(dimensionId, location, [...ids, songId]);
  return { ok: true, position: ids.length + 1 };
}

/** 先頭の1件を取り出して外す。無ければ undefined。 */
export function popQueueSongId(dimensionId, location) {
  const ids = getQueueSongIds(dimensionId, location);
  if (ids.length === 0) return undefined;
  const [first, ...rest] = ids;
  setQueueSongIds(dimensionId, location, rest);
  return first;
}

export function removeQueuedSong(dimensionId, location, songId) {
  const ids = getQueueSongIds(dimensionId, location);
  return setQueueSongIds(dimensionId, location, ids.filter((id) => id !== songId));
}

// --- 投票で次の曲を決める --------------------------------------------------------
//
// 既定は無効（レッドストーンと同じ理由。設置しただけのブロックが勝手な挙動に
// ならないようにする）。有効にすると、曲の選択が「即再生」ではなく「投票」になる
// （投票の集計そのものは voting.js が担う。ここは有効・無効のスイッチだけ持つ）。

export function getVotingEnabled(dimensionId, location) {
  return world.getDynamicProperty(DP_JUKEBOX_VOTE_PREFIX + blockKey(dimensionId, location)) === true;
}

export function setVotingEnabled(dimensionId, location, enabled) {
  world.setDynamicProperty(
    DP_JUKEBOX_VOTE_PREFIX + blockKey(dimensionId, location),
    enabled ? true : undefined
  );
  return Boolean(enabled);
}

// --- ループ ------------------------------------------------------------------

// 曲がループするかは生成ツールで曲ごとに決める（FR-8）。ここで足すのは
// 「出来上がったアドオンを作り直さずに現地で切り替えたい」という別の要求への対応で、
// 曲データ側の値は**既定値**として残る（LOOP_DEFAULT なら曲の設定に従う）。
//
// 保存単位は音量と同じ考え方:
//   ジュークボックス型 … ブロックごと（その場の全員が聞く音なので設置した側が決める）
//   個人BGM型         … プレイヤーごと

const LOOP_MODES = [LOOP_DEFAULT, LOOP_ON, LOOP_OFF];

function readLoopMode(holder, key) {
  const value = holder.getDynamicProperty(key);
  return LOOP_MODES.indexOf(value) >= 0 ? value : LOOP_DEFAULT;
}

export function getJukeboxLoopMode(dimensionId, location) {
  return readLoopMode(world, DP_JUKEBOX_LOOP_PREFIX + blockKey(dimensionId, location));
}

export function setJukeboxLoopMode(dimensionId, location, mode) {
  const value = LOOP_MODES.indexOf(mode) >= 0 ? mode : LOOP_DEFAULT;
  // 既定値なら記録を残さない。
  world.setDynamicProperty(
    DP_JUKEBOX_LOOP_PREFIX + blockKey(dimensionId, location),
    value === LOOP_DEFAULT ? undefined : value
  );
  return value;
}

export function getSoloLoopMode(player) {
  return readLoopMode(player, DP_PLAYER_LOOP);
}

export function setSoloLoopMode(player, mode) {
  const value = LOOP_MODES.indexOf(mode) >= 0 ? mode : LOOP_DEFAULT;
  player.setDynamicProperty(DP_PLAYER_LOOP, value === LOOP_DEFAULT ? undefined : value);
  return value;
}

/** 曲データの loop とゲーム内の設定から、実際にループするかを決める。 */
export function resolveLoop(songLoop, mode) {
  if (mode === LOOP_ON) return true;
  if (mode === LOOP_OFF) return false;
  return Boolean(songLoop);
}

export function loopModeLabel(mode) {
  if (mode === LOOP_ON) return "常に";
  if (mode === LOOP_OFF) return "1回だけ";
  return "曲ごと";
}

/**
 * 選択肢としての並び。
 * 押した回数で回すのではなく**一発で選ばせる**ので、この順がそのまま画面に出る。
 */
export const LOOP_CHOICES = [
  { value: LOOP_DEFAULT, label: "曲ごと" },
  { value: LOOP_OFF, label: "1回だけ" },
  { value: LOOP_ON, label: "常に" },
];

// --- ブロックごとの名前 --------------------------------------------------------

/**
 * 保存してよい形に整える。
 *
 * `§` はフォーマットコードとして解釈されるので落とす。名前は
 * メニューの本文やリモコンのロアにそのまま差し込むので、色や装飾を通すと
 * 「以降の行が全部その色になる」形で表示が崩れる。改行・タブも同じ理由で潰す。
 */
export function sanitizeJukeboxName(value) {
  if (typeof value !== "string") return "";
  const cleaned = value
    .replace(/§./g, "")
    .replace(/§/g, "")
    .replace(/[\r\n\t]+/g, " ")
    .trim();
  return cleaned.slice(0, MAX_JUKEBOX_NAME_LENGTH).trim();
}

/** ブロックごとの名前。付いていなければ undefined。 */
export function getJukeboxName(dimensionId, location) {
  const value = world.getDynamicProperty(DP_JUKEBOX_NAME_PREFIX + blockKey(dimensionId, location));
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

/**
 * 名前を付ける。空文字（や空白だけ）を渡すと名前を消す。
 * @returns {string|undefined} 実際に保存された名前
 */
export function setJukeboxName(dimensionId, location, name) {
  const cleaned = sanitizeJukeboxName(name);
  const key = DP_JUKEBOX_NAME_PREFIX + blockKey(dimensionId, location);
  world.setDynamicProperty(key, cleaned.length > 0 ? cleaned : undefined);
  return cleaned.length > 0 ? cleaned : undefined;
}

/** プレイヤーごとの個人BGM音量（既定 1.0）。 */
export function getSoloVolume(player) {
  return readNumber(player, DP_PLAYER_VOLUME, 1);
}

export function setSoloVolume(player, value) {
  const volume = clampVolume(value);
  player.setDynamicProperty(DP_PLAYER_VOLUME, volume === 1 ? undefined : volume);
}

/**
 * 個人BGM型の既定の再生方式は playsound。
 *
 * 仕様書 6-2 は `/music` を指定しているが、実機で鳴らなかった（2026-08-02）。
 * サウンドイベントを record カテゴリにした（= ジュークボックス型の距離減衰を
 * 成立させるために必要）ことで、`/music` が受け付ける見込みはさらに薄い。
 * `/playsound` を本人だけに距離減衰なしで鳴らす方式は、ジュークボックス型が
 * 鳴っている以上確実に動くので、こちらを既定にする。
 * `/music` 方式も設定から選べるようにしてある。
 */
export const DEFAULT_SOLO_MODE = SOLO_MODE_PLAYSOUND;

/** プレイヤーごとの個人BGM再生方式。 */
export function getSoloMode(player) {
  const value = player.getDynamicProperty(DP_PLAYER_SOLO_MODE);
  if (value === SOLO_MODE_PLAYSOUND) return SOLO_MODE_PLAYSOUND;
  if (value === SOLO_MODE_MUSIC) return SOLO_MODE_MUSIC;
  return DEFAULT_SOLO_MODE;
}

export function setSoloMode(player, mode) {
  const value = mode === SOLO_MODE_MUSIC ? SOLO_MODE_MUSIC : SOLO_MODE_PLAYSOUND;
  // 既定と同じなら記録を残さない。
  player.setDynamicProperty(
    DP_PLAYER_SOLO_MODE,
    value === DEFAULT_SOLO_MODE ? undefined : value
  );
}

/**
 * プレイヤーごとのジュークボックス音量の倍率（既定 1.0）。
 *
 * 台の音量（ブロックごと）とは掛け合わせる関係で、置き換えではない。
 * 台の側は「設置した人が決める全体の大きさ」、こちらは「自分にはうるさい」を
 * 本人が下げるためのもの。0% にすると自分にだけ聞こえなくなる。
 */
export function getPlayerJukeboxVolume(player) {
  return readNumber(player, DP_PLAYER_JUKEBOX_VOLUME, 1);
}

export function setPlayerJukeboxVolume(player, value) {
  const volume = clampVolume(value);
  player.setDynamicProperty(DP_PLAYER_JUKEBOX_VOLUME, volume === 1 ? undefined : volume);
  return volume;
}

/** 曲データの音量と、ゲーム内で設定された音量を掛け合わせた実効音量。 */
export function effectiveVolume(songVolume, settingVolume) {
  return clampVolume(clampVolume(songVolume) * clampVolume(settingVolume));
}
