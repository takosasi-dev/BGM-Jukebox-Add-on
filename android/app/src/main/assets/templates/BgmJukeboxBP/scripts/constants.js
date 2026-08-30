// 仕様書の「決定事項」で固定値と定めたパラメータをここに集約する。
// 曲ごとに可変にしてはいけない値なので、カタログ側から上書きされることはない。

/** ブロック識別子（A-1: 名前空間は既存プロジェクトの命名規則に合わせて bgmjb）。 */
export const BLOCK_ID = "bgmjb:bgm_jukebox";

/** リモコンのアイテム識別子。持ったまま右クリックでリモコンのメニューを開く。 */
export const ITEM_REMOTE_ID = "bgmjb:bgm_remote";

/**
 * 6-1: ジュークボックス型の到達半径の既定値。
 *
 * 仕様書は 16 固定（曲ごとの可変値にはしない）と定めているが、実運用で
 * 「大きいホールだと 16 では狭い」という要求が出たため、**ブロックごとに**
 * ゲーム内から変えられるようにしてある。曲データからは相変わらず変えられない。
 */
export const JUKEBOX_RADIUS = 16;

/**
 * ゲーム内で選べる到達半径。
 *
 * スライダーでは 4〜64 を 4 刻みで選べる。`RADIUS_CHOICES` は
 * スライダーが使えない環境向けのボタン選択肢（押すたびに切り替わる代表値）。
 */
export const MIN_RADIUS = 4;
export const MAX_RADIUS = 64;
export const RADIUS_STEP = 4;
export const RADIUS_CHOICES = [8, 16, 32, 64];

/** 6-7: 個人BGM型の再生・停止に使う固定フェード秒。 */
export const FADE_SECONDS = 2.0;

/**
 * 6-8 / FR-11: 同一ブロックへの再生要求の連打を無視する間隔。
 * 時刻は `system.currentTick` で測る（Bedrock のスクリプトランタイムで確実に使える
 * 単調増加の時刻源はティック数のほう）。20 ティック = 1 秒。
 */
export const TICKS_PER_SECOND = 20;
export const REPLAY_COOLDOWN_TICKS = 20;

/** ブロック右クリックでフォームを開き直す間隔の下限（連打でフォームが点滅するのを防ぐ）。 */
export const INTERACT_COOLDOWN_TICKS = 8;

export const MODE_JUKEBOX = "jukebox";
export const MODE_SOLO = "solo";

/** 5.3: 個人BGM型の「前回の曲」はプレイヤー動的プロパティに持つ。 */
export const DP_PLAYER_LAST_SONG = "bgmjb:last_song";

/**
 * 5.3: ジュークボックス型の「前回の曲」はワールド動的プロパティに持つ。
 * 仕様書は「1つの動的プロパティに座標→song_idのマップをJSON化」と書いているが、
 * ブロック数に比例して1本の文字列が伸び、書き込みのたびに全体を再シリアライズする
 * 形になるため、ここは「1ブロック1キー」に置き換えている
 * （L:\統合駆動系アドオン で採用済みの方式。ブロック単位の動的プロパティは
 *  Bedrock に存在しないという検証結果は共通）。
 */
export const DP_JUKEBOX_LAST_SONG_PREFIX = "bgmjb:last|";

/** ジュークボックス型で最後に鳴らしたサウンドイベント（停止時に /stopsound へ渡す）。 */
export const DP_JUKEBOX_LAST_EVENT_PREFIX = "bgmjb:evt|";

/** ブロックごとの音量（ゲーム内で調整する）。 */
export const DP_JUKEBOX_VOLUME_PREFIX = "bgmjb:vol|";

/** ブロックごとの表示名（ゲーム内で付ける）。 */
export const DP_JUKEBOX_NAME_PREFIX = "bgmjb:name|";

