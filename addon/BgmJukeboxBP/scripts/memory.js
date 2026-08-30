// 5.3「前回の曲」の記憶。
//
// - 個人BGM型 : プレイヤー動的プロパティ（ワールドを跨いでも保持される）
// - ジュークボックス型 : ワールド動的プロパティ 1ブロック1キー
//
// ブロック単位の動的プロパティは Bedrock Script API に存在しないため（Q-1 の検証結果、
// L:\統合駆動系アドオン で実機確認済み）、座標をキーに埋め込んだワールド動的プロパティを使う。

import { world } from "@minecraft/server";
import {
  DP_PLAYER_LAST_SONG,
  DP_JUKEBOX_LAST_SONG_PREFIX,
  DP_JUKEBOX_LAST_EVENT_PREFIX,
  JUKEBOX_BLOCK_KEY_PREFIXES,
  SWEEP_BUDGET,
  blockKey,
  parseBlockKey,
} from "./constants.js";

function readString(holder, key) {
  const value = holder.getDynamicProperty(key);
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

/** 個人BGM型: 直前に再生した曲の id を覚える。 */
export function setSoloLastSong(player, songId) {
  player.setDynamicProperty(DP_PLAYER_LAST_SONG, songId);
}

export function getSoloLastSong(player) {
  return readString(player, DP_PLAYER_LAST_SONG);
}

/** ジュークボックス型: ブロックごとに直前の曲 id とサウンドイベント名を覚える。 */
export function setJukeboxLastSong(dimensionId, location, songId, soundEvent) {
  const key = blockKey(dimensionId, location);
  world.setDynamicProperty(DP_JUKEBOX_LAST_SONG_PREFIX + key, songId);
  world.setDynamicProperty(DP_JUKEBOX_LAST_EVENT_PREFIX + key, soundEvent);
}

export function getJukeboxLastSong(dimensionId, location) {
  return readString(world, DP_JUKEBOX_LAST_SONG_PREFIX + blockKey(dimensionId, location));
}

/**
 * 停止コマンドに渡すサウンドイベント名。
 * 再生直後にワールドが再読み込みされてメモリ上の再生状態が消えても、
 * これが残っていれば /stopsound に渡すべき名前が分かる。
 */
export function getJukeboxLastSoundEvent(dimensionId, location) {
  return readString(world, DP_JUKEBOX_LAST_EVENT_PREFIX + blockKey(dimensionId, location));
}

/**
 * ブロックが壊されたら、そのブロックのキーを残さず消す。
 * 「前回の曲」だけでなく音量や名前も含めて全部消す（constants の一覧が基準）。
 */
export function clearJukeboxMemory(dimensionId, location) {
  const key = blockKey(dimensionId, location);
  for (const prefix of JUKEBOX_BLOCK_KEY_PREFIXES) {
    world.setDynamicProperty(prefix + key, undefined);
  }
}

/**
 * 保存されているジュークボックスの座標一覧。
 *
 * 「前回の曲」だけを見ると、一度も再生せずに名前や音量だけ付けたブロックを
 * 見落として、その記録が永久に残る。ブロック単位のキー全種類から拾って重複を除く。
 * 解釈できないキーはその場で捨てる（残しておいても使い道が無いため）。
 */
export function listJukeboxMemory() {
  const entries = new Map();
  for (const id of world.getDynamicPropertyIds()) {
    const prefix = JUKEBOX_BLOCK_KEY_PREFIXES.find((candidate) => id.startsWith(candidate));
    if (!prefix) continue;
    const rawKey = id.slice(prefix.length);
    const parsed = parseBlockKey(rawKey);
    if (!parsed) {
      world.setDynamicProperty(id, undefined);
      continue;
    }
    if (!entries.has(rawKey)) entries.set(rawKey, parsed);
  }
  return [...entries.values()];
}

/**
 * 孤立した記録を掃除する。
 *
 * ブロックの破壊はイベントで拾っているが、`/setblock` や `/fill`、ワールド編集で
 * 消された場合はイベントが飛ばず、そのブロックのキーだけが残り続ける。
 * ループは次のタイマーで止まるので実害は無いが、放っておくと増える一方なので回収する。
 *
 * @param isJukeboxAt (dimensionId, location) => true | false | undefined
 *        undefined は「チャンクが読み込まれていなくて判定できない」。
 *        判定できないものには触らない（読み込まれていないだけの生きたブロックを
 *        消してしまうと「前回の曲」が理由もなく消える）。
 */
export function sweepOrphanedJukeboxMemory(isJukeboxAt, budget = SWEEP_BUDGET) {
  let checked = 0;
  let removed = 0;
  let skipped = 0;
  for (const entry of listJukeboxMemory()) {
    if (checked >= budget) break;
    checked += 1;
    const state = isJukeboxAt(entry.dimensionId, entry.location);
    if (state === false) {
      clearJukeboxMemory(entry.dimensionId, entry.location);
      removed += 1;
    } else if (state === undefined) {
      skipped += 1;
    }
  }
  return { checked, removed, skipped };
}
