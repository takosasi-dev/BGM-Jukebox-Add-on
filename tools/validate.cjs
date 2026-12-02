#!/usr/bin/env node
/**
 * 実機に入れる前の静的検査。ゲームを起動せずに拾える不整合をここで全部落とす。
 *
 * 特に L:\レッドストーン拡張アドオン / L:\統合駆動系アドオン で実機を潰した
 * 「ブロック定義ごと読み込み失敗する」系の書き方を検出する:
 *   - minecraft:custom_components の配列形式（1.21.90 以降のスキーマから削除済み）
 *   - ambient_occlusion に bool を渡す（数値でないと invalid numeric value）
 *   - minecraft:geometry の欠落
 *   - bone_visibility に bool を渡す
 *   - transformation の rotation が -180〜180 の外（無視される）
 *
 * 使い方: node tools/validate.cjs
 */
"use strict";

const fs = require("fs");
const path = require("path");

const ROOT = path.resolve(__dirname, "..");
const BP = path.join(ROOT, "addon", "BgmJukeboxBP");
const RP = path.join(ROOT, "addon", "BgmJukeboxRP");

const errors = [];
const warnings = [];

function fail(message) {
  errors.push(message);
}
function warn(message) {
  warnings.push(message);
}
function rel(p) {
  return path.relative(ROOT, p).replace(/\\/g, "/");
}
function readJson(file) {
  return JSON.parse(fs.readFileSync(file, "utf8"));
}
function exists(file) {
  return fs.existsSync(file);
}

/**
 * `scripts/constants.js` に書いてある数値の定数をそのまま読む。
 *
 * 上限値をこちらにも書き写すと、片方だけ直したときに静かに食い違う
 * （検査は通るのにアドオン側で切られる、逆も起きる）。正本は constants.js。
 */
let constantsSource;
function scriptConstant(name) {
  if (constantsSource === undefined) {
    constantsSource = fs.readFileSync(path.join(BP, "scripts", "constants.js"), "utf8");
  }
  const found = new RegExp(`^export const ${name} = (-?\\d+(?:\\.\\d+)?);`, "m").exec(
    constantsSource
  );
  if (!found) {
    fail(`scripts/constants.js に ${name} の定義が見つかりません。`);
    return undefined;
  }
  return Number(found[1]);
}

/**
 * ゲーム内に出す文字のうち、実機で □ になるものを拾う。
 *
 * Minecraft のフォントは JIS ではない。`← → ★ ☆ ♪ ⚙ ⚡` は JIS X 0208 に
 * 入っていても実機では □ になる（`引き継ぎメモ.md` 4 章で確認済み）。
 * 通すのは ASCII・ひらがな・カタカナ・漢字と、ゲーム内の日本語で普通に使う
 * 句読点（、。「」々〆〇）だけ。歌詞はそのままアクションバーに出るので、
 * ここを抜けると本人の画面が □ の列になる。
 */
const GAME_TEXT_OK =
  /^[\x20-\x7E、。々-〇「」ぁ-ゟ゠-ヿ一-鿿]$/;
function unsupportedGameChars(text) {
  const bad = [];
  // Array.from でコードポイント単位に割る（絵文字を半分に割らないため）。
  for (const ch of Array.from(typeof text === "string" ? text : "")) {
    if (!GAME_TEXT_OK.test(ch) && !bad.includes(ch)) bad.push(ch);
  }
  return bad;
}

// --- マニフェスト ------------------------------------------------------------

