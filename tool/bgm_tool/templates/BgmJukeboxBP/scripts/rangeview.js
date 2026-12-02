// 聞こえる範囲をパーティクルで枠として見せる。
//
// 範囲（球の半径・エリア標の箱）は目に見えないので、数値を変えても合っているのか
// 分からない。**設定を触った直後だけ**枠を描いて消す（常時出すと画面が埋まる）。
//
// このモジュールは `playback.js` を import しない。範囲の形（`resolveRange` の結果）は
// **引数で受け取るだけ**にしてある（import すると循環になる）。

import { system } from "@minecraft/server";
import {
  RANGE_VIEW_PARTICLE,
  RANGE_VIEW_FALLBACK_PARTICLE,
  RANGE_VIEW_TOTAL_TICKS,
  RANGE_VIEW_INTERVAL_TICKS,
  RANGE_VIEW_MAX_POINTS,
  RANGE_VIEW_RING_POINTS,
  RANGE_VIEW_EDGE_STEP,
} from "./constants.js";

/**
 * 枠になる点の一覧。**純関数**（ハーネスから直接叩く）。
 *
 * `range` は `playback.resolveRange` が返す形:
 *   `{kind:"sphere", radius}` … 中心は `center`（台の位置）
 *   `{kind:"box", min, max}`  … 座標そのもので決まるので `center` は見ない
 *   `{kind:"world"}`          … 全体放送。枠にできる形が無いので空を返す
 *
 * 点数が `RANGE_VIEW_MAX_POINTS` を超えたら間引く（大きい範囲では粗くなるが形は分かる）。
 *
 * @returns {Array<{x:number,y:number,z:number}>}
 */
export function outlinePoints(range, center) {
  if (!range || typeof range !== "object") return [];
  // 全体放送に「枠」は無い。無理に描くと嘘の範囲を見せることになる。
  if (range.kind === "world") return [];
  if (range.kind === "box") return decimate(boxEdgePoints(range.box || range));
  return decimate(sphereRingPoints(center, range.radius));
}

/**
 * 球は「水平の輪 + 縦の輪 2 枚」で描く。
 * 球面を埋めると点数が足りないし、輪 3 枚あれば広さと中心が読める。
 */
function sphereRingPoints(center, radius) {
  if (!center || typeof center.x !== "number") return [];
  if (typeof radius !== "number" || !(radius > 0)) return [];
  const count = Math.max(4, RANGE_VIEW_RING_POINTS);
  const points = [];
  for (let index = 0; index < count; index++) {
    const angle = (index / count) * Math.PI * 2;
    const cos = Math.cos(angle) * radius;
    const sin = Math.sin(angle) * radius;
    points.push({ x: center.x + cos, y: center.y, z: center.z + sin });
    points.push({ x: center.x + cos, y: center.y + sin, z: center.z });
    points.push({ x: center.x, y: center.y + sin, z: center.z + cos });
  }
  return points;
}

/**
 * 箱は 12 辺を `RANGE_VIEW_EDGE_STEP` ブロック刻みで描く。
 * **端は刻みに関わらず必ず打つ**（角が抜けると箱に見えない）。
 */
function boxEdgePoints(box) {
  if (!box || !box.min || !box.max) return [];
  const { min, max } = box;
  const step = Math.max(0.5, RANGE_VIEW_EDGE_STEP);
  const along = (from, to) => {
    const values = [];
    for (let value = from; value < to; value += step) values.push(value);
    values.push(to);
    return values;
  };

  const points = [];
  for (const x of along(min.x, max.x)) {
    for (const y of [min.y, max.y]) for (const z of [min.z, max.z]) points.push({ x, y, z });
  }
  for (const y of along(min.y, max.y)) {
    for (const x of [min.x, max.x]) for (const z of [min.z, max.z]) points.push({ x, y, z });
  }
  for (const z of along(min.z, max.z)) {
    for (const x of [min.x, max.x]) for (const y of [min.y, max.y]) points.push({ x, y, z });
  }
  return points;
}

/** 上限まで間引く。等間隔で落とすので形は保たれる。 */
function decimate(points) {
  if (points.length <= RANGE_VIEW_MAX_POINTS) return points;
  const step = Math.ceil(points.length / RANGE_VIEW_MAX_POINTS);
  return points.filter((_, index) => index % step === 0);
}

/**
 * 枠に使うパーティクル。
 *
 * **実機でこの識別子が在るか確証が無い。** 投げられたら一度だけ音符へ切り替えて、
 * 以後はそちらを使う（毎回試すと失敗のたびにログが流れる）。音符を最初から
 * 使わないのは、再生中の音符パーティクルと見分けが付かなくなるため。
 */
let particleId = RANGE_VIEW_PARTICLE;

/** テスト用。切り替えた状態を元に戻す。 */
export function resetRangeViewForTesting() {
  particleId = RANGE_VIEW_PARTICLE;
}

/** 1 点だけ出す。出せなければ false（枠を描くのをやめる合図）。 */
function spawnOne(dimension, point) {
  try {
    dimension.spawnParticle(particleId, point);
    return true;
  } catch (err) {
    if (particleId === RANGE_VIEW_FALLBACK_PARTICLE) return false;
    console.warn(
      `[bgmjb] パーティクル ${particleId} が出せないので ` +
        `${RANGE_VIEW_FALLBACK_PARTICLE} に切り替えます (${err})`
    );
    particleId = RANGE_VIEW_FALLBACK_PARTICLE;
    try {
      dimension.spawnParticle(particleId, point);
      return true;
    } catch (err2) {
      return false;
    }
  }
}

/**
 * 枠を `RANGE_VIEW_TOTAL_TICKS` のあいだ、`RANGE_VIEW_INTERVAL_TICKS` ごとに出す。
 *
 * パーティクルは 1 瞬しか出ないものがあるので、何度か描き直して「枠が見えている」
 * 状態を作る。**出せない環境では黙って何もしない**（演出の失敗で音や設定を
 * 巻き込んではいけない）。
 *
 * @param location 台の位置（球の中心。ブロック中心に寄せて使う）
 * @param range    `playback.resolveRange` の結果
 */
export function showRange(dimension, location, range) {
  if (!dimension || typeof dimension.spawnParticle !== "function") return;
  if (!location) return;

  const center = {
    x: Math.floor(location.x) + 0.5,
    y: Math.floor(location.y) + 0.5,
    z: Math.floor(location.z) + 0.5,
  };
  const points = outlinePoints(range, center);
  if (points.length === 0) return;

  const draw = () => {
    for (const point of points) {
      if (!spawnOne(dimension, point)) return false;
    }
    return true;
  };

  // 1 枚目はその場で描く（押した手応えは待たせない）。出せなければ繰り返さない。
  if (!draw()) return;

  const remaining = Math.max(
    0,
    Math.round(RANGE_VIEW_TOTAL_TICKS / RANGE_VIEW_INTERVAL_TICKS) - 1
  );
  if (remaining === 0) return;

  let drawn = 0;
  const handle = system.runInterval(() => {
    drawn += 1;
    if (!draw() || drawn >= remaining) system.clearRun(handle);
  }, RANGE_VIEW_INTERVAL_TICKS);
}
