// お気に入りと「最近かけた曲」（どちらもプレイヤーごと）。
//
// 2 つを同じファイルに置いているのは、**どちらも「プレイヤーごとの曲 id の一覧」**
// という同じ形だから。読み出しも `resolveFavorites` をそのまま使い回せる。
// 違うのは**登録の操作が要るか要らないか**だけ:
//   - お気に入り: プレイヤーが「追加」を押したときだけ入る。外すのも手で。上限まで溜まる。
//   - 最近かけた曲: 曲を鳴らすたび勝手に入る（`pushHistory`）。新しい順で、
//     同じ曲は先頭に上がり直し、`MAX_HISTORY` を超えたら古いほうから消える。
//
// **保存単位はプレイヤー動的プロパティ。** ジュークボックス型・個人BGM型どちらで
// 聴いた曲でも、同じ一覧から呼び出せるようにするため（ブロックごとに持つと、
// 別のジュークボックスからは前回のお気に入りが見えなくなる）。
//
// 保存するのは`プレイリスト`と同じ考え方で**曲 id だけ**。曲そのものを持つと
// パックを作り直したときに食い違うので、読むたびにカタログと突き合わせて、
// 無くなった曲は落とす（settings.js の resolvePlaylist と同じ理由）。

import {
  DP_PLAYER_FAVORITES,
  DP_PLAYER_HISTORY,
  MAX_FAVORITES,
  MAX_HISTORY,
} from "./constants.js";

// 保存の形はお気に入りも履歴も同じ（曲 id をカンマで繋いだ 1 本の文字列）。
function readIds(player, key) {
  const value = player.getDynamicProperty(key);
  if (typeof value !== "string" || value.length === 0) return [];
  return value.split(",").filter((id) => id.length > 0);
}

function saveIds(player, key, ids) {
  player.setDynamicProperty(key, ids.length === 0 ? undefined : ids.join(","));
}

/** プレイヤーが登録しているお気に入りの曲 id（登録順）。 */
export function getFavoriteSongIds(player) {
  return readIds(player, DP_PLAYER_FAVORITES);
}

function saveFavoriteSongIds(player, ids) {
  saveIds(player, DP_PLAYER_FAVORITES, ids);
}

export function isFavorite(player, songId) {
  return getFavoriteSongIds(player).indexOf(songId) >= 0;
}

/**
 * 登録⇄解除を切り替える。
 * @returns {{favorited: boolean, full?: boolean}} 切り替えた後の状態。
 *   `full` は上限で追加できなかった場合に true（解除には影響しない）。
 */
export function toggleFavorite(player, songId) {
  const ids = getFavoriteSongIds(player);
  const index = ids.indexOf(songId);
  if (index >= 0) {
    ids.splice(index, 1);
    saveFavoriteSongIds(player, ids);
    return { favorited: false };
  }
  if (ids.length >= MAX_FAVORITES) {
    return { favorited: false, full: true };
  }
  ids.push(songId);
  saveFavoriteSongIds(player, ids);
  return { favorited: true };
}

export function removeFavorite(player, songId) {
  const ids = getFavoriteSongIds(player);
  const next = ids.filter((id) => id !== songId);
  if (next.length !== ids.length) saveFavoriteSongIds(player, next);
  return next;
}

/**
 * お気に入りを曲の実体に直す。**無くなった曲は落とす。**
 * `settings.js` の `resolvePlaylist` と同じ形。
 */
export function resolveFavorites(catalog, songIds) {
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

/** 最近かけた曲の曲 id（**新しい順**）。消えた曲は `resolveFavorites` で落とす。 */
export function getHistorySongIds(player) {
  return readIds(player, DP_PLAYER_HISTORY);
}

/**
 * 鳴らした曲を履歴の先頭へ入れる。
 *
 * 同じ曲を二度入れない（入れっぱなしだと 1 曲を繰り返しただけで履歴が埋まり、
 * 「行ったり来たりする数曲」を出せなくなる）。既にあるものは先頭へ持ち上げる。
 */
export function pushHistory(player, songId) {
  if (typeof songId !== "string" || songId.length === 0) return;
  const ids = getHistorySongIds(player).filter((id) => id !== songId);
  ids.unshift(songId);
  if (ids.length > MAX_HISTORY) ids.length = MAX_HISTORY;
  saveIds(player, DP_PLAYER_HISTORY, ids);
}
