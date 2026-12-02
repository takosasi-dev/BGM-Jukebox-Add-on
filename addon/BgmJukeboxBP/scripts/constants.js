// 仕様書の「決定事項」で固定値と定めたパラメータをここに集約する。
// 曲ごとに可変にしてはいけない値なので、カタログ側から上書きされることはない。

/** ブロック識別子（A-1: 名前空間は既存プロジェクトの命名規則に合わせて bgmjb）。 */
export const BLOCK_ID = "bgmjb:bgm_jukebox";

/** リモコンのアイテム識別子。持ったまま右クリックでリモコンのメニューを開く。 */
export const ITEM_REMOTE_ID = "bgmjb:bgm_remote";

/**
 * スピーカー（中継ブロック）。ジュークボックスに繋ぐと、その音をこの位置からも出す。
 *
 * 台の「聞こえる範囲」を広げるのとは別の要求で、廊下や複数フロアのように
 * **形のある範囲**に流したいときに使う。半径を広げるだけでは壁の向こうにも届いてしまうし、
 * 台を並べると同じ曲が複数地点から鳴って濁る（1人につき1地点しか鳴らさない理由）。
 */
export const BLOCK_SPEAKER_ID = "bgmjb:bgm_speaker";

/**
 * BGMディスク。曲を 1 曲だけ焼いて持ち運べるアイテム。
 *
 * メニューを開かずに鳴らせる経路であると同時に、チェストに入る・人に渡せる
 * 「物としての曲」でもある（マルチで曲を配るのにメニューだと手段が無かった）。
 */
export const ITEM_DISC_ID = "bgmjb:bgm_disc";

/**
 * エリア標。台に**2 個以上**繋ぐと、その全部を囲む直方体が「鳴る範囲」になる。
 *
 * 半径（球）では部屋の形に合わせられない。廊下や 1 フロアだけに流したいとき、
 * 半径を広げると壁の向こうにも届いてしまう。スピーカーは「音の出どころを増やす」
 * ものなので範囲の形は変えられず、これはその補集合にあたる。
 * 1 個しか繋がっていなければ箱にならないので、黙って従来の球へ倒す。
 */
export const BLOCK_AREA_ID = "bgmjb:bgm_area";

/**
 * ジングル装置。BGM を**止めずに上へ重ねて**効果音を 1 回だけ鳴らす。
 *
 * 今までこのアドオンの音は全部 BGM 扱いで、後着優先で前の音を止めていた。
 * 店のドアチャイムやダンジョンの警告音のように「BGM の上に短い音を重ねたい」
 * 経路が無かった。再生状態（`active`）には一切触らない＝止める対象にもならない。
 */
export const BLOCK_JINGLE_ID = "bgmjb:bgm_jingle";

/**
 * 拡声器。台に繋ぐと、その台は**ディメンションを問わず全員**に距離減衰なしで鳴る。
 *
 * 聞こえる範囲の上限は 64 ブロックなので、「全員に聞かせる」手段が無かった。
 * エリア標より強く、両方繋がっていればこちらが勝つ（広いほうが意図として明確）。
 */
export const BLOCK_BROADCAST_ID = "bgmjb:bgm_broadcaster";

/**
 * 台の上に浮かぶ曲名表示。**エンティティ**（ブロックに文字は出せない）。
 *
 * 台ごとに既定 OFF。今まで曲名はアクションバーに押した本人へ一度出るだけで、
 * 「今なにが鳴っているか」を後から来た人が知る手立てが無かった。
 */
export const ENTITY_LABEL_ID = "bgmjb:bgm_label";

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

/**
 * ブロックごとの「信号が切れても曲を最後まで鳴らす」の有無。既定は無効（即座に停止）。
 *
 * **人が離れたとき（感知）にも同じ設定を使い回す。** 「トリガーが外れたときに
 * 即切るか畳むか」という問いはレッドストーンでも人の出入りでも同じもので、
 * 別々に持たせると「レッドストーンは最後まで鳴るのに歩いて離れると切れる」という
 * 説明しづらい食い違いが起きる。
 */
export const DP_JUKEBOX_REDSTONE_FINISH_PREFIX = "bgmjb:rsfin|";

/**
 * ブロックごとの「人が近づいたら鳴らす」の設定。既定は off。
 * レッドストーンと同じく、設置しただけのブロックが勝手に鳴り出さないようにする。
 */
