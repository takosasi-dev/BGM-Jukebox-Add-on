// お気に入り（プレイヤーごと）。
//
// **保存単位はプレイヤー動的プロパティ。** ジュークボックス型・個人BGM型どちらで
// 聴いた曲でも、同じ一覧から呼び出せるようにするため（ブロックごとに持つと、
// 別のジュークボックスからは前回のお気に入りが見えなくなる）。
//
// 保存するのは`プレイリスト`と同じ考え方で**曲 id だけ**。曲そのものを持つと
// パックを作り直したときに食い違うので、読むたびにカタログと突き合わせて、
// 無くなった曲は落とす（settings.js の resolvePlaylist と同じ理由）。

import { DP_PLAYER_FAVORITES, MAX_FAVORITES } from "./constants.js";

/** プレイヤーが登録しているお気に入りの曲 id（登録順）。 */
export function getFavoriteSongIds(player) {
  const value = player.getDynamicProperty(DP_PLAYER_FAVORITES);
  if (typeof value !== "string" || value.length === 0) return [];
  return value.split(",").filter((id) => id.length > 0);
}

function saveFavoriteSongIds(player, ids) {
  player.setDynamicProperty(DP_PLAYER_FAVORITES, ids.length === 0 ? undefined : ids.join(","));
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
