// 仕様書 5.1「バリデーション責任」の実装。
//
// ワールドロード時に一度だけ実行し、不正なデータを一覧から除外したうえで
// UI が使う形（カテゴリ配列 + id 逆引き）に整える。異常は必ず警告として返し、
// 呼び出し側がコンソールへ出す。サイレントに無視してはいけない（禁止事項 7-2）。

import { MAX_LYRIC_LINES, MAX_LYRIC_LENGTH } from "./constants.js";

const MAX_SONGS_PER_CATEGORY = 50; // 6-5
const MAX_CATEGORIES = 20; // 6-5

function isNonEmptyString(value) {
  return typeof value === "string" && value.trim().length > 0;
}

/**
 * 生のカタログデータを検証して整形する。副作用なしの純関数（ハーネスから直接叩ける）。
 *
 * @param {object} raw            bgm_catalog.json 相当のオブジェクト
 * @param {string[]} soundEvents  定義済みサウンドイベント名の配列
 * @returns {{categories: object[], songsById: Map<string, object>, warnings: string[]}}
 */
export function buildCatalog(raw, soundEvents) {
  const warnings = [];
  const knownEvents = new Set(soundEvents || []);
  const seenCategoryIds = new Set();
  const songsById = new Map();
  const categories = [];

  const rawCategories = raw && Array.isArray(raw.categories) ? raw.categories : [];
  if (!raw || !Array.isArray(raw.categories)) {
    warnings.push("カタログに categories 配列がありません。空のカタログとして扱います。");
  }

  if (rawCategories.length > MAX_CATEGORIES) {
    warnings.push(
      `カテゴリ数が上限 ${MAX_CATEGORIES} を超えています（${rawCategories.length}件）。` +
        `${MAX_CATEGORIES}件目までを読み込みます。`
    );
  }

  for (const rawCategory of rawCategories.slice(0, MAX_CATEGORIES)) {
    if (!rawCategory || typeof rawCategory !== "object") {
      warnings.push("カテゴリの要素がオブジェクトではありません。除外します。");
      continue;
    }
    const categoryId = rawCategory.id;
    if (!isNonEmptyString(categoryId)) {
      warnings.push("カテゴリの id が空です。除外します。");
      continue;
    }
    if (seenCategoryIds.has(categoryId)) {
      warnings.push(`カテゴリ id が重複しています: ${categoryId}。後勝ちではなく除外します。`);
      continue;
    }
    seenCategoryIds.add(categoryId);

    const displayName = isNonEmptyString(rawCategory.display_name)
      ? rawCategory.display_name
      : categoryId;
    if (!isNonEmptyString(rawCategory.display_name)) {
      warnings.push(`カテゴリ ${categoryId} の display_name が空です。id を表示名に使います。`);
    }

    const rawSongs = Array.isArray(rawCategory.songs) ? rawCategory.songs : [];
    if (rawSongs.length > MAX_SONGS_PER_CATEGORY) {
      warnings.push(
        `カテゴリ ${categoryId} の曲数が上限 ${MAX_SONGS_PER_CATEGORY} を超えています` +
          `（${rawSongs.length}曲）。${MAX_SONGS_PER_CATEGORY}曲目までを読み込みます。`
      );
    }

    const songs = [];
    for (const rawSong of rawSongs.slice(0, MAX_SONGS_PER_CATEGORY)) {
      const song = validateSong(rawSong, categoryId, knownEvents, songsById, warnings);
      if (song) {
        songs.push(song);
        songsById.set(song.id, song);
      }
    }

    if (songs.length === 0) {
      // FR-9: 曲が1曲も登録されていないカテゴリはメニューに表示しない。
      continue;
    }
    categories.push({ id: categoryId, displayName, songs });
  }

  // 音量スライダーの刻みは、パックに用意された段階から割り出す。
  // アドオン側を作り直さなくても、生成ツールの設定に自動で追従する。
  const volumeStep = catalogVolumeStep([...songsById.values()]);

  return { categories, songsById, warnings, volumeStep };
}