export const DP_JUKEBOX_SENSOR_PREFIX = "bgmjb:sens|";

/**
 * ブロックごとの時刻・天候と曲の対応。`"day=<id>,night=<id>,rain=<id>"` の形で 1 キーに収める。
 * 条件ごとに別キーにすると、3 つ設定しただけでブロック 1 台あたり 3 キー増える。
 */
export const DP_JUKEBOX_CONDITION_PREFIX = "bgmjb:cond|";

/**
 * ブロックごとの音符パーティクルの有無。**既定は出す**（バニラのジュークボックスに合わせる）。
 * 既定と同じ値は書かない規則なので、「出さない」ときだけキーができる。
 */
export const DP_JUKEBOX_PARTICLE_PREFIX = "bgmjb:ptcl|";

/**
 * ブロックごとの「曲と曲のあいだに空ける秒数」。既定 0（今までどおり切れ目なし）。
 *
 * 環境 BGM を流しっぱなしにすると、曲が途切れずに次へ移るので詰まって聞こえる。
 */
export const DP_JUKEBOX_GAP_PREFIX = "bgmjb:gap|";

/**
 * ブロックごとの持ち主（`"<プレイヤーid>|<名前>"`）。設定されている台は本人しか操作できない。
 *
 * マルチで人の置いた台を勝手に触られるのを防ぐためのもの。**壊すのは止められない**
 * （それはこのアドオンの仕事ではなく、ワールドの保護設定の仕事）。
 * 持ち主が二度と来なくなった台は壊せば記録ごと消えるので、詰みはしない。
 */
export const DP_JUKEBOX_OWNER_PREFIX = "bgmjb:own|";

/** ブロックごとの曲名表示の有無。**既定は出さない**ので、出すときだけキーができる。 */
export const DP_JUKEBOX_LABEL_PREFIX = "bgmjb:lbl|";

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
  DP_JUKEBOX_SENSOR_PREFIX,
  DP_JUKEBOX_CONDITION_PREFIX,
  DP_JUKEBOX_PARTICLE_PREFIX,
  DP_JUKEBOX_GAP_PREFIX,
  DP_JUKEBOX_OWNER_PREFIX,
  DP_JUKEBOX_LABEL_PREFIX,
];

/**
 * スピーカーが繋がっているジュークボックスの blockKey 文字列。
 * 持ち主はスピーカー側なので、キーに埋まる座標も**スピーカーの座標**。
 */
export const DP_SPEAKER_LINK_PREFIX = "bgmjb:spk|";

/**
 * スピーカー座標をキーに持つ接頭辞の一覧。
 *
 * **`JUKEBOX_BLOCK_KEY_PREFIXES` に混ぜてはいけない。** あちらは「この座標に
 * ジュークボックスがあるか」で孤立した記録を掃除するので、スピーカーの座標を
 * 混ぜるとスピーカーが立っているそばから記録を消される。
 * ジュークボックス側と同じく、**新しくスピーカー単位の記録を足したらここにも足すこと。**
 */
export const SPEAKER_BLOCK_KEY_PREFIXES = [DP_SPEAKER_LINK_PREFIX];

/**
 * エリア標・拡声器の繋ぎ先。スピーカーとまったく同じ持ち方
 * （持ち主は繋いだ側のブロックで、キーに埋まる座標もそのブロックの座標）。
 *
 * **3 つとも別々の一覧にしてある。** 1 つにまとめると、掃除の判定
 * （「この座標にエリア標があるか」）が他の種類のブロックの記録まで巻き込んで消す。
 */
export const DP_AREA_LINK_PREFIX = "bgmjb:area|";
export const AREA_BLOCK_KEY_PREFIXES = [DP_AREA_LINK_PREFIX];

export const DP_BROADCAST_LINK_PREFIX = "bgmjb:bcst|";
export const BROADCAST_BLOCK_KEY_PREFIXES = [DP_BROADCAST_LINK_PREFIX];

/**
 * ジングル装置の設定。台とは無関係に単体で動くので、繋ぎ先は持たない。
 * ここも**別の一覧**（上と同じ理由）。
 */