function checkManifests() {
  const bp = readJson(path.join(BP, "manifest.json"));
  const rp = readJson(path.join(RP, "manifest.json"));

  const uuids = [
    bp.header.uuid,
    ...bp.modules.map((m) => m.uuid),
    rp.header.uuid,
    ...rp.modules.map((m) => m.uuid),
  ];
  const seen = new Set();
  for (const uuid of uuids) {
    if (seen.has(uuid)) fail(`UUID が重複しています: ${uuid}`);
    seen.add(uuid);
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(uuid)) {
      fail(`UUID の形式が不正です: ${uuid}`);
    }
  }

  const rpDep = (bp.dependencies || []).find((d) => d.uuid);
  if (!rpDep) {
    fail("BP の dependencies に RP への依存がありません。");
  } else if (rpDep.uuid !== rp.header.uuid) {
    fail(
      `BP が依存する RP の UUID (${rpDep.uuid}) が RP header の UUID (${rp.header.uuid}) と一致しません。`
    );
  }

  for (const [name, manifest] of [["BP", bp], ["RP", rp]]) {
    const mev = manifest.header.min_engine_version;
    if (!Array.isArray(mev) || mev.length !== 3) {
      fail(`${name}: min_engine_version が [major, minor, patch] ではありません。`);
    }
    if (manifest.header.name !== "pack.name") {
      warn(`${name}: header.name が "pack.name" ではありません（lang での多言語化が効きません）。`);
    }
  }

  const script = bp.modules.find((m) => m.type === "script");
  if (!script) {
    fail("BP に script モジュールがありません。");
  } else if (!exists(path.join(BP, script.entry))) {
    fail(`BP の script entry が存在しません: ${script.entry}`);
  }

  for (const dep of bp.dependencies || []) {
    if (dep.module_name && !/^\d+\.\d+\.\d+$/.test(dep.version)) {
      fail(`BP の ${dep.module_name} のバージョン指定が不正です: ${dep.version}`);
    }
  }
  return { bp, rp };
}

// --- ブロック定義 ------------------------------------------------------------

function walkForKey(node, key, visit, trail = []) {
  if (Array.isArray(node)) {
    node.forEach((item, i) => walkForKey(item, key, visit, [...trail, String(i)]));
    return;
  }
  if (!node || typeof node !== "object") return;
  for (const [k, v] of Object.entries(node)) {
    if (k === key) visit(v, [...trail, k].join(" -> "));
    walkForKey(v, key, visit, [...trail, k]);
  }
}

function checkBlocks(terrainTextures, geometries) {
  const dir = path.join(BP, "blocks");
  if (!exists(dir)) {
    fail("BP に blocks フォルダがありません。");
    return [];
  }
  const files = fs.readdirSync(dir).filter((f) => f.endsWith(".json"));
  if (files.length === 0) fail("BP の blocks にブロック定義がありません。");

  const identifiers = [];
  for (const file of files) {
    const full = path.join(dir, file);
    const json = readJson(full);
    const block = json["minecraft:block"];
    if (!block) {
      fail(`${rel(full)}: minecraft:block がありません。`);
      continue;
    }
    const id = block.description && block.description.identifier;
    if (!id) {
      fail(`${rel(full)}: description.identifier がありません。`);
      continue;
    }
    identifiers.push(id);

    const components = block.components || {};

    // 配列形式の custom_components は 1.21.90 以降のスキーマから削除済み。
    walkForKey(json, "minecraft:custom_components", (value, at) => {
      if (Array.isArray(value)) {
        fail(
          `${rel(full)} (${at}): minecraft:custom_components の配列形式は使えません。` +
            ` components に "ns:name": {} を直接書いてください。`
        );
      }
    });

    if (!components["minecraft:geometry"]) {
      fail(`${rel(full)}: minecraft:geometry がありません（省略すると読み込みに失敗します）。`);
    }
    if (!components["minecraft:material_instances"]) {
      fail(`${rel(full)}: minecraft:material_instances がありません。`);
    }

    walkForKey(json, "ambient_occlusion", (value, at) => {
      if (typeof value !== "number") {
        fail(`${rel(full)} (${at}): ambient_occlusion は数値です（bool は invalid numeric value）。`);
      }
    });

    walkForKey(json, "bone_visibility", (value, at) => {
      if (!value || typeof value !== "object") return;
      for (const [bone, expr] of Object.entries(value)) {
        if (typeof expr === "boolean") {
          fail(
            `${rel(full)} (${at} -> ${bone}): bone_visibility に bool は書けません。` +
              ` 常に見せるボーンは記述しないでください。`
          );
        }
      }
    });

    walkForKey(json, "minecraft:transformation", (value, at) => {
      const rotation = value && value.rotation;
      if (!Array.isArray(rotation)) return;
      for (const angle of rotation) {
        if (typeof angle !== "number" || angle < -180 || angle > 180) {
          fail(`${rel(full)} (${at}): rotation は -180〜180 で書いてください（${angle}）。`);
        }
      }
    });

    // テクスチャ参照
    walkForKey(json, "minecraft:material_instances", (value) => {
      if (!value || typeof value !== "object") return;
      for (const instance of Object.values(value)) {
        if (!instance || typeof instance !== "object") continue;
        const texture = instance.texture;
        if (!texture) continue;
        if (!terrainTextures.has(texture)) {
          fail(`${rel(full)}: terrain_texture.json に "${texture}" がありません。`);
        }
      }
    });

    // ジオメトリ参照。
    // minecraft:geometry.full_block などのバニラ形状はゲーム側が持っているので
    // RP の models/blocks には存在しない。ここで弾くと使えなくなるため除外する。
    const geometry = components["minecraft:geometry"];
    const geometryId = typeof geometry === "string" ? geometry : geometry && geometry.identifier;
    if (geometryId && !geometryId.startsWith("minecraft:geometry.") && !geometries.has(geometryId)) {
      fail(`${rel(full)}: ジオメトリ "${geometryId}" が RP に存在しません。`);
    }

    // RP の blocks.json 登録
    const blocksJson = readJson(path.join(RP, "blocks.json"));
    if (!blocksJson[id]) {
      fail(`RP の blocks.json に "${id}" の登録がありません。`);
    }

    if (!components["minecraft:display_name"]) {
      warn(`${rel(full)}: minecraft:display_name がありません。`);
    }
  }
  return identifiers;
}