function validateSong(rawSong, categoryId, knownEvents, songsById, warnings) {
  const where = `カテゴリ ${categoryId}`;
  if (!rawSong || typeof rawSong !== "object") {
    warnings.push(`${where}: 曲の要素がオブジェクトではありません。除外します。`);
    return null;
  }
  const id = rawSong.id;
  if (!isNonEmptyString(id)) {
    warnings.push(`${where}: 曲の id が空です。除外します。`);
    return null;
  }
  if (songsById.has(id)) {
    warnings.push(`${where}: 曲 id が重複しています: ${id}。除外します。`);
    return null;
  }
  if (!isNonEmptyString(rawSong.sound_event)) {
    warnings.push(`${where}: 曲 ${id} の sound_event が空です。除外します。`);
    return null;
  }
  if (!knownEvents.has(rawSong.sound_event)) {
    // 禁止事項 7-2: 未定義参照は必ず警告して除外する。
    warnings.push(
      `${where}: 曲 ${id} が未定義のサウンドイベント "${rawSong.sound_event}" を参照しています。除外します。`
    );
    return null;
  }

  const duration = rawSong.duration_seconds;
  if (typeof duration !== "number" || !Number.isFinite(duration) || duration <= 0) {
    warnings.push(
      `${where}: 曲 ${id} の duration_seconds が不正です（${duration}）。0より大きい数値が必要です。除外します。`
    );
    return null;
  }

  let volume = rawSong.volume;
  if (volume === undefined || volume === null) {
    volume = 1.0;
  }
  if (typeof volume !== "number" || !Number.isFinite(volume) || volume < 0 || volume > 1) {
    warnings.push(
      `${where}: 曲 ${id} の volume が 0.0〜1.0 の範囲外です（${rawSong.volume}）。除外します。`
    );
    return null;
  }

  const displayName = isNonEmptyString(rawSong.display_name) ? rawSong.display_name : id;
  if (!isNonEmptyString(rawSong.display_name)) {
    warnings.push(`${where}: 曲 ${id} の display_name が空です。id を表示名に使います。`);
  }

  // 個人BGM型で使う非位置（2D）のサウンドイベント。
  // 定義されていない古いパックでは、位置ありのイベントで代用する。
  let soloSoundEvent = rawSong.sound_event;
  if (isNonEmptyString(rawSong.solo_sound_event)) {
    if (knownEvents.has(rawSong.solo_sound_event)) {
      soloSoundEvent = rawSong.solo_sound_event;
    } else {
      warnings.push(
        `${where}: 曲 ${id} の solo_sound_event "${rawSong.solo_sound_event}" が未定義です。` +
          "個人BGMは位置ありのイベントで代用します（距離で音量が変わります）。"
      );
    }
  }

  return {
    id,
    displayName,
    soundEvent: rawSong.sound_event,
    soloSoundEvent,
    // 音量段階ごとのサウンドイベント。パックに用意されているものだけ入る。
    volumeEvents: buildVolumeEvents(rawSong.sound_event, knownEvents),
    soloVolumeEvents: buildVolumeEvents(soloSoundEvent, knownEvents),
    durationSeconds: duration,
    loop: rawSong.loop === true,
    volume,
    categoryId,
    // イントロ（無い曲では項目ごと入らない）と歌詞（無い曲では空配列）。
    ...resolveIntro(rawSong, id, where, knownEvents, warnings),
    lyrics: normalizeLyrics(rawSong.lyrics, id, where, warnings),
  };
}

/**
 * イントロ（イントロ→ループ）の項目を取り出す。
 *
 * **イントロが有効なのは、定義済みの `intro_sound_event` と 0 より大きい
 * `intro_duration_seconds` が両方そろっているときだけ。** 片方だけのときは
 * イントロ無しに倒して警告する。**曲そのものは除外しない** —
 * イントロが鳴らないだけで曲は聞けるべきなので、ここで落とすと損が大きい。
 *
 * @returns {object} イントロを持つ曲では intro* 一式、持たない曲では空オブジェクト
 */
function resolveIntro(rawSong, id, where, knownEvents, warnings) {
  const rawEvent = rawSong.intro_sound_event;
  const rawDuration = rawSong.intro_duration_seconds;
  const absent = (value) => value === undefined || value === null;
  // どちらも無い曲（イントロを使わない曲・この項目より前に作られたパック）。
  // ここで黙って返すので、既存のパックに新しい警告は出ない。
  if (absent(rawEvent) && absent(rawDuration)) return {};

  if (!isNonEmptyString(rawEvent)) {
    warnings.push(
      `${where}: 曲 ${id} の intro_sound_event が空です。イントロ無しとして扱います（曲は再生できます）。`
    );
    return {};
  }
  if (!knownEvents.has(rawEvent)) {
    warnings.push(
      `${where}: 曲 ${id} が未定義のサウンドイベント "${rawEvent}" をイントロに指しています。` +
        "イントロ無しとして扱います（曲は再生できます）。"
    );
    return {};
  }
  if (
    typeof rawDuration !== "number" ||
    !Number.isFinite(rawDuration) ||
    rawDuration <= 0
  ) {
    warnings.push(
      `${where}: 曲 ${id} の intro_duration_seconds が不正です（${rawDuration}）。` +
        "0より大きい数値が必要です。イントロ無しとして扱います（曲は再生できます）。"
    );
    return {};
  }

  // 個人BGM（非位置）のイントロ。定義されていなければ位置ありのイントロで代用する。
  let introSoloSoundEvent = rawEvent;
  if (isNonEmptyString(rawSong.intro_solo_sound_event)) {
    if (knownEvents.has(rawSong.intro_solo_sound_event)) {
      introSoloSoundEvent = rawSong.intro_solo_sound_event;
    } else {
      warnings.push(
        `${where}: 曲 ${id} の intro_solo_sound_event "${rawSong.intro_solo_sound_event}" が未定義です。` +
          "個人BGMのイントロは位置ありのイベントで代用します（距離で音量が変わります）。"
      );
    }
  }

  return {
    introSoundEvent: rawEvent,
    introSoloSoundEvent,
    introVolumeEvents: buildVolumeEvents(rawEvent, knownEvents),
    introSoloVolumeEvents: buildVolumeEvents(introSoloSoundEvent, knownEvents),
    introDurationSeconds: rawDuration,
  };
}