export const DP_JINGLE_SONG_PREFIX = "bgmjb:jsng|";
export const DP_JINGLE_RADIUS_PREFIX = "bgmjb:jrad|";
export const DP_JINGLE_TRIGGER_PREFIX = "bgmjb:jtrg|";
export const JINGLE_BLOCK_KEY_PREFIXES = [
  DP_JINGLE_SONG_PREFIX,
  DP_JINGLE_RADIUS_PREFIX,
  DP_JINGLE_TRIGGER_PREFIX,
];

/**
 * ジングル装置の発火条件。
 * `off` … 何もしない（既定。置いただけのブロックが鳴り出さないため）
 * `near` … 人が範囲に**入った瞬間**（出入りのたびに 1 回。立っている間は鳴り続けない）
 * `redstone` … 信号の**立ち上がり**
 * `both` … 両方
 */
export const JINGLE_TRIGGER_OFF = "off";
export const JINGLE_TRIGGER_NEAR = "near";
export const JINGLE_TRIGGER_REDSTONE = "redstone";
export const JINGLE_TRIGGER_BOTH = "both";

/**
 * ジングルの届く範囲。台と違って**小さいほうが普通**（ドアの前で鳴らす等）なので、
 * 既定は 4 ブロックと狭く、1 から選べるようにしてある。
 */
export const JINGLE_RADIUS_DEFAULT = 4;
export const JINGLE_MIN_RADIUS = 1;
export const JINGLE_MAX_RADIUS = 32;

/**
 * 人が近づいたときの動き。
 * `off`  … 何もしない（既定。今までどおり）
 * `near` … 近づいたら前回の曲を鳴らす（位置のある音。今までと同じ鳴らし方）
 * `area` … 同上だが距離減衰なしで鳴らす（範囲内のどこにいても同じ音量＝エリアBGM）
 *
 * 感知する距離は専用の設定を作らず「聞こえる範囲」をそのまま使う。
 * 2 つあると「聞こえないのに反応する」「反応しないのに聞こえる」が作れてしまう。
 */
export const SENSOR_OFF = "off";
export const SENSOR_NEAR = "near";
export const SENSOR_AREA = "area";

/**
 * 時刻・天候の条件。**天気を時刻より先に見る**（雨の日の夜は「雨」を採る）。
 * 空を見て分かる変化のほうが、プレイヤーにとって説明がつきやすい。
 */
export const CONDITION_RAIN = "rain";
export const CONDITION_DAY = "day";
export const CONDITION_NIGHT = "night";

/** 近くに敵が居る。**一番「今まさに」の情報**なので、どの条件よりも優先する。 */
export const CONDITION_COMBAT = "combat";

/**
 * 空が見えない（地下・洞窟・屋内）。**個人BGM でしか使えない。**
 *
 * 台は動かないので、ある台にとって「地下かどうか」は常に同じ値になり、
 * 条件として意味を持たない（それなら最初からその曲を選べばよい）。
 * 動くのはプレイヤーのほうなので、こちらは個人BGM 専用にしてある。
 */
export const CONDITION_UNDERGROUND = "under";

/**
 * 条件の一覧。**配列の並びがそのまま優先順位**（先にあるものが勝つ）。
 *
 * `CONDITION_KEYS` … 台（ブロック）で選べるもの
 * `SOLO_CONDITION_KEYS` … 個人BGM で選べるもの。地下が入るぶんだけ多い
 */
export const CONDITION_KEYS = [
  CONDITION_COMBAT,
  CONDITION_RAIN,
  CONDITION_NIGHT,
  CONDITION_DAY,
];
export const SOLO_CONDITION_KEYS = [
  CONDITION_COMBAT,
  CONDITION_UNDERGROUND,
  CONDITION_RAIN,
  CONDITION_NIGHT,
  CONDITION_DAY,
];

/** 敵を探す距離と、敵とみなす family。 */
export const COMBAT_RADIUS = 16;
export const MONSTER_FAMILY = "monster";

/**
 * 「地下」の判定。本来は**空が見えるか**で決めたいので、まず真上へレイを飛ばす。
 * レイが使えない環境ではこの高さで代用する（ネザーのように常に屋根がある場所では
 * レイ側が先に当たるので、この値が使われるのは代用のときだけ）。
 */
export const UNDERGROUND_MAX_Y = 50;
export const SKY_RAY_MAX = 320;