// --- アイテム定義 ------------------------------------------------------------

/**
 * アイテム定義。ブロックと違ってアトラスが別（item_texture.json）なので、
 * terrain_texture.json に書いても参照できない。ここを取り違えると
 * ゲーム内でアイコンが「紫と黒の市松模様」になる。
 */
function checkItems(itemTextures) {
  const dir = path.join(BP, "items");
  const identifiers = [];
  if (!exists(dir)) return identifiers;

  for (const file of fs.readdirSync(dir).filter((f) => f.endsWith(".json"))) {
    const full = path.join(dir, file);
    const json = readJson(full);
    const item = json["minecraft:item"];
    if (!item) {
      fail(`${rel(full)}: minecraft:item がありません。`);
      continue;
    }
    const id = item.description && item.description.identifier;
    if (!id) {
      fail(`${rel(full)}: description.identifier がありません。`);
      continue;
    }
    identifiers.push(id);

    const components = item.components || {};
    const icon = components["minecraft:icon"];

    // format_version 1.26.20 では `{"texture": "名前"}` のオブジェクト形式は効かない。
    // 読み込みエラーにはならず**アイコンだけ出ない**形で表面化するので、
    // ログを見ても気づけない（2026-08-05 に実機で踏んだ）。
    // 実機で動いている L:\レッドストーン拡張アドオン / L:\統合駆動系アドオン は
    // どちらも文字列形式で書いている。
    if (icon && typeof icon === "object") {
      fail(
        `${rel(full)}: minecraft:icon はテクスチャ名の文字列で書いてください` +
          `（"minecraft:icon": "名前"）。オブジェクト形式は 1.26.20 では効かず、` +
          `エラーも出ないままアイコンだけ出なくなります。`
      );
    }

    const textureName = typeof icon === "string" ? icon : icon && (icon.texture || (icon.textures && icon.textures.default));
    if (!textureName) {
      fail(`${rel(full)}: minecraft:icon がありません（アイコンが表示されません）。`);
    } else if (!itemTextures.has(textureName)) {
      fail(`${rel(full)}: item_texture.json に "${textureName}" がありません。`);
    }

    if (!components["minecraft:display_name"]) {
      warn(`${rel(full)}: minecraft:display_name がありません。`);
    }
  }
  return identifiers;
}

// --- エンティティ定義 ----------------------------------------------------------

/**
 * エンティティ。BP 側だけ書いて RP の client_entity を忘れると、召喚はできるのに
 * 見た目も名札も出ない形で表面化する（ログにもエラーが出ない）。
 * 実機で動いている L:\アイテム輸送パイプアドオン / L:\統合駆動系アドオン と同じ構成
 * （BP entities/ + RP entity/ + RP models/entity/）を前提に検査する。
 */
