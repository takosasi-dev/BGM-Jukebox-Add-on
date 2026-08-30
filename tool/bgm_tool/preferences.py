# -*- coding: utf-8 -*-
"""ツールの設定（DAW の環境設定にあたるもの）。

**「何が設定できるか」をここ 1 か所に表で持つ。** 画面はこの表を読んで組み立てる
（`ui/preferences_dialog.py`）ので、項目を足すときに触るのは
**この表と、その値を使う場所の 2 か所だけ**になる。画面側は何も知らなくてよい。

**既定値もここが正本。** 各モジュールの定数（`waveform.CACHE_LIMIT` など）は
そのままにしてあるが、値を使うところでは必ずこの表から読む。定数を消さないのは、
**なぜその値なのかの説明がそこに書いてある**ため（測った数字と理由）。

**保存先は `settings.json`**（`settings.py` が入出力を持つ）。ここは中身の意味だけを
知っていて、ファイルの読み書きは知らない。

## 入れなかったもの

* **波形やスペクトログラムの色** … 触れると嬉しそうに見えるが、選べるようにすると
  「見づらい配色」を選べるようにするだけで、判断の役には立たない
* **加工済み .ogg（`build/`）の上限** … あれは差分再生成の要で、消すと次の生成が
  丸ごとやり直しになる。枚数で切ると「なぜか毎回遅い」の原因になる。
  消したいときはメイン画面の「使っていない音声を整理」から明示的に消す
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

from . import settings as settings_module

#: 画面のタブの並び。
GROUPS: Tuple[str, ...] = ("再生", "表示と操作", "解析", "キャッシュ", "生成")


@dataclass(frozen=True)
class Setting:
    """設定 1 項目。画面はこれだけを見て部品を選ぶ。"""

    key: str
    group: str
    label: str
    #: "bool" / "int" / "float" / "choice"
    kind: str
    default: Any
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    #: choice のときの `[(値, 表示名), ...]`
    choices: Tuple[Tuple[Any, str], ...] = ()
    #: 数値の後ろに出す単位。
    unit: str = ""
    #: 下に小さく出す説明。**「何が起きるか」を書く**（値の意味だけでは選べない）。
    hint: str = ""

    def coerce(self, value: Any) -> Any:
        """外から来た値を、この項目として意味のある形に丸める。

        壊れた値でも例外にしない。設定ファイルに 1 つ妙な値が入っただけで
        画面が開かなくなるのは割に合わない（`Equalizer.from_json` と同じ方針）。
        """
        try:
            if self.kind == "bool":
                return bool(value)
            if self.kind == "choice":
                allowed = [item[0] for item in self.choices]
                return value if value in allowed else self.default
            if self.kind == "int":
                number: float = int(round(float(value)))
            else:
                number = float(value)
        except (TypeError, ValueError):
            return self.default
        if self.minimum is not None:
            number = max(self.minimum, number)
        if self.maximum is not None:
            number = min(self.maximum, number)
        return int(number) if self.kind == "int" else float(number)


SETTINGS: Tuple[Setting, ...] = (
    # --- 再生 ---------------------------------------------------------------
    Setting(
        "editor_packed_sound", "再生", "既定で「パックに入る音」で聴く", "bool", True,
        hint="外すと、素の音にイコライザだけを掛けた音で開きます（F2 でいつでも切り替え）。",
    ),
    Setting(
        "editor_scrub", "再生", "再生バーを掴んでいる間も音を出す", "bool", True,
        hint="掴んだ場所の音がその場で聞こえます（DAW でいうスクラブ）。",
    ),
    Setting(
        "scrub_interval_ms", "再生", "スクラブの飛ばし直し間隔", "int", 100,
        minimum=20, maximum=500, unit="ms",
        hint="短くすると細かく追えますが、短すぎるとシークのやり直しばかりで音が前へ進みません。",
    ),
    Setting(
        "play_window_seconds", "再生", "再生を切り出す窓の長さ", "int", 30,
        minimum=5, maximum=180, unit="秒",
        hint="長いほど繋ぎ目の回数が減り、短いほどイコライザを変えたときの反映が速くなります"
             "（実測: 30 秒で 160ms、5 分丸ごとだと 1.1 秒）。",
    ),
    Setting(
        "preview_sample_rate", "再生", "試し聴きのサンプルレート", "choice", 44100,
        choices=((22050, "22050 Hz（軽い）"), (44100, "44100 Hz（既定）"), (48000, "48000 Hz")),
        hint="22050 Hz にすると 11kHz より上が消え、イコライザの 16kHz バンドが聞こえなくなります。"
             "切り出す時間はほぼ変わりません（実測 75ms → 74ms）。",
    ),
    Setting(
        "cursor_interval_ms", "再生", "再生カーソルの更新間隔", "int", 30,
        minimum=15, maximum=200, unit="ms",
        hint="装置に位置を聞く間隔。短いほど滑らかに動きますが、そのぶん画面を描き直します。",
    ),
    Setting(
        "eq_restart_delay_ms", "再生", "イコライザを変えてから鳴らし直すまでの待ち", "int", 220,
        minimum=0, maximum=1000, unit="ms",
        hint="スライダーを動かしている最中に何度も作り直さないためのまとめ。"
             "0 にすると動かすたびに作り直します。",
    ),
    # --- 表示と操作 ----------------------------------------------------------
    Setting(
        "editor_follow_cursor", "表示と操作", "再生バーを追いかけて表示を送る", "bool", True,
        hint="ズームしているとき、バーが右端まで来たら表示のほうを送ります。",
    ),
    Setting(
        "editor_spectrogram", "表示と操作", "既定でスペクトログラムを出す", "bool", True,
        hint="時間ごとの帯域の分布。描くのに少し時間がかかります（3 分で 166ms）。",
    ),
    Setting(
        "remember_window", "表示と操作", "窓の大きさと位置を覚える", "bool", True,
        hint="閉じたときの姿で次も開きます。外すと毎回既定の大きさになります。",
    ),
    Setting(
        "overview_height", "表示と操作", "上段（曲全体）の高さ", "int", 70,
        minimum=40, maximum=240, unit="px",
    ),
    # 下段（編集）の高さは**設定から外した**。仕切り（Panedwindow）を
    # ドラッグして決めるほうが速いし、数字で決められると「窓に入り切らない」
    # 状態を作れてしまう（実際、190px にしていたころ波形が 1px まで潰れた）。
    Setting(
        "grab_pixels", "表示と操作", "ハンドルを掴める幅", "int", 10,
        minimum=4, maximum=30, unit="px",
        hint="広げると掴みやすくなりますが、開始位置と再生バーが近いときに取り違えやすくなります。",
    ),
    Setting(
        "nudge_seconds", "表示と操作", "矢印キーで動かす幅", "float", 0.1,
        minimum=0.001, maximum=5.0, unit="秒",
    ),
    Setting(
        "fine_nudge_seconds", "表示と操作", "Shift + 矢印キーで動かす幅", "float", 0.01,
        minimum=0.001, maximum=1.0, unit="秒",
        hint="5 分の曲を全体表示すると 1px が 0.3 秒以上になるので、細かい調整はここが頼りになります。",
    ),
    Setting(
        "undo_limit", "表示と操作", "元に戻せる回数", "int", 50,
        minimum=5, maximum=500, unit="回",
    ),
    # --- 解析 ----------------------------------------------------------------
    Setting(
        "band_sample_count", "解析", "帯域を測る窓の数", "int", 6,
        minimum=1, maximum=24, unit="本",
        hint="編集区間へ等間隔に散らして測り、電力領域で平均します。"
             "増やすほど正確になりますが、そのぶん待ちます。",
    ),
    Setting(
        "band_sample_seconds", "解析", "帯域を測る窓 1 本の長さ", "float", 8.0,
        minimum=1.0, maximum=60.0, unit="秒",
    ),
    Setting(
        "seam_search_radius", "解析", "継ぎ目を探す範囲", "float", 5.0,
        minimum=1.0, maximum=60.0, unit="秒",
        hint="今の終了位置の前後どこまで探すか。広げるほど当たる可能性は上がりますが、"
             "時間は範囲にほぼ比例します。",
    ),
    Setting(
        "seam_good_score", "解析", "継ぎ目の合格ライン", "int", 70,
        minimum=40, maximum=95, unit="%",
        hint="これに届かなければ、それらしい候補を出さずに「見つかりませんでした」と言います。"
             "50% まで下げると、まるで違う位置を勧めてきます（実測）。",
    ),
    Setting(
        "silence_noise_db", "解析", "無音とみなすしきい値", "float", -50.0,
        minimum=-90.0, maximum=-10.0, unit="dB",
    ),
    Setting(
        "silence_min_seconds", "解析", "無音とみなす最短の長さ", "float", 0.3,
        minimum=0.05, maximum=10.0, unit="秒",
    ),
    # --- キャッシュ ----------------------------------------------------------
    Setting(
        "wavecache_limit", "キャッシュ", "波形画像を残す枚数", "int", 200,
        minimum=10, maximum=5000, unit="枚",
        hint="超えたぶんは古いものから捨てます。多く残すほど、前に見た曲を開き直したときに速くなります。"
             "**先読みする曲数より少ないと、先に描いたものが押し出されて意味がなくなります。**"
             "1 枚はおよそ 2〜20KB です。",
    ),
    Setting(
        "prefetch_enabled", "キャッシュ", "波形を裏で先に描いておく（先読み）", "bool", True,
        hint="曲を開いたときに待たずに波形が出ます。実測で 217ms → 1ms。"
             "手を動かしている間の描画のほうを必ず優先します。",
    ),
    Setting(
        "prefetch_songs", "キャッシュ", "先読みする曲数", "int", 60,
        minimum=0, maximum=500, unit="曲",
        hint="0 なら全部。選んでいる曲・同じカテゴリ・他のカテゴリの順に描きます。"
             "実測では 16 曲が 8 本並列で 0.61 秒でした。",
    ),
    Setting(
        "prefetch_workers", "キャッシュ", "先読みに使う本数", "int", 2,
        minimum=1, maximum=16, unit="本",
        hint="増やすと早く揃いますが、**いま見ている曲の波形が遅くなります**。"
             "急がない仕事なので少なめにしてあります。",
    ),
    Setting(
        "playback_cache_mb", "キャッシュ", "再生用に切り出した音を残す量", "int", 400,
        minimum=20, maximum=8000, unit="MB",
        hint="同じ場所を聴き直すときの切り出し（1 窓 157ms）を省きます。"
             "30 秒の窓 1 つがおよそ 2.6MB なので、400MB でおよそ 150 窓ぶん。"
             "A/B の切り替えと頭出しの繰り返しがそのぶん速くなります。",
    ),
    Setting(
        "playback_prefetch", "キャッシュ", "開いた曲の頭を先に切り出しておく", "bool", True,
        hint="音源エディタを開いた時点で、開始位置の 1 窓を裏で用意します。"
             "「▶ 開始位置から」を押したときに待ちません。",
    ),
    # --- 解析（スペクトルアナライザー） ----------------------------------------
    Setting(
        "analyzer_enabled", "解析", "鳴っている音の帯域をその場で出す", "bool", True,
        hint="再生中、いま聞こえている音の帯域を棒グラフで出します"
             "（イコライザの右下）。**鳴らしている音そのもの**を読むので、"
             "見えている絵と聞こえている音が食い違いません。",
    ),
    Setting(
        "analyzer_fft_size", "解析", "一度に測るサンプル数", "choice", 2048,
        choices=((512, "512（速い・粗い）"), (1024, "1024"), (2048, "2048（既定）"),
                 (4096, "4096（細かい・重い）")),
        hint="大きいほど低い音まで見分けられますが、そのぶん遅く・反応も鈍くなります"
             "（44100Hz で 2048 なら 21.5Hz 刻み。実測 2.57ms）。",
    ),
    Setting(
        "analyzer_interval_ms", "解析", "帯域を測り直す間隔", "int", 50,
        minimum=20, maximum=500, unit="ms",
        hint="50ms でおよそ 20 回/秒。短くすると滑らかに動きますが、"
             "そのぶん測り直します。",
    ),
    Setting(
        "analyzer_bands", "解析", "棒の本数", "int", 31,
        minimum=8, maximum=64, unit="本",
        hint="20Hz〜20kHz を対数で刻みます。31 本でだいたい 1/3 オクターブ。",
    ),
    # --- 生成 ----------------------------------------------------------------
    Setting(
        "build_workers", "生成", "同時に処理する曲数", "int", 0,
        minimum=0, maximum=32, unit="本",
        hint="0 なら自動（コア数と 8 の小さいほう）。16 コアでの実測は "
             "1 本 14.74 秒 / 8 本 2.37 秒 / 16 本 2.46 秒 — "
             "**増やしすぎると読み書きが競合してむしろ遅くなります**。",
    ),
)

BY_KEY: Dict[str, Setting] = {item.key: item for item in SETTINGS}

#: 既定値だけの辞書。`settings.py` がファイルの既定として使う。
DEFAULTS: Dict[str, Any] = {item.key: item.default for item in SETTINGS}


def load() -> Dict[str, Any]:
    """今の設定。**必ず丸めてから返す**ので、呼ぶ側で範囲を気にしなくてよい。"""
    stored = settings_module.load()
    return {item.key: item.coerce(stored.get(item.key, item.default)) for item in SETTINGS}


def get(key: str) -> Any:
    """1 項目だけ読む。知らない鍵は例外（打ち間違いを黙って既定値にしない）。"""
    setting = BY_KEY[key]
    return setting.coerce(settings_module.load().get(key, setting.default))


def save(values: Dict[str, Any]) -> Dict[str, Any]:
    """渡されたぶんだけ書く。丸めてから保存する。"""
    cleaned = {
        key: BY_KEY[key].coerce(value) for key, value in values.items() if key in BY_KEY
    }
    settings_module.update(**cleaned)
    return load()


def reset(group: Optional[str] = None) -> Dict[str, Any]:
    """既定に戻す。`group` を渡せばそのタブだけ。"""
    targets = [item for item in SETTINGS if group is None or item.group == group]
    settings_module.update(**{item.key: item.default for item in targets})
    return load()


def in_group(group: str) -> Tuple[Setting, ...]:
    return tuple(item for item in SETTINGS if item.group == group)