/** 夜とみなす時刻の範囲（`world.getTimeOfDay()` は 0〜23999）。 */
export const NIGHT_START_TIME = 13000;
export const NIGHT_END_TIME = 23000;

/** プレイヤーごとの個人BGM音量と再生方式。 */
export const DP_PLAYER_VOLUME = "bgmjb:solo_vol";
export const DP_PLAYER_SOLO_MODE = "bgmjb:solo_mode";

/**
 * そのプレイヤーにだけ効くジュークボックス音量の倍率（既定 1.0）。
 *
 * 台の音量はブロックごとで「設置した側が決める」形だが、マルチだと
 * 「自分にはうるさい」を本人が直せる手段が無かった。台ごと・人ごとに持つと
 * 人数×台数だけキーが増えるので、**人につき 1 つの倍率**を全部の台に掛ける。
 */
export const DP_PLAYER_JUKEBOX_VOLUME = "bgmjb:jb_vol";

/**
 * プレイヤーごとの「個人BGM を条件で変える」割り当て。台側と同じ
 * `"combat=<id>,under=<id>,..."` の形で 1 キーにまとめる。
 */
export const DP_PLAYER_CONDITION = "bgmjb:solo_cond";

/**
 * プレイヤーごとの「再生中のバーを出すか」。**既定は出さない**ので、出す人にだけキーができる。
 *
 * アクションバーは他のアドオンも使う場所なので、既定で毎秒書き換えるのは行儀が悪い。
 */
export const DP_PLAYER_PROGRESS = "bgmjb:prog";

/**
 * 曲ごとの再生回数（ワールドに 1 キー、`"<id>=<回数>,..."`）。
 *
 * 曲ごとに別キーにすると曲数ぶんキーが増える。1 キーにまとめても、
 * 上限（`MAX_TRACKED_PLAY_COUNTS`）を超えたら少ないものから落とすので際限なく伸びない。
 */
export const DP_PLAY_COUNTS = "bgmjb:counts";
export const MAX_TRACKED_PLAY_COUNTS = 200;

/** 曲と曲のあいだに空けられる秒数の上限と刻み。 */
export const MAX_SONG_GAP_SECONDS = 15;
export const SONG_GAP_STEP = 1;

/** 再生中のバーの桁数と、曲名表示を浮かべる高さ。 */
export const PROGRESS_BAR_WIDTH = 10;
export const LABEL_Y_OFFSET = 1.2;

/**
 * プレイヤーごとの「最近かけた曲」（新しい順）。
 *
 * 「前回の曲」は 1 曲しか覚えないので、行ったり来たりする曲が数曲あると
 * 毎回カテゴリを辿り直すことになる。お気に入りと同じ持ち方（曲 id だけ・
 * 無くなった曲は読むときに落とす）で、**登録の操作が要らない**のが違い。
 */
export const DP_PLAYER_HISTORY = "bgmjb:hist";

/**
 * 覚えておく曲数。**少なくてよい。** 多いと「お気に入り」と役割が重なるし、
 * 一覧が長いと目で探すより検索のほうが速くなる。
 */
export const MAX_HISTORY = 5;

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

// --- 選曲装置・消音標・飾り（2026-09-30） ------------------------------------------

/**
 * 選曲装置。**信号や人の出入りで、繋ぎ先の台に「この曲を鳴らす」と指示する。**
 *
 * レッドストーン連動は今まで「前回の曲を鳴らす」しかできず、**曲を指定できなかった**。
 * レバーを並べて選曲盤を作る、部屋ごとに違う曲を割り当てる、といったことが
 * 台の設定だけでは組めない（台 1 つにつき 1 つの設定しか持てないため）。
 *
 * ジングル装置と似ているが役割が逆で、あちらは**BGM を止めずに上へ重ねる**もの、
 * こちらは**BGM そのものを差し替える**もの。だから別のブロックにしてある。
 */
export const BLOCK_SELECTOR_ID = "bgmjb:bgm_selector";

/**
 * 消音標。**2 個以上を台に繋ぐと、その 2 点を囲む直方体の中にいる人には鳴らさない。**
 *
 * エリア標の補集合。全体放送や広い範囲で鳴らしているとき、「この部屋だけ静かに」が
 * 作れなかった（範囲を狭めると他の場所にも届かなくなる）。
 *
 * ⚠ **箱に入った人の音は止まるが、出ても鳴り直さない。** `/playsound` は途中から
 * 鳴らせないので、鳴らし直すとその人の曲だけ頭に戻る。次の曲の切れ目で戻る。
 * スピーカーを壊したときと同じ割り切り（2026-09-21 の修正を参照）。
 */