function checkEntities() {
  const bpDir = path.join(BP, "entities");
  const rpDir = path.join(RP, "entity");

  const clientEntities = new Map();
  if (exists(rpDir)) {
    for (const file of fs.readdirSync(rpDir).filter((f) => f.endsWith(".json"))) {
      const full = path.join(rpDir, file);
      const desc = (readJson(full)["minecraft:client_entity"] || {}).description;
      if (!desc || !desc.identifier) {
        fail(`${rel(full)}: minecraft:client_entity.description.identifier がありません。`);
        continue;
      }
      clientEntities.set(desc.identifier, { file: full, desc });
    }
  }

  // エンティティのジオメトリはブロックのものと**別に**集める。
  // 一つの集合にまとめると、ブロックがエンティティのジオメトリを指しても通ってしまう。
  const entityGeometries = new Set();
  const geoDir = path.join(RP, "models", "entity");
  if (exists(geoDir)) {
    for (const file of fs.readdirSync(geoDir).filter((f) => f.endsWith(".json"))) {
      const full = path.join(geoDir, file);
      for (const geo of readJson(full)["minecraft:geometry"] || []) {
        const id = geo.description && geo.description.identifier;
        if (!id) {
          fail(`${rel(full)}: description.identifier がありません。`);
          continue;
        }
        entityGeometries.add(id);
      }
    }
  }

  for (const [, { file, desc }] of clientEntities) {
    for (const ref of Object.values(desc.textures || {})) {
      if (typeof ref !== "string") continue;
      if (!exists(path.join(RP, `${ref}.png`))) {
        fail(`${rel(file)}: textures が参照する ${ref}.png がありません。`);
      }
    }
    for (const geoId of Object.values(desc.geometry || {})) {
      // バニラのジオメトリ（geometry.humanoid など）も指せるので、
      // RP に無いというだけでは落とさない。
      if (typeof geoId === "string" && !entityGeometries.has(geoId)) {
        warn(
          `${rel(file)}: ジオメトリ "${geoId}" が RP の models/entity にありません` +
            `（バニラ形状を指しているなら無視して構いません）。`
        );
      }
    }
  }

  const identifiers = [];
  if (!exists(bpDir)) return identifiers;
  for (const file of fs.readdirSync(bpDir).filter((f) => f.endsWith(".json"))) {
    const full = path.join(bpDir, file);
    const entity = readJson(full)["minecraft:entity"];
    if (!entity) {
      fail(`${rel(full)}: minecraft:entity がありません。`);
      continue;
    }
    const id = entity.description && entity.description.identifier;
    if (!id) {
      fail(`${rel(full)}: description.identifier がありません。`);
      continue;
    }
    identifiers.push(id);
    if (!clientEntities.has(id)) {
      fail(`${rel(full)}: RP に "${id}" の client_entity がありません（見た目も名札も出ません）。`);
    }
  }
  return identifiers;
}

/** アイテムアイコンのアトラス。ブロックの terrain_texture.json とは別物。 */
function checkItemTextures() {
  const file = path.join(RP, "textures", "item_texture.json");
  const names = new Set();
  if (!exists(file)) return names;

  const json = readJson(file);
  for (const [name, entry] of Object.entries(json.texture_data || {})) {
    names.add(name);
    const refs = Array.isArray(entry.textures) ? entry.textures : [entry.textures];
    for (const ref of refs) {
      const png = path.join(RP, `${ref}.png`);
      if (!exists(png)) {
        fail(`item_texture.json の "${name}" が参照する ${ref}.png がありません。`);
        continue;
      }
      const size = pngSize(png);
      if (size && (size.width !== size.height || size.width > 64)) {
        warn(`${ref}.png はアイテムアイコンとしては不自然な寸法です（${size.width}x${size.height}）。`);
      }
    }
  }
  return names;
}

// --- ジオメトリ / テクスチャ --------------------------------------------------

function pngSize(file) {
  const buf = fs.readFileSync(file);
  if (buf.length < 24 || buf.toString("ascii", 12, 16) !== "IHDR") return undefined;
  return { width: buf.readUInt32BE(16), height: buf.readUInt32BE(20) };
}

/** Box UV の展開規則。tools/generate_textures.py と同じ式でなければならない。 */
function boxUvFaces(size, uv) {
  const [w, h, d] = size;
  const [u, v] = uv;
  return [
    { name: "down", x: u + d, y: v, w, h: d },
    { name: "up", x: u + d + w, y: v, w, h: d },
    { name: "east", x: u, y: v + d, w: d, h },
    { name: "north", x: u + d, y: v + d, w, h },
    { name: "west", x: u + d + w, y: v + d, w: d, h },
    { name: "south", x: u + 2 * d + w, y: v + d, w, h },
  ];
}