/** ブロックごと・プレイヤーごとのループ設定（曲データの loop を上書きする）。 */
export const DP_JUKEBOX_LOOP_PREFIX = "bgmjb:loop|";
export const DP_PLAYER_LOOP = "bgmjb:solo_loop";

/** ブロックごとの到達半径。 */
export const DP_JUKEBOX_RADIUS_PREFIX = "bgmjb:rad|";

/** ブロックごとのレッドストーン連動の有無。 */
export const DP_JUKEBOX_REDSTONE_PREFIX = "bgmjb:rs|";

/** ブロックごとの「信号が切れても曲を最後まで鳴らす」の有無。既定は無効（即座に停止）。 */
export const DP_JUKEBOX_REDSTONE_FINISH_PREFIX = "bgmjb:rsfin|";

/** ブロックごとの連続再生の仕方。 */
export const DP_JUKEBOX_PLAYLIST_PREFIX = "bgmjb:list|";

/** ブロックごとの「自分で組んだ曲順」（曲 id をカンマで並べたもの）。 */
export const DP_JUKEBOX_SONGLIST_PREFIX = "bgmjb:plst|";

/** ブロックごとの「次に流す曲」の予約待ち行列（曲 id をカンマで並べたもの）。 */
export const DP_JUKEBOX_QUEUE_PREFIX = "bgmjb:queue|";

/** 1 台に予約できる曲数の上限。無制限にすると動的プロパティが太る（プレイリストと同じ理由）。 */
export const MAX_QUEUE_LENGTH = 10;

/** ブロックごとの「投票で次の曲を決める」の有無。 */
export const DP_JUKEBOX_VOTE_PREFIX = "bgmjb:vote|";

/**
 * 投票を締め切るまでの間隔。最初の 1 票が入ってから数える。
 * 短すぎると出遅れた人が投票できず、長すぎると鳴らない間が手持ち無沙汰になる。
 */
export const VOTE_WINDOW_TICKS = 300; // 15 秒

/**
 * 連続再生の仕方。
 * `off`      … 選んだ曲だけ（従来どおり。ループ設定に従って繰り返す）
 * `sequence` … 鳴り終わったらカテゴリの次の曲へ
 * `shuffle`  … 鳴り終わったらカテゴリからランダムに次の曲へ
 * `custom`   … 自分で組んだ曲順で流す（カテゴリを跨げる）
 * `custom_shuffle` … 自分で組んだ曲順からランダムに
 */
export const PLAYLIST_OFF = "off";
export const PLAYLIST_SEQUENCE = "sequence";
export const PLAYLIST_SHUFFLE = "shuffle";
export const PLAYLIST_CUSTOM = "custom";
export const PLAYLIST_CUSTOM_SHUFFLE = "custom_shuffle";

/**
 * 1 つのジュークボックスに組める曲数の上限。
 *
 * 動的プロパティは 1 つあたりの長さに制限があるので、無制限にはできない。
 * 曲 id は概ね 20 文字前後なので、32 曲で 700 文字ほど。
 */
export const MAX_PLAYLIST_LENGTH = 32;

/**
 * レッドストーン連動の見張り間隔。
 * 有効にしたブロックだけを見るので、間隔を詰めても負荷は増えにくい。
 */
export const REDSTONE_POLL_TICKS = 10;

/**
 * ループの決め方。
 * `default` … 曲データの `loop` に従う（生成ツールで付けた既定）
 * `on` / `off` … ゲーム内で上書きする
 */
export const LOOP_DEFAULT = "default";
export const LOOP_ON = "on";
export const LOOP_OFF = "off";

/** 名前の最大文字数。動的プロパティを無駄に太らせないための上限。 */
export const MAX_JUKEBOX_NAME_LENGTH = 24;

/**
 * ブロック座標をキーに持つワールド動的プロパティの接頭辞一覧。
 *
 * ブロックが無くなったときに消すのも、孤立した記録を探すのもこの一覧が基準。
 * **新しくブロック単位の記録を足したらここにも足すこと。** 足し忘れると、
 * そのキーだけがワールドに残り続ける。
 * どれか 1 つが他の接頭辞になってはいけない（判別できなくなる）。
 */
