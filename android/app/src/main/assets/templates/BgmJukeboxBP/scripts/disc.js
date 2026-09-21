// BGMディスク（bgmjb:bgm_disc）に焼いた曲の記憶。
//
// 曲は「ディスク 1 枚ごと」に持たせる。チェストに入れて渡せる・重ねて持てることが
// このアイテムの意味なので、リモコンと同じく ItemStack のロア（説明文）へ
// 曲 id をそのまま埋める。持ち物画面で何の曲かが読めるのも狙いどおり。
//
// **リモコン（remote.js）と違い、プレイヤー動的プロパティへの控えは作らない。**
// 控えはプレイヤー 1 人につき 1 つしか持てないので、ディスクが 2 枚あると
// どちらの曲か分からなくなり、渡した相手には何も引き継がれない。
// 「アイテムそのものが持ち物」であることがこの機能の本質なので、
// ロアへ書けなかったときは代用せず素直に失敗を返す（呼び出し側がチャットで知らせる）。
//
// 手に持っているアイテムを書き換える経路は、インベントリコンポーネントや
// selectedSlotIndex の名前が版によって違うなど環境差で失敗しうる。
// remote.js と同じく、書いたあと読み直して確かめられた場合だけ成功とする。

import { ITEM_DISC_ID } from "./constants.js";

/** ロアに書き込む行の目印。§8 は濃い灰色で、人が読む行と区別できるようにしてある。 */
export const DISC_LORE_TAG = "§8bgmjb:song|";

/**
 * 曲名をロアに載せてよい形に整える。
 *
 * `§` はフォーマットコードとして解釈されるので落とす。通すと「以降の行が全部その色になる」
 * 形で表示が崩れ、目印の行まで巻き添えになる。改行・タブも同じ理由で潰す。
 * （settings.js の sanitizeJukeboxName と同じ判断。ディスクは曲名を映すだけで
 *   保存はしないため、依存を増やさずここで完結させている。）
 */
function sanitizeSongName(value) {
  if (typeof value !== "string") return "";
  return value
    .replace(/§./g, "")
    .replace(/§/g, "")
    .replace(/[\r\n\t]+/g, " ")
    .trim();
}

/**
 * ロアの行。1 行目が人の読む行、2 行目が目印付きの正本。
 * 曲名が無い（カタログから消えた曲など）ときは id をそのまま見せる。
 * 空白のままにすると「何も入っていないディスク」と見分けが付かないため。
 */
export function buildDiscLore(songId, songName) {
  const name = sanitizeSongName(songName) || String(songId);
  return [`§7曲: §f${name}`, `${DISC_LORE_TAG}${songId}`];
}

/** ロアの行の配列から曲 id を取り出す。無ければ undefined。 */
export function readDiscSongId(lore) {
  if (!Array.isArray(lore)) return undefined;
  for (const line of lore) {
    if (typeof line !== "string" || !line.startsWith(DISC_LORE_TAG)) continue;
    const songId = line.slice(DISC_LORE_TAG.length);
    if (songId.length > 0) return songId;
  }
  return undefined;
}

// --- 手に持っているディスク ---------------------------------------------------

function heldSlotIndex(player) {
  if (typeof player.selectedSlotIndex === "number") return player.selectedSlotIndex;
  // 古い版では selectedSlot という名前だった。
  if (typeof player.selectedSlot === "number") return player.selectedSlot;
  return undefined;
}

function playerContainer(player) {
  try {
    const component = player.getComponent ? player.getComponent("minecraft:inventory") : undefined;
    return component ? component.container : undefined;
  } catch (err) {
    return undefined;
  }
}

/**
 * 手に持っているディスクとその置き場所。持っていなければ undefined。
 * @returns {{item: object, slot: number, container: object}|undefined}
 */
export function getHeldDisc(player) {
  const slot = heldSlotIndex(player);
  const container = playerContainer(player);
  if (slot === undefined || !container) return undefined;
  let item;
  try {
    item = container.getItem(slot);
  } catch (err) {
    return undefined;
  }
  if (!item || item.typeId !== ITEM_DISC_ID) return undefined;
  return { item, slot, container };
}

function itemSongId(item) {
  if (!item || typeof item.getLore !== "function") return undefined;
  try {
    return readDiscSongId(item.getLore());
  } catch (err) {
    return undefined;
  }
}

/** 手に持っているディスクに焼かれている曲 id。 */
export function getHeldDiscSongId(player) {
  const held = getHeldDisc(player);
  return held ? itemSongId(held.item) : undefined;
}

/**
 * 手に持っているディスクのロアを書き換え、読み直して確かめる。
 * 例外にならずに無視される環境（読み取り専用のコンテナ）があるので、
 * 書けたかどうかは戻り値ではなく実際の中身で判断する。
 *
 * @param expected 書けていれば読み出せるはずの曲 id（空に戻すときは undefined）
 * @returns {{ok: boolean, reason?: string}}
 */
function writeDiscLore(player, lines, expected) {
  const held = getHeldDisc(player);
  if (!held) return { ok: false, reason: "no_disc" };
  try {
    held.item.setLore(lines);
    held.container.setItem(held.slot, held.item);
  } catch (err) {
    console.warn(`[bgmjb] ディスクに書き込めませんでした: ${err}`);
    return { ok: false, reason: "write_failed" };
  }
  let after;
  try {
    after = held.container.getItem(held.slot);
  } catch (err) {
    return { ok: false, reason: "write_failed" };
  }
  if (itemSongId(after) !== expected) return { ok: false, reason: "write_failed" };
  return { ok: true };
}

/**
 * 手に持っているディスクに曲を焼く。
 * @returns {{ok: boolean, reason?: string}}  reason: "no_disc" | "write_failed"
 */
export function writeHeldDisc(player, songId, songName) {
  // id が無いまま焼くと「見た目は曲入り・読むと空」のディスクができる。書く前に止める。
  if (typeof songId !== "string" || songId.length === 0) {
    return { ok: false, reason: "write_failed" };
  }
  return writeDiscLore(player, buildDiscLore(songId, songName), songId);
}

/**
 * 手に持っているディスクの曲を消して空に戻す。
 * @returns {{ok: boolean, reason?: string}}  reason: "no_disc" | "write_failed"
 */
export function clearHeldDisc(player) {
  return writeDiscLore(player, [], undefined);
}