function checkGeometries() {
  const dir = path.join(RP, "models", "blocks");
  const geometries = new Set();
  if (!exists(dir)) {
    fail("RP に models/blocks がありません。");
    return geometries;
  }
  for (const file of fs.readdirSync(dir).filter((f) => f.endsWith(".json"))) {
    const full = path.join(dir, file);
    const json = readJson(full);
    for (const geo of json["minecraft:geometry"] || []) {
      const desc = geo.description || {};
      if (!desc.identifier) {
        fail(`${rel(full)}: description.identifier がありません。`);
        continue;
      }
      geometries.add(desc.identifier);

      const texW = desc.texture_width;
      const texH = desc.texture_height;
      const rects = [];
      for (const bone of geo.bones || []) {
        for (const cube of bone.cubes || []) {
          if (!Array.isArray(cube.uv)) continue; // per-face UV は対象外
          for (const face of boxUvFaces(cube.size, cube.uv)) {
            if (face.x + face.w > texW || face.y + face.h > texH) {
              fail(
                `${rel(full)} (${desc.identifier} / ${bone.name}): cube uv [${cube.uv}] の ` +
                  `${face.name} 面が ${texW}x${texH} のテクスチャからはみ出しています。`
              );
            }
            rects.push({ ...face, bone: bone.name, uv: cube.uv });
          }
        }
      }
      for (let i = 0; i < rects.length; i++) {
        for (let j = i + 1; j < rects.length; j++) {
          const a = rects[i];
          const b = rects[j];
          if (a.uv[0] === b.uv[0] && a.uv[1] === b.uv[1]) continue; // 同じ cube 内は展開図なので隣接する
          const overlap =
            a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
          if (overlap) {
            fail(
              `${rel(full)} (${desc.identifier}): cube uv [${a.uv}] と [${b.uv}] の ` +
                `展開図が重なっています（${a.name} と ${b.name}）。`
            );
          }
        }
      }
    }
  }
  return geometries;
}

function checkTextures() {
  const file = path.join(RP, "textures", "terrain_texture.json");
  if (!exists(file)) {
    fail("RP に textures/terrain_texture.json がありません。");
    return new Set();
  }
  const json = readJson(file);
  const names = new Set();
  for (const [name, entry] of Object.entries(json.texture_data || {})) {
    names.add(name);
    const refs = Array.isArray(entry.textures) ? entry.textures : [entry.textures];
    for (const ref of refs) {
      const png = path.join(RP, `${ref}.png`);
      if (!exists(png)) {
        fail(`terrain_texture.json の "${name}" が参照する ${ref}.png がありません。`);
        continue;
      }
      const size = pngSize(png);
      if (size && size.width !== size.height) {
        warn(`${ref}.png が正方形ではありません（${size.width}x${size.height}）。`);
      }
    }
  }
  return names;
}

function checkGeometryTextureSize() {
  const geoFile = path.join(RP, "models", "blocks", "bgm_jukebox.geo.json");
  const png = path.join(RP, "textures", "blocks", "bgmjb_jukebox.png");
  if (!exists(geoFile) || !exists(png)) return;
  const desc = readJson(geoFile)["minecraft:geometry"][0].description;
  const size = pngSize(png);
  if (!size) return;
  if (size.width !== desc.texture_width || size.height !== desc.texture_height) {
    fail(
      `bgmjb_jukebox.png (${size.width}x${size.height}) が geo.json の ` +
        `texture_width/height (${desc.texture_width}x${desc.texture_height}) と一致しません。` +
        ` python tools/generate_textures.py で再生成してください。`
    );
  }
}

// --- 翻訳キー ----------------------------------------------------------------