export const JUKEBOX_BLOCK_KEY_PREFIXES = [
  DP_JUKEBOX_LAST_SONG_PREFIX,
  DP_JUKEBOX_LAST_EVENT_PREFIX,
  DP_JUKEBOX_VOLUME_PREFIX,
  DP_JUKEBOX_NAME_PREFIX,
  DP_JUKEBOX_LOOP_PREFIX,
  DP_JUKEBOX_RADIUS_PREFIX,
  DP_JUKEBOX_REDSTONE_PREFIX,
  DP_JUKEBOX_REDSTONE_FINISH_PREFIX,
  DP_JUKEBOX_PLAYLIST_PREFIX,
  DP_JUKEBOX_SONGLIST_PREFIX,
  DP_JUKEBOX_QUEUE_PREFIX,
  DP_JUKEBOX_VOTE_PREFIX,
];

/** プレイヤーごとの個人BGM音量と再生方式。 */
export const DP_PLAYER_VOLUME = "bgmjb:solo_vol";
export const DP_PLAYER_SOLO_MODE = "bgmjb:solo_mode";

/** プレイヤーごとのお気に入り曲（曲 id をカンマで並べたもの）。 */
export const DP_PLAYER_FAVORITES = "bgmjb:favorites";

/** お気に入りに入れられる曲数の上限。 */
export const MAX_FAVORITES = 30;

/**
 * リモコンのリンク先（blockKey 文字列）の控え。
 * 本来はリモコン 1 本ごとにロアで持たせるが、アイテムを書き換えられなかった環境向けに
 * プレイヤー動的プロパティにも同じ値を残す（remote.js の説明を参照）。
 */
export const DP_PLAYER_REMOTE_LINK = "bgmjb:remote_link";

/**
 * 個人BGM型の再生方式。
 * `music` … 仕様どおり `/music play`（ネイティブのループとフェードが使える）
 * `playsound` … `/playsound` を本人だけに、距離減衰なしで鳴らす代替経路。
 *   `/music` が効かない環境向けの逃げ道で、ループはブロック側と同じ自前タイマー。
 */
export const SOLO_MODE_MUSIC = "music";
export const SOLO_MODE_PLAYSOUND = "playsound";

/**
 * ループの再生し直しを判定する間隔。
 *
 * `duration_seconds` ぶんの runTimeout を1本張るだけだと、サーバーが重くて
 * ティックが実時間より遅れたときにそのまま遅れて発火し、曲の切れ目に無音が空く。
 * 短い間隔で「実時間で何秒経ったか」を見に行き、そのつど残りを測り直す。
 */
export const LOOP_CHECK_INTERVAL_TICKS = 20;

/** 孤立した動的プロパティを掃除する間隔（5分）と、1回あたりの確認件数の上限。 */
export const SWEEP_INTERVAL_TICKS = 6000;
export const SWEEP_BUDGET = 64;

/** ワールド動的プロパティのキーに使うブロック座標の文字列表現。 */
export function blockKey(dimensionId, location) {
  return `${dimensionId}|${Math.floor(location.x)}|${Math.floor(location.y)}|${Math.floor(
    location.z
  )}`;
}

/** blockKey の逆変換。壊れた文字列なら undefined を返す。 */
export function parseBlockKey(key) {
  if (typeof key !== "string") return undefined;
  const parts = key.split("|");
  if (parts.length !== 4) return undefined;
  const [dimensionId, x, y, z] = parts;
  if (!dimensionId) return undefined;
  const location = { x: Number(x), y: Number(y), z: Number(z) };
  if (!Number.isFinite(location.x) || !Number.isFinite(location.y) || !Number.isFinite(location.z)) {
    return undefined;
  }
  return { dimensionId, location };
}
