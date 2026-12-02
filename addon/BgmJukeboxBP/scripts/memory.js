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
  DP_SPEAKER_LINK_PREFIX,
  DP_PLAY_COUNTS,
  JUKEBOX_BLOCK_KEY_PREFIXES,
  SPEAKER_BLOCK_KEY_PREFIXES,
  JINGLE_BLOCK_KEY_PREFIXES,
  MAX_TRACKED_PLAY_COUNTS,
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
  return listBlockMemory(JUKEBOX_BLOCK_KEY_PREFIXES);
}

/**
 * 接頭辞の一覧に当てはまるキーから座標を拾う。ジュークボックスとスピーカーで共用。
 *
 * **種類ごとの一覧をそのまま渡す**（混ぜない）。巡回する側（選曲装置）も
 * ここから座標を拾うので export している。
 */
export function listBlockMemory(prefixes) {
  const entries = new Map();
  for (const id of world.getDynamicPropertyIds()) {
    const prefix = prefixes.find((candidate) => id.startsWith(candidate));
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

// --- 台に繋ぐブロック（スピーカー・エリア標・拡声器） -------------------------------
//
// 繋ぎ先は**繋いだ側のブロック**に持たせる。台の側に「繋がっているものの一覧」を
// 持たせると、そちらを壊したときに台の側を直しに行かないと古い座標が残る
// （壊されたのは繋いだ側なので、台の破壊イベントでは気づけない）。
// 繋いだ側に持たせれば、そのブロックが消えたときに一緒に消える。
//
// 3 種類とも形がまったく同じなので、接頭辞を引数に取る 1 組の関数で共用する。
// **接頭辞の一覧だけは種類ごとに分けてある**（混ぜると、ある種類の掃除が
// 別の種類の記録を「そこにそのブロックが無い」と判断して消してしまう）。

/** この繋ぎ元ブロックの繋ぎ先（ジュークボックスの blockKey 文字列）。 */
export function getBlockLink(prefix, dimensionId, location) {
  return readString(world, prefix + blockKey(dimensionId, location));
}

export function setBlockLink(prefix, dimensionId, location, jukeboxKey) {
  world.setDynamicProperty(prefix + blockKey(dimensionId, location), jukeboxKey || undefined);
}

/** この座標に紐づく記録を、渡された接頭辞ぶんまとめて消す。 */
export function clearBlockMemory(prefixes, dimensionId, location) {
  const key = blockKey(dimensionId, location);
  for (const prefix of prefixes) {
    world.setDynamicProperty(prefix + key, undefined);
  }
}

/**
 * ある台に繋がっているブロックの座標。
 *
 * 台の側から引くには全部を舐めるしかないが、呼ばれるのは曲を鳴らし始めるときだけ
 * （曲 1 本につき 1 回）なので、素直に舐めている。
 * ponytail: 線形走査。台ごとの索引を持つのは繋いだブロックが三桁になってから。
 */
export function listLinkedTo(prefix, jukeboxKey) {
  const linked = [];
  for (const entry of listBlockMemory([prefix])) {
    if (getBlockLink(prefix, entry.dimensionId, entry.location) === jukeboxKey) linked.push(entry);
  }
  return linked;
}

/**
 * 孤立した繋ぎ元の記録を掃除する。ジュークボックス側と同じ理由・同じ作法
 * （判定できないものには触らない）。
 */
export function sweepOrphanedLinkMemory(prefixes, isBlockAt, budget = SWEEP_BUDGET) {
  let checked = 0;
  let removed = 0;
  let skipped = 0;
  for (const entry of listBlockMemory(prefixes)) {
    if (checked >= budget) break;
    checked += 1;
    const state = isBlockAt(entry.dimensionId, entry.location);
    if (state === false) {
      clearBlockMemory(prefixes, entry.dimensionId, entry.location);
      removed += 1;
    } else if (state === undefined) {
      skipped += 1;
    }
  }
  return { checked, removed, skipped };
}

// スピーカー専用の呼び名。中身は上の共用関数そのままで、呼ぶ側から読みやすくするためだけのもの。
export function getSpeakerLink(dimensionId, location) {
  return getBlockLink(DP_SPEAKER_LINK_PREFIX, dimensionId, location);
}

export function setSpeakerLink(dimensionId, location, jukeboxKey) {
  setBlockLink(DP_SPEAKER_LINK_PREFIX, dimensionId, location, jukeboxKey);
}

export function clearSpeakerMemory(dimensionId, location) {
  clearBlockMemory(SPEAKER_BLOCK_KEY_PREFIXES, dimensionId, location);
}

export function listSpeakerMemory() {
  return listBlockMemory(SPEAKER_BLOCK_KEY_PREFIXES);
}

export function listSpeakersFor(jukeboxKey) {
  return listLinkedTo(DP_SPEAKER_LINK_PREFIX, jukeboxKey);
}

export function sweepOrphanedSpeakerMemory(isSpeakerAt, budget = SWEEP_BUDGET) {
  return sweepOrphanedLinkMemory(SPEAKER_BLOCK_KEY_PREFIXES, isSpeakerAt, budget);
}

// --- ジングル装置 --------------------------------------------------------------
//
// 台に繋がらない独立したブロックなので繋ぎ先は持たないが、座標をキーにした記録
// （曲・範囲・発火条件）がある点は同じ。掃除も同じ作法で、やはり**別の一覧**。

export function clearJingleMemory(dimensionId, location) {
  clearBlockMemory(JINGLE_BLOCK_KEY_PREFIXES, dimensionId, location);
}

export function listJingleMemory() {
  return listBlockMemory(JINGLE_BLOCK_KEY_PREFIXES);
}

export function sweepOrphanedJingleMemory(isJingleAt, budget = SWEEP_BUDGET) {
  return sweepOrphanedLinkMemory(JINGLE_BLOCK_KEY_PREFIXES, isJingleAt, budget);
}

// --- 再生回数 ------------------------------------------------------------------
//
// 「どの曲がよく鳴っているか」と「入れたのに一度も鳴っていない曲」を見るためのもの。
// ワールドに 1 キー（曲ごとに別キーにすると曲数ぶんキーが増える）。
//
// **数えるのは曲が変わったときだけ。** ループの掛け直しで数えると、長さの違いが
// そのまま回数の差になって「よく鳴っている曲」が「短い曲」の一覧になる。

export function getPlayCounts() {
  const counts = new Map();
  const value = world.getDynamicProperty(DP_PLAY_COUNTS);
  if (typeof value !== "string" || value.length === 0) return counts;
  for (const pair of value.split(",")) {
    const index = pair.lastIndexOf("=");
    if (index <= 0) continue;
    const songId = pair.slice(0, index);
    const count = Number(pair.slice(index + 1));
    if (songId.length > 0 && Number.isFinite(count) && count > 0) counts.set(songId, count);
  }
  return counts;
}

function writePlayCounts(counts) {
  // 上限を超えたら少ないものから落とす。1 キーに収める以上どこかで止めないと
  // 際限なく伸びるが、落とすなら「よく鳴っている曲」の役に立たないほうから。
  let entries = [...counts.entries()].filter(([, count]) => count > 0);
  if (entries.length > MAX_TRACKED_PLAY_COUNTS) {
    entries.sort((a, b) => b[1] - a[1]);
    entries = entries.slice(0, MAX_TRACKED_PLAY_COUNTS);
  }
  world.setDynamicProperty(
    DP_PLAY_COUNTS,
    entries.length === 0 ? undefined : entries.map(([id, count]) => `${id}=${count}`).join(",")
  );
}

/** 1 曲ぶん数える。@returns {number} 数えたあとの回数 */
export function bumpPlayCount(songId) {
  if (typeof songId !== "string" || songId.length === 0) return 0;
  // 曲 id に区切り文字が入っていると読み戻せなくなる。入り得ないが、
  // 手書きのカタログもある以上ここで弾いておく（数えないだけで再生はできる）。
  if (songId.indexOf(",") >= 0 || songId.indexOf("=") >= 0) return 0;
  const counts = getPlayCounts();
  const next = (counts.get(songId) || 0) + 1;
  counts.set(songId, next);
  writePlayCounts(counts);
  return next;
}

export function resetPlayCounts() {
  world.setDynamicProperty(DP_PLAY_COUNTS, undefined);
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