function langKeys(file) {
  const keys = new Set();
  if (!exists(file)) return keys;
  for (const line of fs.readFileSync(file, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const eq = trimmed.indexOf("=");
    if (eq > 0) keys.add(trimmed.slice(0, eq).trim());
  }
  return keys;
}

function checkTexts(blockIdentifiers, itemIdentifiers) {
  for (const [name, pack] of [["BP", BP], ["RP", RP]]) {
    const languagesFile = path.join(pack, "texts", "languages.json");
    if (!exists(languagesFile)) {
      fail(`${name}: texts/languages.json がありません。`);
      continue;
    }
    const languages = readJson(languagesFile);
    for (const lang of languages) {
      const file = path.join(pack, "texts", `${lang}.lang`);
      if (!exists(file)) {
        fail(`${name}: languages.json に ${lang} があるのに ${lang}.lang がありません。`);
        continue;
      }
      const keys = langKeys(file);
      for (const required of ["pack.name", "pack.description"]) {
        if (!keys.has(required)) fail(`${name}/${lang}.lang: ${required} がありません。`);
      }
      if (pack === RP) {
        for (const id of blockIdentifiers) {
          const key = `tile.${id}.name`;
          if (!keys.has(key)) fail(`RP/${lang}.lang: ${key} がありません。`);
        }
        for (const id of itemIdentifiers) {
          const key = `item.${id}.name`;
          if (!keys.has(key)) fail(`RP/${lang}.lang: ${key} がありません。`);
        }
      }
    }
  }
}

// --- サウンド定義とカタログ ---------------------------------------------------

function checkSoundsAndCatalog() {
  const soundDefsFile = path.join(RP, "sounds", "sound_definitions.json");
  if (!exists(soundDefsFile)) {
    fail("RP に sounds/sound_definitions.json がありません。");
    return;
  }
  const soundDefs = readJson(soundDefsFile);
  const defined = new Set(Object.keys(soundDefs.sound_definitions || {}));

  for (const [name, def] of Object.entries(soundDefs.sound_definitions || {})) {
    for (const sound of def.sounds || []) {
      const ref = typeof sound === "string" ? sound : sound.name;
      if (!ref) continue;
      const found = [".ogg", ".fsb", ".wav"].some((ext) => exists(path.join(RP, ref + ext)));
      if (!found) {
        fail(`sound_definitions.json の "${name}" が参照する ${ref}.ogg がありません。`);
      }
    }
  }

  const catalogFile = path.join(BP, "data", "bgm_catalog.json");
  if (!exists(catalogFile)) {
    fail("BP に data/bgm_catalog.json がありません。");
    return;
  }
  const catalog = readJson(catalogFile);
  const known = new Set([...defined, ...(catalog.known_external_sound_events || [])]);

  const categories = catalog.categories || [];
  if (categories.length > 20) {
    fail(`カテゴリ数が上限 20 を超えています（${categories.length}件）。`);
  }
  const categoryIds = new Set();
  const songIds = new Set();
  for (const category of categories) {
    if (categoryIds.has(category.id)) fail(`カテゴリ id が重複しています: ${category.id}`);
    categoryIds.add(category.id);
    const songs = category.songs || [];
    if (songs.length > 50) {
      fail(`カテゴリ ${category.id} の曲数が上限 50 を超えています（${songs.length}曲）。`);
    }
    for (const song of songs) {
      if (songIds.has(song.id)) fail(`曲 id が重複しています: ${song.id}`);
      songIds.add(song.id);
      if (!known.has(song.sound_event)) {
        fail(
          `曲 ${song.id} が未定義のサウンドイベント "${song.sound_event}" を参照しています` +
            `（sound_definitions.json か known_external_sound_events に足してください）。`
        );
      }
      if (song.solo_sound_event && !known.has(song.solo_sound_event)) {
        fail(
          `曲 ${song.id} が未定義の solo_sound_event "${song.solo_sound_event}" を参照しています。`
        );
      }
      if (!(typeof song.duration_seconds === "number" && song.duration_seconds > 0)) {
        fail(`曲 ${song.id} の duration_seconds が 0 以下です（${song.duration_seconds}）。`);
      }
      if (song.volume !== undefined && (song.volume < 0 || song.volume > 1)) {
        fail(`曲 ${song.id} の volume が 0.0〜1.0 の範囲外です（${song.volume}）。`);
      }
      checkSongIntro(song, known);
      checkSongLyrics(song);
    }
  }
}

/**
 * イントロ（イントロ→ループ）の指定。
 *
 * 片方だけ書いてあるのは**エラーにしない** — アドオン側はイントロ無しに倒して
 * 曲は鳴らすので、パックとして壊れてはいない。ただし「イントロを付けたつもりが
 * 鳴っていない」を黙って通すと気づけないので警告する。
 */
function checkSongIntro(song, known) {
  const event = song.intro_sound_event;
  const duration = song.intro_duration_seconds;
  const hasEvent = event !== undefined && event !== null;
  const hasDuration = duration !== undefined && duration !== null;
  if (!hasEvent && !hasDuration) return;

  if (hasEvent && !hasDuration) {
    warn(
      `曲 ${song.id} に intro_sound_event があるのに intro_duration_seconds がありません。` +
        `イントロ無しとして扱われます。`
    );
  }
  if (!hasEvent && hasDuration) {
    warn(
      `曲 ${song.id} に intro_duration_seconds があるのに intro_sound_event がありません。` +
        `イントロ無しとして扱われます。`
    );
  }
  if (hasDuration && !(typeof duration === "number" && duration > 0)) {
    warn(
      `曲 ${song.id} の intro_duration_seconds が 0 以下です（${duration}）。` +
        `イントロ無しとして扱われます。`
    );
  }
  if (hasEvent && !known.has(event)) {
    warn(
      `曲 ${song.id} が未定義のサウンドイベント "${event}" をイントロに指しています` +
        `（sound_definitions.json か known_external_sound_events に足してください）。` +
        `イントロ無しとして扱われます。`
    );
  }
  const solo = song.intro_solo_sound_event;
  if (solo !== undefined && solo !== null && !known.has(solo)) {
    warn(
      `曲 ${song.id} が未定義の intro_solo_sound_event "${solo}" を参照しています。` +
        `個人BGMのイントロは位置ありのイベントで代用されます。`
    );
  }
}

/**
 * 歌詞。形の崩れも、実機で □ になる文字も、ここで拾う。
 * どれも曲は再生できるのでエラーではなく警告（アドオン側も曲は除外しない）。
 */
function checkSongLyrics(song) {
  const lyrics = song.lyrics;
  if (lyrics === undefined || lyrics === null) return;
  if (!Array.isArray(lyrics)) {
    warn(`曲 ${song.id} の lyrics が配列ではありません。歌詞なしとして扱われます。`);
    return;
  }

  const maxLines = scriptConstant("MAX_LYRIC_LINES");
  const maxLength = scriptConstant("MAX_LYRIC_LENGTH");
  if (maxLines !== undefined && lyrics.length > maxLines) {
    warn(
      `曲 ${song.id} の歌詞の行数が上限 ${maxLines} を超えています（${lyrics.length}行）。` +
        `${maxLines}行目までが読み込まれます。`
    );
  }

  const badChars = [];
  for (const [index, entry] of lyrics.entries()) {
    if (!Array.isArray(entry) || entry.length !== 2) {
      warn(`曲 ${song.id} の歌詞 ${index + 1} 行目が [秒, "行"] の形ではありません。その行だけ除外されます。`);
      continue;
    }
    const [at, text] = entry;
    if (!(typeof at === "number" && Number.isFinite(at) && at >= 0)) {
      warn(`曲 ${song.id} の歌詞 ${index + 1} 行目の秒が不正です（${at}）。その行だけ除外されます。`);
      continue;
    }
    if (typeof text !== "string") {
      warn(`曲 ${song.id} の歌詞 ${index + 1} 行目が文字列ではありません。その行だけ除外されます。`);
      continue;
    }
    if (maxLength !== undefined && text.length > maxLength) {
      warn(
        `曲 ${song.id} の歌詞 ${index + 1} 行目が ${maxLength} 文字を超えています（${text.length}文字）。` +
          `${maxLength} 文字までが表示されます。`
      );
    }
    for (const ch of unsupportedGameChars(text)) {
      if (!badChars.includes(ch)) badChars.push(ch);
    }
  }

  if (badChars.length > 0) {
    warn(
      `曲 ${song.id} の歌詞に、実機で □ になる文字が入っています: ${badChars.join(" ")}` +
        `（ゲーム内に出せるのは日本語と ASCII だけです。記号は使えません）。`
    );
  }
}

/** レシピ。作れない・存在しないものを指していないかを見る。 */
function checkRecipes(ownIdentifiers) {
  const dir = path.join(BP, "recipes");
  if (!exists(dir)) return;

  const known = new Set(ownIdentifiers);
  for (const file of fs.readdirSync(dir).filter((f) => f.endsWith(".json"))) {
    const full = path.join(dir, file);
    const json = readJson(full);
    const recipe = json["minecraft:recipe_shaped"] || json["minecraft:recipe_shapeless"];
    if (!recipe) {
      fail(`${rel(full)}: minecraft:recipe_shaped / _shapeless がありません。`);
      continue;
    }
    if (!recipe.tags || recipe.tags.length === 0) {
      fail(`${rel(full)}: tags が空です（"crafting_table" などが必要）。`);
    }

    const result = Array.isArray(recipe.result) ? recipe.result[0] : recipe.result;
    if (!result || !result.item) {
      fail(`${rel(full)}: result.item がありません。`);
    } else if (result.item.startsWith("bgmjb:") && !known.has(result.item)) {
      fail(`${rel(full)}: 存在しない "${result.item}" を作ろうとしています。`);
    }

    if (json["minecraft:recipe_shaped"]) {
      const pattern = recipe.pattern || [];
      if (pattern.length === 0 || pattern.length > 3) {
        fail(`${rel(full)}: pattern の行数は 1〜3 です（${pattern.length}）。`);
      }
      const width = pattern.length > 0 ? pattern[0].length : 0;
      for (const row of pattern) {
        if (row.length !== width) {
          fail(`${rel(full)}: pattern の各行の長さが揃っていません。`);
          break;
        }
        if (row.length > 3) {
          fail(`${rel(full)}: pattern の 1 行は 3 文字までです（"${row}"）。`);
          break;
        }
      }
      const key = recipe.key || {};
      for (const row of pattern) {
        for (const ch of row) {
          if (ch === " ") continue;
          if (!key[ch]) {
            fail(`${rel(full)}: pattern の "${ch}" が key に定義されていません。`);
          }
        }
      }
      for (const [ch, ingredient] of Object.entries(key)) {
        if (!ingredient || (!ingredient.item && !ingredient.tag)) {
          fail(`${rel(full)}: key "${ch}" に item も tag もありません。`);
        }
        if (ingredient && ingredient.item && ingredient.item.startsWith("bgmjb:")) {
          if (!known.has(ingredient.item)) {
            fail(`${rel(full)}: key "${ch}" が存在しない "${ingredient.item}" を指しています。`);
          }
        }
      }
    }
  }
}

/** 生成物 scripts/data/catalog_data.js が正本と同期しているか。 */
function checkCatalogBuild() {
  const { renderCatalogModule } = require("./build_catalog.cjs");
  const out = path.join(BP, "scripts", "data", "catalog_data.js");
  if (!exists(out)) {
    fail("scripts/data/catalog_data.js がありません。node tools/build_catalog.cjs を実行してください。");
    return;
  }
  const expected = renderCatalogModule(
    readJson(path.join(BP, "data", "bgm_catalog.json")),
    readJson(path.join(RP, "sounds", "sound_definitions.json"))
  );
  if (fs.readFileSync(out, "utf8") !== expected) {
    fail(
      "scripts/data/catalog_data.js が data/bgm_catalog.json と一致しません。" +
        " node tools/build_catalog.cjs を実行してください。"
    );
  }
}

// --- 実行 --------------------------------------------------------------------

function main() {
  checkManifests();
  const terrainTextures = checkTextures();
  const itemTextures = checkItemTextures();
  const geometries = checkGeometries();
  checkGeometryTextureSize();
  const blockIdentifiers = checkBlocks(terrainTextures, geometries);
  const itemIdentifiers = checkItems(itemTextures);
  checkEntities();
  checkTexts(blockIdentifiers, itemIdentifiers);
  checkRecipes([...blockIdentifiers, ...itemIdentifiers]);
  checkSoundsAndCatalog();
  checkCatalogBuild();

  for (const message of warnings) console.log(`WARN  ${message}`);
  for (const message of errors) console.log(`ERROR ${message}`);

  if (errors.length > 0) {
    console.log(`\n${errors.length} 件のエラー / ${warnings.length} 件の警告`);
    process.exitCode = 1;
    return;
  }
  console.log(`OK  検査を通過しました（警告 ${warnings.length} 件）。`);
}

/** テスト用。曲 1 曲ぶんのイントロ・歌詞の検査を走らせ、出た警告だけを返す。 */
function checkSongForTest(song, knownEvents) {
  const before = warnings.length;
  checkSongIntro(song, new Set(knownEvents || []));
  checkSongLyrics(song);
  return warnings.splice(before);
}

// イントロ・歌詞の検査はテストから直接叩けるようにする（ハーネス側で押さえるため）。
// `node tools/validate.cjs` として走らせたときだけ検査本体を動かす。
module.exports = { unsupportedGameChars, scriptConstant, checkSongForTest };

if (require.main === module) {
  main();
}
