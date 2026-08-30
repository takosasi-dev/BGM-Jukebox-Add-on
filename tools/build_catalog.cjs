#!/usr/bin/env node
/**
 * data/bgm_catalog.json + sounds/sound_definitions.json
 *   -> scripts/data/catalog_data.js
 *
 * Bedrock のスクリプトランタイムは実行時にパック内のファイルを読めず、JSON の
 * import も出来ない。仕様書 5.1 が「data/bgm_catalog.json」を正本と定めているので、
 * JSON を正本に保ったまま、そこから ES モジュールを生成してスクリプトへ渡す。
 *
 * 併せて sound_definitions.json のキー一覧を SOUND_EVENTS として埋め込む。
 * これが無いと実行時に「未定義の sound_event を参照する曲」を検出できず、
 * 禁止事項 7-2（サイレント無視の禁止）を満たせない。
 *
 * 使い方: node tools/build_catalog.cjs
 */
"use strict";

const fs = require("fs");
const path = require("path");

const ROOT = path.resolve(__dirname, "..");
const BP = path.join(ROOT, "addon", "BgmJukeboxBP");
const RP = path.join(ROOT, "addon", "BgmJukeboxRP");

const CATALOG_SRC = path.join(BP, "data", "bgm_catalog.json");
const SOUND_DEFS_SRC = path.join(RP, "sounds", "sound_definitions.json");
const OUT = path.join(BP, "scripts", "data", "catalog_data.js");

/**
 * カタログ JSON とサウンド定義 JSON から、生成する JS の中身を組み立てる。
 * 生成ツール（Python 側）と同じ整形規則を使えるよう、純粋な関数に切り出してある。
 */
function renderCatalogModule(catalogJson, soundDefsJson) {
  const catalog = {
    categories: Array.isArray(catalogJson.categories) ? catalogJson.categories : [],
  };

  const defined = Object.keys(
    (soundDefsJson && soundDefsJson.sound_definitions) || {}
  );
  const external = Array.isArray(catalogJson.known_external_sound_events)
    ? catalogJson.known_external_sound_events
    : [];
  const soundEvents = Array.from(new Set([...defined, ...external])).sort();

  return `// このファイルは tools/build_catalog.cjs が生成しています。直接編集しないでください。
// 正本: addon/BgmJukeboxBP/data/bgm_catalog.json

export const CATALOG = ${JSON.stringify(catalog, null, 2)};

/** sound_definitions.json で定義済み + 外部既知のサウンドイベント名。 */
export const SOUND_EVENTS = ${JSON.stringify(soundEvents, null, 2)};
`;
}

function main() {
  const catalogJson = JSON.parse(fs.readFileSync(CATALOG_SRC, "utf8"));
  const soundDefsJson = JSON.parse(fs.readFileSync(SOUND_DEFS_SRC, "utf8"));
  const out = renderCatalogModule(catalogJson, soundDefsJson);

  fs.mkdirSync(path.dirname(OUT), { recursive: true });
  fs.writeFileSync(OUT, out, "utf8");

  const songs = (catalogJson.categories || []).reduce(
    (n, c) => n + ((c.songs && c.songs.length) || 0),
    0
  );
  console.log(
    `wrote ${path.relative(ROOT, OUT)} ` +
      `(${(catalogJson.categories || []).length} カテゴリ / ${songs} 曲)`
  );
}

module.exports = { renderCatalogModule };

if (require.main === module) {
  main();
}