export const BLOCK_MUTE_ID = "bgmjb:bgm_mute";

/**
 * 飾りだけのブロック 3 種。**記録も設定も持たない**ので、掃除の一覧にも入らない。
 * 音楽室を作るための置き物で、機能は一切無い（依頼者の希望で入れた）。
 */
export const BLOCK_SHELF_ID = "bgmjb:bgm_shelf";
export const BLOCK_AMP_ID = "bgmjb:bgm_amp";
export const BLOCK_MIC_ID = "bgmjb:bgm_mic";

/** 選曲装置の繋ぎ先（blockKey 文字列）。持ち主は選曲装置の側。 */
export const DP_SELECTOR_LINK_PREFIX = "bgmjb:sel|";

/** 選曲装置が鳴らす曲・動作・発火条件・範囲。 */
export const DP_SELECTOR_SONG_PREFIX = "bgmjb:ssng|";
export const DP_SELECTOR_ACTION_PREFIX = "bgmjb:sact|";
export const DP_SELECTOR_TRIGGER_PREFIX = "bgmjb:strg|";
export const DP_SELECTOR_RADIUS_PREFIX = "bgmjb:srad|";

/**
 * 選曲装置の座標をキーに持つ接頭辞の一覧。
 * **他の種類と混ぜてはいけない**（掃除が「この座標にその種類のブロックがあるか」で
 * 判定するので、混ぜるとある種類の掃除が別の種類の記録を消す）。
 */
export const SELECTOR_BLOCK_KEY_PREFIXES = [
  DP_SELECTOR_LINK_PREFIX,
  DP_SELECTOR_SONG_PREFIX,
  DP_SELECTOR_ACTION_PREFIX,
  DP_SELECTOR_TRIGGER_PREFIX,
  DP_SELECTOR_RADIUS_PREFIX,
];

/** 消音標の繋ぎ先。エリア標とまったく同じ持ち方（こちらも別の一覧）。 */
export const DP_MUTE_LINK_PREFIX = "bgmjb:mute|";
export const MUTE_BLOCK_KEY_PREFIXES = [DP_MUTE_LINK_PREFIX];

/**
 * 選曲装置の動作。
 * `play` … 指定した曲を鳴らす（既定）
 * `stop` … 止める
 * `next` … 次の曲へ（スキップと同じ経路）
 */
export const SELECTOR_PLAY = "play";
export const SELECTOR_STOP = "stop";
export const SELECTOR_NEXT = "next";
export const SELECTOR_ACTIONS = [SELECTOR_PLAY, SELECTOR_STOP, SELECTOR_NEXT];

/**
 * 発火条件。**ジングル装置とまったく同じ値を使う**（`off` / `near` / `redstone` / `both`）。
 * 同じ問いに別の言葉を当てると、片方だけ直したときに食い違う。
 */
export const SELECTOR_TRIGGER_OFF = JINGLE_TRIGGER_OFF;
export const SELECTOR_TRIGGER_NEAR = JINGLE_TRIGGER_NEAR;
export const SELECTOR_TRIGGER_REDSTONE = JINGLE_TRIGGER_REDSTONE;
export const SELECTOR_TRIGGER_BOTH = JINGLE_TRIGGER_BOTH;

/**
 * 人が近づいたと見なす距離。**既定は置いただけで鳴り出さない `off`** なので、
 * この値が効くのは条件を変えたときだけ。ジングル装置と同じ幅にしてある。
 */
export const SELECTOR_RADIUS_DEFAULT = 4;
export const SELECTOR_MIN_RADIUS = 1;
export const SELECTOR_MAX_RADIUS = 32;

// --- 台の設定を別の台へ写す ------------------------------------------------------

/**
 * 写し元として覚えておく台（blockKey 文字列）。プレイヤーごと。
 *
 * **値そのものではなく座標を覚える。** 設定を丸ごと 1 つの動的プロパティに詰めると
 * 長さの上限に当たるし、覚えたあとに写し元を直したときは新しい値を貼るのが自然。
 * 写し元が壊されていれば貼るときに気づけるので、そのほうが説明もしやすい。
 */
