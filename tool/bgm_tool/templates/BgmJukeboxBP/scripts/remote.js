// リモコン（bgmjb:bgm_remote）のリンク先の記憶。
//
// リンク先は「リモコン 1 本ごと」に持たせたい。そうしないと複数のジュークボックスを
// 使い分けられず、リモコンを 2 本持つ意味が無くなる。ItemStack にはロア（説明文）を
// 書けるので、そこに constants.blockKey の文字列をそのまま埋めて持たせる。
// 見た目にもリンク先が出るので、どのリモコンがどこ向けかが持ち物画面で分かる。
//
// ただし「手に持っているアイテムを書き換える」経路は、インベントリコンポーネントや
// selectedSlotIndex の名前が版によって違うなど、環境差で失敗しうる。
// そこで同じ内容をプレイヤー動的プロパティにも控えておき、
// **ロアへ書けたことを読み直して確かめられた場合だけ**ロアを正本として扱う。
// 確かめられなかった場合は動的プロパティ側（プレイヤーにつき 1 つ）で代用する。

import { ITEM_REMOTE_ID, DP_PLAYER_REMOTE_LINK, blockKey, parseBlockKey } from "./constants.js";

/** ロアに書き込む行の目印。§8 は濃い灰色で、飾りの行と区別できるようにしてある。 */
export const LORE_TAG = "§8bgmjb:";

/**
 * ロアへ書き込めることを確認できたか。
 *   undefined … まだ試していない（ロア → 動的プロパティの順に読む）
 *   true      … ロアだけを見る（古い動的プロパティに引きずられないようにする）
 *   false     … 動的プロパティだけを見る
 * スクリプト再読み込みで undefined に戻るが、その状態でも読み書きは成立する。
 */
let loreVerified;

/** テスト用。判定結果を初期状態へ戻す。 */
export function resetRemoteStateForTesting() {
  loreVerified = undefined;
}

/** 「10, 64, -3 (overworld)」のような人が読む表記。 */
export function formatLinkLabel(dimensionId, location) {
  const dimension = String(dimensionId).replace("minecraft:", "");
  const x = Math.floor(location.x);
  const y = Math.floor(location.y);
  const z = Math.floor(location.z);
  return `${x}, ${y}, ${z} (${dimension})`;
}

/**
 * 1 本のリモコンに登録できる台数の上限。
 * ロアが長くなると持ち物画面がうるさくなるだけなので、この辺で頭打ちにする。
 */
export const MAX_REMOTE_LINKS = 5;

/**
 * ロアの行。**先頭の登録先が「いま操作する台」**で、以降が控え。
 * 新しく登録すると先頭に入り、一覧から選び直すとその台が先頭へ移る。
 * こうすると「どれが有効か」を別に持たずに済む。
 *
 * @param entries `[{ key, label }]`（先頭が操作対象）
 */
export function buildRemoteLore(entries) {
  const lines = [];
  entries.forEach((entry, index) => {
    const parsed = parseBlockKey(entry.key);
    const text =
      entry.label || (parsed ? formatLinkLabel(parsed.dimensionId, parsed.location) : entry.key);
    lines.push(index === 0 ? `§7リンク先: §f${text}` : `§8  ${text}`);
  });
  for (const entry of entries) lines.push(`${LORE_TAG}${entry.key}`);
  return lines;
}

/** ロアの行の配列から blockKey 文字列を順番どおりに取り出す。 */
export function readLoreKeys(lore) {
  if (!Array.isArray(lore)) return [];
  const keys = [];
  for (const line of lore) {
    if (typeof line !== "string" || !line.startsWith(LORE_TAG)) continue;
    const key = line.slice(LORE_TAG.length);
    if (parseBlockKey(key) && keys.indexOf(key) < 0) keys.push(key);
  }
  return keys;
}

/** 先頭（＝いま操作する台）の blockKey。 */
export function readLoreKey(lore) {
  const keys = readLoreKeys(lore);
  return keys.length > 0 ? keys[0] : undefined;
}

// --- 手に持っているリモコン ---------------------------------------------------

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
 * 手に持っているリモコンとその置き場所。持っていなければ undefined。
 * @returns {{item: object, slot: number, container: object}|undefined}
 */
export function getHeldRemote(player) {
  const slot = heldSlotIndex(player);
  const container = playerContainer(player);
  if (slot === undefined || !container) return undefined;
  let item;
  try {
    item = container.getItem(slot);
  } catch (err) {
    return undefined;
  }
  if (!item || item.typeId !== ITEM_REMOTE_ID) return undefined;
  return { item, slot, container };
}

export function isHoldingRemote(player) {
  return getHeldRemote(player) !== undefined;
}

function itemLoreKeys(item) {
  if (!item || typeof item.getLore !== "function") return [];
  try {
    return readLoreKeys(item.getLore());
  } catch (err) {
    return [];
  }
}

/**
 * 手に持っているリモコンのロアを書き換える。
 * 書けたことを読み直して確かめ、確かめられた場合だけ true を返す
 * （例外にならずに無視される環境があっても気づけるようにする）。
 *
 * @param entries `[{ key, label }]`。空配列で登録を全部消す。
 */
