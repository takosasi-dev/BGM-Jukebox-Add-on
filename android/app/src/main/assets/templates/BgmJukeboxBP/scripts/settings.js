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
  MAX_PLAYLIST_LENGTH,
  MAX_QUEUE_LENGTH,
  DP_PLAYER_VOLUME,
  DP_PLAYER_SOLO_MODE,
  DP_PLAYER_LOOP,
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

/** 曲データの音量と、ゲーム内で設定された音量を掛け合わせた実効音量。 */
export function effectiveVolume(songVolume, settingVolume) {
  return clampVolume(clampVolume(songVolume) * clampVolume(settingVolume));
}