export const DP_PLAYER_COPY_SOURCE = "bgmjb:cpy";

/**
 * 「設定を写す」で運ぶ記録の一覧。
 *
 * **持ち主（ロック）・前回の曲・鳴らしたイベント名・予約待ちは写さない。**
 * ロックを写せると他人の台を自分のものにできてしまう。残り 3 つは
 * 「今この台で何が起きているか」であって設定ではないので、写すと
 * 貼った先が触ってもいない曲を覚えている状態になる。
 * 名前も写さない（同じ名前の台が並ぶと、一覧で見分けが付かなくなる）。
 */
export const COPYABLE_JUKEBOX_PREFIXES = [
  DP_JUKEBOX_VOLUME_PREFIX,
  DP_JUKEBOX_LOOP_PREFIX,
  DP_JUKEBOX_RADIUS_PREFIX,
  DP_JUKEBOX_REDSTONE_PREFIX,
  DP_JUKEBOX_REDSTONE_FINISH_PREFIX,
  DP_JUKEBOX_SENSOR_PREFIX,
  DP_JUKEBOX_CONDITION_PREFIX,
  DP_JUKEBOX_PARTICLE_PREFIX,
  DP_JUKEBOX_GAP_PREFIX,
  DP_JUKEBOX_LABEL_PREFIX,
  DP_JUKEBOX_PLAYLIST_PREFIX,
  DP_JUKEBOX_SONGLIST_PREFIX,
  DP_JUKEBOX_VOTE_PREFIX,
];

// --- 鳴っている台の一覧 ----------------------------------------------------------

/**
 * 一覧に出す台の数の上限。フォームのボタン数には実質の上限があるし、
 * 20 台も同時に鳴っていれば探している台はその中にある。
 */
export const MAX_ACTIVE_LIST = 20;

// --- 範囲をパーティクルで見せる --------------------------------------------------
//
// 聞こえる範囲（球）もエリア標の箱も、目に見えないと合わせようがない。
// 設定を触った直後だけ枠を描いて消す（常時出すとパーティクルで画面が埋まる）。

/**
 * 枠に使うパーティクル。**実機で出なければ音符に落とす。**
 * 音符を最初から使わないのは、再生中の音符と見分けが付かなくなるため。
 * 出せるかどうかは実機でしか分からないので、投げられたら一度きり切り替える。
 */
export const RANGE_VIEW_PARTICLE = "minecraft:endrod";
export const RANGE_VIEW_FALLBACK_PARTICLE = "minecraft:note_particle";

/** 枠を出しておく長さと、描き直す間隔。 */
export const RANGE_VIEW_TOTAL_TICKS = 60;
export const RANGE_VIEW_INTERVAL_TICKS = 10;

/**
 * 1 回に出す点の数の上限と、枠の刻み。
 *
 * 64 ブロックの箱の辺を 1 ブロックごとに描くと 700 点を超える。
 * 上限で間引くので、大きい範囲では粗くなる（形は分かる）。
 */
export const RANGE_VIEW_MAX_POINTS = 160;
export const RANGE_VIEW_RING_POINTS = 24;
export const RANGE_VIEW_EDGE_STEP = 2;

// --- イントロ→ループ -------------------------------------------------------------

/**
 * 曲の段。イントロを持つ曲は、まずイントロを鳴らし、鳴り終わってから
 * ループ部へ移る。**ループの繰り返しはループ部だけ**を掛け直す。
 */
export const PHASE_INTRO = "intro";
export const PHASE_MAIN = "main";

// --- 歌詞（字幕） ----------------------------------------------------------------

/**
 * 歌詞を出すか。プレイヤーごと・**既定は出さない**（再生中のバーと同じ理由で、
 * アクションバーは他のアドオンも使う場所）。
 */
export const DP_PLAYER_LYRICS = "bgmjb:lyr";

/**
 * 1 曲に持てる歌詞の行数と 1 行の文字数の上限。
 * カタログは全部スクリプトに焼き込まれるので、際限なく増やせない。
 */
export const MAX_LYRIC_LINES = 200;
export const MAX_LYRIC_LENGTH = 60;

/**
 * 1 行を出しておく長さ。次の行の時刻が遠いときに、前の行が延々と残らないように。
 */
export const LYRIC_HOLD_SECONDS = 5;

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