function writeLoreEntries(player, entries) {
  const held = getHeldRemote(player);
  if (!held) return false;
  try {
    held.item.setLore(entries.length > 0 ? buildRemoteLore(entries) : []);
    held.container.setItem(held.slot, held.item);
  } catch (err) {
    console.warn(`[bgmjb] リモコンに書き込めませんでした: ${err}`);
    return false;
  }
  let after;
  try {
    after = held.container.getItem(held.slot);
  } catch (err) {
    return false;
  }
  const written = itemLoreKeys(after);
  const wanted = entries.map((entry) => entry.key);
  return written.length === wanted.length && written.every((key, i) => key === wanted[i]);
}

// --- リンクの読み書き ---------------------------------------------------------

/** 登録されている blockKey の一覧（先頭が操作対象）。 */
function linkKeys(player) {
  const held = getHeldRemote(player);
  const fromLore = held ? itemLoreKeys(held.item) : [];
  if (fromLore.length > 0) return fromLore;
  if (loreVerified === true) return [];

  const stored = player.getDynamicProperty(DP_PLAYER_REMOTE_LINK);
  return typeof stored === "string" && parseBlockKey(stored) ? [stored] : [];
}

/**
 * リモコンのリンク先（いま操作する台）。
 * @returns {{dimensionId: string, location: {x: number, y: number, z: number}}|undefined}
 */
export function getRemoteLink(player) {
  const keys = linkKeys(player);
  return keys.length > 0 ? parseBlockKey(keys[0]) : undefined;
}

/** 登録されている台すべて。先頭がいま操作する台。 */
export function getRemoteLinks(player) {
  return linkKeys(player)
    .map((key) => {
      const parsed = parseBlockKey(key);
      return parsed ? { key, ...parsed } : undefined;
    })
    .filter(Boolean);
}

/**
 * リモコンをジュークボックスに登録する。既に登録済みの台なら先頭へ移すだけ。
 *
 * @returns {{linked: true, perItem: boolean, replaced: boolean}}
 *   perItem が false ならプレイヤー単位での記憶にフォールバックした
 *   （リモコンを使い分けられず、登録も 1 台だけになる）。
 *   replaced が true なら上限に達したので一番古い登録を押し出した。
 */
export function setRemoteLink(player, dimensionId, location, label) {
  const key = blockKey(dimensionId, location);
  const existing = linkKeys(player).filter((k) => k !== key);
  const replaced = existing.length >= MAX_REMOTE_LINKS;
  const keys = [key, ...existing].slice(0, MAX_REMOTE_LINKS);

  // 先頭以外の呼び名は既に書いてあるものを引き継げないので、その場で作り直す。
  const entries = keys.map((k, index) => ({ key: k, label: index === 0 ? label : undefined }));

  if (writeLoreEntries(player, entries)) {
    loreVerified = true;
    // ロアが正本になったので、古い控えは残さない。
    player.setDynamicProperty(DP_PLAYER_REMOTE_LINK, undefined);
    return { linked: true, perItem: true, replaced };
  }
  loreVerified = false;
  player.setDynamicProperty(DP_PLAYER_REMOTE_LINK, key);
  return { linked: true, perItem: false, replaced: false };
}

/** 登録済みの台を「いま操作する台」にする。 */
export function selectRemoteLink(player, key) {
  const keys = linkKeys(player);
  if (keys.indexOf(key) < 0) return false;
  const reordered = [key, ...keys.filter((k) => k !== key)];
  return writeLoreEntries(
    player,
    reordered.map((k) => ({ key: k }))
  );
}

/**
 * リンクを解除する。key を渡すとその 1 台だけ、省略すると全部。
 */
export function clearRemoteLink(player, key) {
  if (key === undefined) {
    writeLoreEntries(player, []);
    player.setDynamicProperty(DP_PLAYER_REMOTE_LINK, undefined);
    return;
  }
  const remaining = linkKeys(player).filter((k) => k !== key);
  writeLoreEntries(
    player,
    remaining.map((k) => ({ key: k }))
  );
  if (remaining.length === 0) player.setDynamicProperty(DP_PLAYER_REMOTE_LINK, undefined);
}

/**
 * ロアの表示行を今の呼び名に合わせ直す。
 *
 * 登録した後でジュークボックスの名前を変えると、ロアに焼いた表示だけが古くなる。
 * リンク先（2 行目）はそのままに、表示行だけ書き換える。
 * 内容が変わらないなら何もしない（毎回インベントリを書き換えないため）。
 *
 * @returns {boolean} 書き換えたか
 */
export function refreshRemoteLoreLabel(player, label) {
  const held = getHeldRemote(player);
  if (!held) return false;

  let current;
  try {
    current = held.item.getLore();
  } catch (err) {
    return false;
  }
  const keys = readLoreKeys(current);
  if (keys.length === 0) return false; // ロアで持っていない（動的プロパティ側）なら触らない

  const lines = buildRemoteLore(
    keys.map((key, index) => ({ key, label: index === 0 ? label : undefined }))
  );
  if (
    Array.isArray(current) &&
    current.length === lines.length &&
    current.every((line, index) => line === lines[index])
  ) {
    return false;
  }

  try {
    held.item.setLore(lines);
    held.container.setItem(held.slot, held.item);
  } catch (err) {
    return false;
  }
  return true;
}