/**
 * 歌詞を `[{ at: 秒, text: 行 }]` の昇順配列に正規化する。
 *
 * カタログ側の形は `[[秒, "行"], ...]`。**異常があっても曲は除外しない** —
 * 歌詞が出ないだけで曲は聞けるべきなので、悪い行だけ落として警告する
 * （禁止事項 7-2 のとおり、黙って無視はしない）。
 */
function normalizeLyrics(raw, id, where, warnings) {
  if (raw === undefined || raw === null) return [];
  if (!Array.isArray(raw)) {
    warnings.push(`${where}: 曲 ${id} の lyrics が配列ではありません。歌詞なしとして扱います。`);
    return [];
  }

  const lines = [];
  let dropped = 0;
  let truncated = 0;
  for (const entry of raw) {
    const at = Array.isArray(entry) ? entry[0] : undefined;
    const text = Array.isArray(entry) ? entry[1] : undefined;
    if (
      typeof at !== "number" ||
      !Number.isFinite(at) ||
      at < 0 ||
      typeof text !== "string"
    ) {
      dropped++;
      continue;
    }
    if (text.length > MAX_LYRIC_LENGTH) truncated++;
    lines.push({ at, text: text.slice(0, MAX_LYRIC_LENGTH) });
  }

  if (dropped > 0) {
    warnings.push(
      `${where}: 曲 ${id} の歌詞に読めない行が ${dropped} 行あります` +
        "（秒が0以上の数値・行が文字列である必要があります）。その行だけ除外します。"
    );
  }
  if (truncated > 0) {
    warnings.push(
      `${where}: 曲 ${id} の歌詞に ${MAX_LYRIC_LENGTH} 文字を超える行が ${truncated} 行あります。` +
        `${MAX_LYRIC_LENGTH} 文字までを表示します。`
    );
  }

  // 時刻の昇順。Array#sort は安定なので、同じ時刻の行は書いた順のまま。
  lines.sort((a, b) => a.at - b.at);

  if (lines.length > MAX_LYRIC_LINES) {
    warnings.push(
      `${where}: 曲 ${id} の歌詞の行数が上限 ${MAX_LYRIC_LINES} を超えています` +
        `（${lines.length}行）。${MAX_LYRIC_LINES}行目までを読み込みます。`
    );
    lines.length = MAX_LYRIC_LINES;
  }
  return lines;
}

/** 段階が 1 つも用意されていないパック向けの既定の刻み。 */
export const DEFAULT_VOLUME_STEP = 10;

/**
 * 音量段階ごとのサウンドイベント表を作る。
 *
 * `/playsound` の音量引数は主に「聞こえる距離」を決めるもので、近くで聞いたときの
 * 音量はほとんど変わらない。音量そのものは sound_definitions 側の `volume` で決まるので、
 * 段階ぶん用意されたイベントから選ぶ。用意されていない（古い）パックでは
 * 100% ぶんだけが入り、呼び出し側がコマンドの音量引数にフォールバックする。
 *
 * **刻みを決め打ちにせず、1〜99% を総当たりで探す。** どの刻みで作られたパックかは
 * 生成ツール側の設定で変わるので、こちらは「用意されているものを全部拾う」に徹する。
 * 古いパック（10% 刻み）も新しいパック（1% 刻み）もそのまま動く。
 */
function buildVolumeEvents(baseEvent, knownEvents) {
  const events = { 100: baseEvent };
  for (let percent = 1; percent < 100; percent++) {
    const name = `${baseEvent}.v${percent}`;
    if (knownEvents.has(name)) events[percent] = name;
  }
  return events;
}

/**
 * 用意されている段階から刻み（%）を割り出す。
 * 段階が 1 つも無ければ undefined（呼び出し側が既定値を使う）。
 */
export function volumeStepOf(events) {
  const percents = Object.keys(events || {})
    .map(Number)
    .filter((n) => Number.isFinite(n))
    .sort((a, b) => a - b);
  if (percents.length < 2) return undefined;
  let step = 100;
  for (let i = 1; i < percents.length; i++) {
    step = Math.min(step, percents[i] - percents[i - 1]);
  }
  return step > 0 ? step : undefined;
}

/**
 * カタログ全体で使える刻み。
 * 曲ごとに違う可能性はまず無いが、混在した場合は**粗いほう**に合わせる
 * （細かいほうに合わせると、段階を持たない曲で音量が変わらなくなる）。
 */
function catalogVolumeStep(songs) {
  let step;
  for (const song of songs) {
    const songStep = volumeStepOf(song.volumeEvents);
    if (songStep === undefined) continue;
    step = step === undefined ? songStep : Math.max(step, songStep);
  }
  return step === undefined ? DEFAULT_VOLUME_STEP : step;
}

export { MAX_SONGS_PER_CATEGORY, MAX_CATEGORIES };
