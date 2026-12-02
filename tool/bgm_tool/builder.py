# -*- coding: utf-8 -*-
"""「生成」ボタンの本体（FR-5）。

    1. 各音声を .ogg (Vorbis) にする（既に条件を満たしていればコピーで済ませる）
    2. 曲の長さを取得する（登録時に取得済みなのでここでは検証だけ）
    3. bgm_catalog.json と sound_definitions.json を生成する
    4. 固定テンプレート（ブロック定義・スクリプト・モデル・テクスチャ）をコピーする
    5. BP/RP の manifest.json を生成する（UUID は再利用、patch を +1）
    6. 一時フォルダで .mcaddon にまとめ、全工程が成功したときだけ出力先へコピーする

7-6 / 8-4 のとおり、途中で失敗した場合は一時フォルダごと破棄し、
出力先フォルダには何も残さない。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from . import audio, lyrics as lyrics_module, paths, preferences
from . import db as db_module
from .limits import MAX_CATEGORIES, MAX_SONGS_PER_CATEGORY
from .models import Addon, Song

BP_NAME = "BgmJukeboxBP"
RP_NAME = "BgmJukeboxRP"

#: RP 内での音声の置き場所。sound_definitions.json の name と対応する。
SOUND_DIR = "sounds/bgm"

_INVALID_FILENAME_CHARS = '<>:"/\\|?*'


class GenerateError(Exception):
    """生成を開始できない・続行できないときに送出する。出力先には何も残らない。"""


@dataclass
class GenerateResult:
    mcaddon_path: Path
    version: tuple
    included_songs: int
    skipped_songs: int
    warnings: List[str] = field(default_factory=list)


def _number(value: float, digits: int = 3):
    """JSON に書く数値。整数になるものは int にする。

    JS の `JSON.stringify(96.0)` は `96` を返すので、Python 側で `96.0` と書くと
    tools/build_catalog.cjs の出力とバイト単位で食い違う。実害は無いが、
    2 つの生成経路が同じ結果になることをテストで担保できなくなる。
    """
    rounded = round(float(value), digits)
    return int(rounded) if rounded == int(rounded) else rounded


def safe_filename(name: str) -> str:
    cleaned = "".join("_" if ch in _INVALID_FILENAME_CHARS else ch for ch in name).strip()
    cleaned = cleaned.rstrip(". ")
    return cleaned or "bgm_addon"


# --- 生成物のレンダリング -----------------------------------------------------


def build_catalog_dict(
    addon: Addon,
    included: dict,
    durations: Optional[dict] = None,
    intro_durations: Optional[dict] = None,
) -> dict:
    """アドオン本体の仕様書 5.1 のスキーマに合わせたカタログを組み立てる。

    `included` は「生成に含めた曲」の song.id 集合。変換に失敗して外した曲は
    カタログにも sound_definitions にも入れない（本体側の未定義参照検出に引っかかる）。

    `volume` は常に 1.0 を書く。曲ごとの音量は .ogg 側へ焼き込んであるので、
    ここに実際の値を書くと二重に掛かってしまう。`/playsound` の音量引数は
    到達距離も決めてしまうため、コマンドには常に 1.0 を渡して半径を 16 ブロックに
    固定するのが狙い（audio.AudioOptions.volume の説明を参照）。

    `durations` は「実際にパックへ入れた .ogg の長さ」（song.id -> 秒）。
    無音カットのように長さが変わる加工を掛けた場合、登録時に測った値のままだと
    アドオン側のループが実尺とずれるので、こちらを優先して書く。

    `intro_durations` は「イントロの .ogg がパックに入った曲」（song.id -> 実尺）。
    **この辞書に居ることがイントロを出す条件。** イントロだけ変換に失敗した曲に
    `intro_sound_event` を書くと、アドオン側が定義の無いイベントを鳴らそうとする。

    **イントロも歌詞も、持たない曲には項目自体を出さない。** 既存のパックとの
    差分を無駄に増やさないため（この項目が無いカタログも今までどおり読める）。
    """
    durations = durations or {}
    intro_durations = intro_durations or {}
    categories = []
    for category in addon.categories:
        songs = []
        for song in category.songs:
            if song.id not in included:
                continue
            entry = {
                "id": song.slug,
                "display_name": song.display_name,
                "sound_event": song.sound_event_id,
                # 個人BGM型で使う非位置版。省略された場合は sound_event に落ちる。
                "solo_sound_event": solo_sound_event_id(song),
                "duration_seconds": _number(durations.get(song.id, song.duration_seconds)),
                "loop": bool(song.loop),
                "volume": 1,
            }
            if song.id in intro_durations:
                entry["intro_sound_event"] = intro_sound_event_id(song)
                entry["intro_solo_sound_event"] = intro_solo_sound_event_id(song)
                # イントロの**実尺**を書く。ここがずれると、アドオン側が本体へ
                # 切り替える時刻を間違える（早すぎればイントロが途中で切れ、
                # 遅すぎれば無音が挟まる）。
                entry["intro_duration_seconds"] = _number(intro_durations[song.id])
            lines = lyrics_module.catalog_lines(song.lyrics)
            if lines:
                entry["lyrics"] = lines
            songs.append(entry)
        if not songs:
            # 曲が残らなかったカテゴリは本体側でも非表示（FR-9）なので出さない。
            continue
        categories.append(
            {"id": category.slug, "display_name": category.name, "songs": songs}
        )
    return {"categories": categories}


#: ゲーム内で選べる音量の刻み（%）。(キー, 表示名, 刻み)
#:
#: 100% 以外はサウンドイベントを別に用意する必要がある（下の説明）。
#: 参照する .ogg は共通なので音声ファイルは増えないが、**sound_definitions.json の
#: 項目数が「曲数 × 2 モード × 段階数」で増える**。1% 刻みだと 1 曲 200 項目になり、
#: 50 曲で 10,000 項目・数 MB の JSON になる。実機で重いようなら粗くできるよう
#: 選べるようにしてある（アドオン側は用意された段階を見て刻みを自動で合わせる）。
VOLUME_STEP_CHOICES = (
    ("fine", "1% 刻み（細かい）", 1),
    ("normal", "5% 刻み", 5),
    ("coarse", "10% 刻み（軽い）", 10),
)

VOLUME_STEP_BY_KEY = {key: step for key, _label, step in VOLUME_STEP_CHOICES}
DEFAULT_VOLUME_STEP_KEY = "fine"


def volume_percents(step: int) -> tuple:
    """100% を除いた段階の一覧。100% は素のイベント名を使う。"""
    if step <= 0 or step > 100:
        step = VOLUME_STEP_BY_KEY[DEFAULT_VOLUME_STEP_KEY]
    return tuple(percent for percent in range(step, 100, step))


def solo_sound_event_id(song: Song) -> str:
    """個人BGM型で使う、非位置（2D）のサウンドイベント名。"""
    return f"{song.sound_event_id}.solo"


def intro_sound_event_id(song: Song) -> str:
    """イントロ（位置あり）のサウンドイベント名。"""
    return f"{song.sound_event_id}.intro"


def intro_solo_sound_event_id(song: Song) -> str:
    """イントロ（個人BGM型・非位置）のサウンドイベント名。"""
    return f"{solo_sound_event_id(song)}.intro"


def volume_variant_id(base_event: str, percent: int) -> str:
    return f"{base_event}.v{percent}"


def _sound_entry(song: Song, volume: float, is_3d: bool, suffix: str = "") -> dict:
    entry = {
        "name": f"{SOUND_DIR}/{song.slug}{suffix}",
        "stream": True,
        "volume": round(volume, 3),
        "load_on_low_memory": False,
    }
    if not is_3d:
        entry["is3D"] = False
    return entry


#: イントロ用 .ogg のファイル名につける印。本体は `<slug>.ogg`、イントロは
#: `<slug>-intro.ogg`。`sound_definitions.json` の `name` もこれに合わせる。
#:
#: 🔴 **ハイフンであることに意味がある。** `slugify` は英数字以外を `_` に畳むので
#: slug に `-` は現れない。`_intro` にすると、`X.wav` と `X_intro.wav` を取り込んだ人の
#: 「X のイントロ」と「X_intro の本体」が同じファイル名になって上書きし合う
#: （**イントロとループを別ファイルで持っている人はまさにその名前を付ける**ので、
#: この機能を使う人ほど踏む）。ハイフンなら衝突が起こりえない。
INTRO_SUFFIX = "-intro"


def build_sound_definitions(
    addon: Addon, included: dict, intro_included: Optional[dict] = None
) -> dict:
    """サウンドイベント定義。曲ごとに「モード × 音量」ぶんのイベントを作る。

    **カテゴリは record 固定。** `"music"` にすると BGM チャンネル（非位置・2D）で
    鳴るため、`/playsound` に渡した座標も音量も無視され、距離減衰も音量調整も
    効かなくなる（2026-08-02 に実機で確認。仕様書 Q-3 の答えがこれ）。

    **モードで 2 種類。** ジュークボックス型は距離減衰が要り、個人BGM型は逆に
    距離で変わってほしくない。`/playsound` の `minimumVolume` は「可聴範囲の**外**の
    音量」でしかなく範囲内の減衰は止められないので、個人BGM用に非位置
    （`is3D: false`）のイベントを別に用意する。

    **音量は刻みぶんの段階。** `/playsound` の音量引数は主に「聞こえる距離」を決めるもので、
    近くで聞いたときの音量はほとんど変わらない。確実に音量そのものを変えられるのは
    ここの `volume` なので、段階ぶんのイベントを用意しておいてスクリプトが選ぶ。
    こうすると音量を下げても聞こえる範囲を変えずに済む（コマンドには常に 1.0 を渡す）。
    刻みはプロジェクトの設定（既定 1%）。

    どのイベントも同じ .ogg を指すので、音声ファイルは増えない。

    **イントロを持つ曲だけは .ogg が 2 本になる**（本体とイントロ）。
    イントロ側にも本体と**同じ段階ぶん**のイベントを作る。段階を減らすと、
    音量を絞った人のイントロだけ元の音量で鳴る。

    `intro_included` は「イントロの .ogg がパックに入った曲」の集合
    （`None` なら `song.has_intro()` で判断する。音声を作る前の見積り用）。
    """
    step = VOLUME_STEP_BY_KEY.get(addon.volume_step, VOLUME_STEP_BY_KEY[DEFAULT_VOLUME_STEP_KEY])
    percents = (100,) + volume_percents(step)

    definitions = {}
    for category in addon.categories:
        for song in category.songs:
            if song.id not in included:
                continue

            has_intro = (
                song.has_intro() if intro_included is None else song.id in intro_included
            )
            pairs = [(song.sound_event_id, solo_sound_event_id(song), "")]
            if has_intro:
                pairs.append(
                    (
                        intro_sound_event_id(song),
                        intro_solo_sound_event_id(song),
                        INTRO_SUFFIX,
                    )
                )

            for base, solo, suffix in pairs:
                for percent in percents:
                    level = percent / 100.0
                    positional_id = base if percent == 100 else volume_variant_id(base, percent)
                    solo_id = solo if percent == 100 else volume_variant_id(solo, percent)

                    definitions[positional_id] = {
                        "category": "record",
                        "sounds": [_sound_entry(song, level, is_3d=True, suffix=suffix)],
                    }
                    definitions[solo_id] = {
                        "category": "record",
                        # 位置を持たせない。is3D が効かない環境でも減衰しないよう、
                        # 最大音量で聞こえる距離も併せて広げておく。
                        "min_distance": 9999.0,
                        "max_distance": 10000.0,
                        "sounds": [_sound_entry(song, level, is_3d=False, suffix=suffix)],
                    }
    return {"format_version": "1.14.0", "sound_definitions": definitions}


def _js_numbers(value):
    """入れ子をたどって、整数になる float を int に畳む。

    JSON.stringify と同じ数値表現にそろえるための前処理。
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return _number(value)
    if isinstance(value, dict):
        return {key: _js_numbers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_js_numbers(item) for item in value]
    return value


def render_catalog_module(catalog: dict, sound_events: List[str]) -> str:
    """tools/build_catalog.cjs と同じ形の ES モジュールを出す。

    Bedrock のスクリプトは実行時に JSON を読めないので、カタログは JS として渡す。
    2 つの生成経路の出力が一致することは tool/tests/test_catalog_consistency.py が検査する。
    """
    catalog_json = json.dumps(_js_numbers(catalog), indent=2, ensure_ascii=False)
    events_json = json.dumps(sorted(sound_events), indent=2, ensure_ascii=False)
    return (
        "// このファイルは BGM アドオン生成ツールが生成しています。直接編集しないでください。\n"
        "// 正本: addon/BgmJukeboxBP/data/bgm_catalog.json\n"
        "\n"
        f"export const CATALOG = {catalog_json};\n"
        "\n"
        "/** sound_definitions.json で定義済み + 外部既知のサウンドイベント名。 */\n"
        f"export const SOUND_EVENTS = {events_json};\n"
    )


def patch_manifest(template: dict, addon: Addon, version: tuple, is_bp: bool) -> dict:
    """テンプレートの manifest を土台に UUID とバージョンだけ差し替える。

    min_engine_version や @minecraft/server のバージョン指定はテンプレート側の値を
    そのまま使う（アドオン本体を更新したらツールの出力にも自動で追従する）。
    8-1 のとおり、既存プロジェクトの UUID をここで採番し直してはならない。
    """
    manifest = json.loads(json.dumps(template))  # 深いコピー
    version_list = list(version)

    manifest["header"]["uuid"] = addon.bp_header_uuid if is_bp else addon.rp_header_uuid
    manifest["header"]["version"] = version_list

    for module in manifest.get("modules", []):
        if not is_bp:
            module["uuid"] = addon.rp_module_uuid
        elif module.get("type") == "script":
            module["uuid"] = addon.bp_script_uuid
        else:
            module["uuid"] = addon.bp_module_uuid
        module["version"] = version_list

    for dependency in manifest.get("dependencies", []):
        if "uuid" in dependency:
            dependency["uuid"] = addon.rp_header_uuid
            dependency["version"] = version_list

    return manifest


def patch_lang(template_text: str, addon: Addon, version: tuple, pack_label: str) -> str:
    """pack.name / pack.description だけ差し替え、他の翻訳キーは温存する。

    pack.name に版数を入れておくと、ゲーム内のパック一覧の表示名だけで
    反映されたかどうかが分かる。
    """
    version_text = ".".join(str(v) for v in version)
    replacements = {
        "pack.name": f"{addon.name} {pack_label} v{version_text}",
        "pack.description": f"{addon.name}（BGMジュークボックス / {addon.song_count()}曲）",
    }
    lines = []
    seen = set()
    for line in template_text.splitlines():
        key = line.split("=", 1)[0].strip() if "=" in line else None
        if key in replacements:
            lines.append(f"{key}={replacements[key]}")
            seen.add(key)
        else:
            lines.append(line)
    for key, value in replacements.items():
        if key not in seen:
            lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


# --- 生成本体 ----------------------------------------------------------------


def _check_output_dir(output_dir: Path) -> None:
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        probe = output_dir / ".bgmjb_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as err:
        raise GenerateError(
            f"出力先フォルダに書き込めません: {output_dir}\n({err})\n"
            "出力先を選び直してください。"
        ) from err


def _validate_before_generate(addon: Addon) -> None:
    # 8-3: 上限を超えた状態のまま生成処理を実行してはならない。
    if len(addon.categories) == 0:
        raise GenerateError("カテゴリが1件も作成されていません。カテゴリを追加してください。")
    if len(addon.categories) > MAX_CATEGORIES:
        raise GenerateError(
            f"カテゴリ数が上限 {MAX_CATEGORIES} 件を超えています（{len(addon.categories)} 件）。"
        )
    for category in addon.categories:
        if len(category.songs) > MAX_SONGS_PER_CATEGORY:
            raise GenerateError(
                f"カテゴリ「{category.name}」の曲数が上限 {MAX_SONGS_PER_CATEGORY} 件を"
                f"超えています（{len(category.songs)} 件）。"
            )


def _managed_audio_path(addon: Addon, song: Song) -> Path:
    return paths.project_audio_dir(addon.id, addon.slug) / f"{song.slug}.ogg"


def managed_audio_path(addon: Addon, song: Song) -> Path:
    """保管済み .ogg の場所（試聴などに使う）。"""
    return _managed_audio_path(addon, song)


@dataclass(frozen=True)
class SizeEstimate:
    """出来上がる .mcaddon の大きさの見込み。

    実測ぶんと見込みぶんを分けて持つのは、**どこまでが確かな数字か**を
    画面に出すため。「約 120 MB」とだけ出すと、まだ 1 曲も作っていない
    プロジェクトの当てずっぽうと、作り終えたあとの実測が同じ顔で並ぶ。
    """

    #: 今の設定で作った .ogg が実際にあったぶん（バイト）。
    measured: int = 0
    #: まだ作っていない（または設定が変わった）ので長さから見込んだぶん。
    predicted: int = 0
    #: スクリプトやテクスチャなど、曲以外のぶん。
    overhead: int = 0
    #: 見込みで数えた曲数。
    predicted_songs: int = 0

    @property
    def total(self) -> int:
        return self.measured + self.predicted + self.overhead

    @property
    def is_exact(self) -> bool:
        return self.predicted_songs == 0


def estimate_pack(addon: Addon) -> SizeEstimate:
    """出来上がる .mcaddon のおおよそのサイズ。

    音声が大半を占めるので、曲のぶんを足してテンプレート分を乗せれば十分な目安に
    なる。50 曲入れてから「大きすぎる」と気づくのを避けるための表示。

    **作ってあるファイルを数えるだけでは足りない。** それだと音質を「軽量」に
    下げても表示が変わらず（下げた結果は次の生成まで出てこない）、
    何 MB 減るのかを見て決めることができない。**今の設定で作ったものだけ**を
    実測として数え、条件が変わっている曲は長さとビットレートから見込む。
    """
    measured = 0
    predicted = 0
    pending = 0
    kbps = audio.quality_kbps(addon.audio_quality, bool(addon.mono))
    for category in addon.categories:
        for song in category.songs:
            cached = build_cache_path(addon, song)
            if (
                song.build_key
                and cached.is_file()
                and song.build_key == build_key(addon, song)
            ):
                measured += cached.stat().st_size
                continue
            length = song.edited_duration() or float(song.duration_seconds or 0.0)
            predicted += int(length * kbps * 1000 / 8)
            pending += 1

    overhead = 0
    try:
        template_root = paths.template_dir()
        overhead = sum(p.stat().st_size for p in template_root.rglob("*") if p.is_file())
    except OSError:
        pass
    return SizeEstimate(
        measured=measured, predicted=predicted, overhead=overhead, predicted_songs=pending
    )


def estimate_pack_size(addon: Addon) -> int:
    """`estimate_pack` の合計だけが欲しいとき。"""
    return estimate_pack(addon).total


def format_size(size: int) -> str:
    if size >= 1024 * 1024 * 1024:
        return f"{size / 1024 / 1024 / 1024:.1f} GB"
    if size >= 1024 * 1024:
        return f"{size / 1024 / 1024:.1f} MB"
    if size <= 0:
        return "0 KB"
    # 1KB 未満を「0 KB」と出すと空に見えるので切り上げる。
    return f"{math.ceil(size / 1024)} KB"


def build_preview(addon: Addon, song: Song, destination: Path) -> Path:
    """試聴用に「パックへ入るのと同じ音」を作る。

    保管ファイルは加工なしで持っているので、そのまま鳴らしても
    モノラル化・正規化・音量・無音カットの結果を確認できない。
    音量を詰めるときに一番聞きたいのは加工後の音なので、そのつど作り直す。
    """
    options = song_audio_options(addon, song)
    managed = _managed_audio_path(addon, song)
    original = Path(song.source_file_path)

    # 加工が要る場合は元ファイルを優先する（Vorbis を二度通さないため）。
    source = original if original.is_file() else managed
    if not source.is_file():
        raise GenerateError(
            f"「{song.display_name}」の音声ファイルが見つかりません。\n"
            "編集画面から元ファイルを選び直してください。"
        )

    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    audio.convert_to_ogg(source, destination, options)
    return destination


def import_song_audio(addon: Addon, song_slug: str, source: Path) -> float:
    """曲の追加時に呼ぶ。変換済み .ogg をプロジェクトフォルダに保管し、長さを返す。

    6.1 のとおり実体をプロジェクト側に持つことで、元ファイルを移動・削除しても
    生成し直せるようにする。
    """
    destination = paths.project_audio_dir(addon.id, addon.slug) / f"{song_slug}.ogg"
    audio.convert_to_ogg(Path(source), destination)
    return audio.probe_duration(destination)


# --- ラウドネスの測定 ---------------------------------------------------------

#: 「他の曲から浮いている」とみなす、中央値からの差（LUFS）。
#:
#: 1 LUFS はほぼ 1dB。3 LUFS 離れていると並べて聞いたときにはっきり分かる。
LOUDNESS_OUTLIER_LU = 3.0

#: 「浮いている」の判定を始める最小の曲数。
#:
#: 2 曲だと中央値がちょうど真ん中に来るので、離れていれば**両方**が浮いている
#: ことになってしまう。「どれが浮いているか」を知りたいのに全部が挙がるのでは
#: 意味がない。少ないうちは差だけ出して判定はしない。
LOUDNESS_MIN_SONGS = 3


@dataclass
class LoudnessReport:
    measured: int = 0
    skipped: int = 0
    failed: List[str] = field(default_factory=list)
    #: 中央値から離れている曲の説明。ここが「どれが浮いているか」の答えになる。
    outliers: List[str] = field(default_factory=list)
    median: Optional[float] = None
    spread: Optional[float] = None
    #: 一部が浮いているのではなく、全体にばらついている状態。
    #: 印を付けても選別の役に立たないので、差だけを見せる。
    scattered: bool = False


def loudness_key(addon: Addon, song: Song) -> str:
    """測り直しが要るかの判定に使う鍵。測る対象（保管ファイル）の姿だけで決まる。

    音量や正規化の設定は混ぜない。**測るのは加工前の素の音**で、
    「この素材はもともとどれくらいの大きさか」を知りたいため。
    """
    managed = _managed_audio_path(addon, song)
    payload = json.dumps([str(managed), *db_module.source_stat(managed)], ensure_ascii=False)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def measure_loudness(
    db,
    addon: Addon,
    progress: Optional[Callable[[int, int, str], None]] = None,
) -> LoudnessReport:
    """全曲のラウドネスを測る。変わっていない曲は測り直さない。

    正規化を掛ける前に「どれが浮いているか」を見るためのもの。
    1 曲を丸ごと復号するので 1 曲あたり数百 ms かかるが、
    生成と同じくコア数ぶん並べて走らせる。
    """
    report = LoudnessReport()
    songs = [song for category in addon.categories for song in category.songs]
    total = len(songs)

    def measure_one(song: Song):
        """(値, 鍵, 失敗理由)。DB には触らない（別スレッドで走るため）。"""
        key = loudness_key(addon, song)
        if song.loudness_key == key and song.loudness_lufs is not None:
            return (None, key, None)
        managed = _managed_audio_path(addon, song)
        if not managed.is_file():
            return (None, key, f"「{song.display_name}」: 保管ファイルがありません")
        try:
            return (audio.measure_loudness(managed), key, None)
        except (audio.AudioError, OSError) as err:
            return (None, key, f"「{song.display_name}」: {err}")

    workers = build_workers(len(songs))
    if workers <= 1:
        measured = []
        for index, song in enumerate(songs, start=1):
            if progress:
                progress(index, total, song.display_name)
            measured.append(measure_one(song))
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(measure_one, song) for song in songs]
            measured = []
            for index, (song, future) in enumerate(zip(songs, futures), start=1):
                if progress:
                    progress(index, total, song.display_name)
                measured.append(future.result())

    # 書き戻しは曲順にまとめて行う（sqlite はスレッドをまたげない）。
    for song, (value, key, failure) in zip(songs, measured):
        if failure is not None:
            report.failed.append(failure)
            continue
        if value is None:
            report.skipped += 1
            continue
        db.set_song_loudness(song.id, value, key)
        song.loudness_lufs = value
        song.loudness_key = key
        report.measured += 1

    values = sorted(
        song.loudness_lufs for song in songs if song.loudness_lufs is not None
    )
    if values:
        report.median = _median(values)
        report.spread = round(values[-1] - values[0], 2)
        flagged = outlier_song_ids(songs)
        for song in songs:
            if song.id not in flagged:
                continue
            difference = song.loudness_lufs - report.median
            direction = "大きい" if difference > 0 else "小さい"
            report.outliers.append(
                f"「{song.display_name}」{song.loudness_lufs:+.1f} LUFS"
                f"（中央値より {abs(difference):.1f} {direction}）"
            )
        # 判定を見送った場合（曲が少ない・全体にばらついている）は、
        # 印の代わりに差だけを見せる。黙って「浮いている曲なし」にはしない。
        if not flagged and report.spread >= LOUDNESS_OUTLIER_LU:
            report.scattered = True
    return report


def outlier_song_ids(songs: List[Song]) -> set:
    """「他の曲から浮いている」曲の id。

    中央値からの差で見るが、**歯止めを 2 つ置く**:

    * 曲が `LOUDNESS_MIN_SONGS` 未満なら判定しない（2 曲だと両方が挙がる）
    * 半分を超える曲が挙がったら**何も挙げない**。それは「一部が浮いている」のでは
      なく「全体がばらついている」状態で、印を付けても選別の役に立たない
      （そういうときは正規化を掛けるのが答えなので、差のほうを見せる）
    """
    values = [song for song in songs if song.loudness_lufs is not None]
    if len(values) < LOUDNESS_MIN_SONGS:
        return set()
    median = _median([song.loudness_lufs for song in values])
    if median is None:
        return set()
    flagged = {
        song.id
        for song in values
        if abs(song.loudness_lufs - median) >= LOUDNESS_OUTLIER_LU
    }
    if len(flagged) * 2 > len(values):
        return set()
    return flagged


def _median(values: List[float]) -> Optional[float]:
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return round((ordered[middle - 1] + ordered[middle]) / 2, 2)


#: 自動そろえで許す下限の音量。これより下げないと届かない曲は、下限で止めて理由を出す。
#: 0.05 は -26dB。ここまで下げる必要がある時点で、素材か設定のほうを疑うべき。
MATCH_MIN_VOLUME = 0.05

#: 自動そろえで「もう合っている」と見なす差（LU）。
MATCH_TOLERANCE_LU = 0.3


@dataclass
class MatchReport:
    """音量の自動そろえの結果。"""

    target: Optional[float] = None
    changed: List[str] = field(default_factory=list)
    already: int = 0
    #: 下限に当たって目標まで届かなかった曲。
    clipped: List[str] = field(default_factory=list)
    #: 測っていないので触れなかった曲。
    unmeasured: List[str] = field(default_factory=list)


def match_loudness(db, addon: Addon) -> MatchReport:
    """測ったラウドネスをもとに、曲ごとの音量を書き換えて高さをそろえる。

    **合わせる先は「一番静かな曲」**。曲ごとの `volume` は 0.0〜1.0 で、
    下げることしかできないため（1.0 を超えると `/playsound` の到達距離まで
    変わってしまう。AudioOptions.volume の説明を参照）。中央値に合わせようと
    すると、中央値より静かな曲を持ち上げられず、結局そろわない。

    持ち上げたい場合はこの機能ではなく「音量をそろえる」（loudnorm）を使う。
    あちらは音を作り直して -16 LUFS に寄せるので上げられる。こちらは
    **素材の質感をいじらずに高さだけ合わせたい**とき用。
    """
    report = MatchReport()
    if addon.normalize_loudness:
        raise GenerateError(
            "「音量をそろえる」が有効なので、自動そろえは使えません。\n"
            "loudnorm が全曲を -16 LUFS に寄せた後で音量を下げると、"
            "そろえた結果を崩すだけになります。\n"
            "どちらか一方を使ってください。"
        )

    songs = [song for category in addon.categories for song in category.songs]
    measured = [song for song in songs if song.loudness_lufs is not None]
    report.unmeasured = [
        song.display_name for song in songs if song.loudness_lufs is None
    ]
    if not measured:
        return report

    target = min(song.loudness_lufs for song in measured)
    report.target = target

    for song in measured:
        difference = song.loudness_lufs - target  # 0 以上
        if difference <= MATCH_TOLERANCE_LU:
            report.already += 1
            continue
        volume = round(10 ** (-difference / 20), 4)
        if volume < MATCH_MIN_VOLUME:
            volume = MATCH_MIN_VOLUME
            report.clipped.append(
                f"「{song.display_name}」は {difference:.1f} LU 大きく、"
                f"下限（音量 {MATCH_MIN_VOLUME:.2f}）までしか下げられませんでした"
            )
        if abs(song.volume - volume) < 1e-4:
            report.already += 1
            continue
        db.update_song(song.id, volume=volume)
        report.changed.append(
            f"「{song.display_name}」音量 {song.volume:.2f} → {volume:.2f}"
            f"（{difference:.1f} LU 下げ）"
        )
        song.volume = volume
    return report


def loudness_median(addon: Addon) -> Optional[float]:
    return _median(
        [
            song.loudness_lufs
            for category in addon.categories
            for song in category.songs
            if song.loudness_lufs is not None
        ]
    )


def addon_outlier_song_ids(addon: Addon) -> set:
    return outlier_song_ids(
        [song for category in addon.categories for song in category.songs]
    )


# --- 元ファイルの取り込み直し（リロード） -------------------------------------

#: 元ファイルの状態。
SOURCE_OK = "ok"
SOURCE_CHANGED = "changed"
SOURCE_MISSING = "missing"
SOURCE_UNKNOWN = "unknown"


@dataclass
class ReloadReport:
    """取り込み直しの結果。画面のログにそのまま出す。"""

    refreshed: List[str] = field(default_factory=list)
    unchanged: int = 0
    missing: List[str] = field(default_factory=list)
    failed: List[str] = field(default_factory=list)
    #: 元ファイルが短くなったので編集区間を詰め直した曲。黙って変えると驚くので必ず出す。
    adjusted: List[str] = field(default_factory=list)

    def changed_count(self) -> int:
        return len(self.refreshed)


def source_status(song: Song) -> str:
    """元ファイルが差し替えられているかどうか。

    `unknown` は「取り込んだ時点の姿を記録していない」状態
    （この機能より前に登録された曲）。変わったとは言い切れないので、
    まとめての取り込み直しでは触らない。個別に指示されたときだけ入れ直す。
    """
    original = Path(song.source_file_path)
    mtime, size = db_module.source_stat(original)
    if mtime is None:
        return SOURCE_MISSING
    if song.source_mtime is None or song.source_size is None:
        return SOURCE_UNKNOWN
    if abs(mtime - float(song.source_mtime)) > 1e-6 or int(size) != int(song.source_size):
        return SOURCE_CHANGED
    return SOURCE_OK


def _reconcile_edits(db, song: Song, new_duration: float) -> Optional[str]:
    """元ファイルが短くなった場合に、編集区間をはみ出さない値へ詰め直す。

    そのままにすると `set_song_edit` の検証を通らない値が DB に残り、
    次に音源エディタを開いたときに保存できなくなる。
    @returns 詰め直した場合の説明文（触らなかったら None）
    """
    if not song.has_edits():
        return None

    start = float(song.edit_start or 0.0)
    end = song.edit_end
    if start >= new_duration - 0.1:
        # 開始位置ごと曲の外に出た。編集を捨てて元に戻すしかない。
        db.set_song_edit(song.id, 0.0, None, 0.0, 0.0)
        return f"「{song.display_name}」: 元ファイルが短くなったため、区間の指定を解除しました。"
    if end is not None and end > new_duration:
        length = new_duration - start
        fade_in = min(float(song.fade_in or 0.0), length)
        fade_out = min(float(song.fade_out or 0.0), max(0.0, length - fade_in))
        db.set_song_edit(song.id, start, None, fade_in, fade_out)
        return (
            f"「{song.display_name}」: 元ファイルが短くなったため、"
            "終了位置を曲の最後に合わせました。"
        )
    return None


def refresh_song_source(db, addon: Addon, song: Song) -> float:
    """1曲ぶん、元ファイルを取り込み直す。新しい長さを返す。

    保管ファイルを作り直すので、`build_key` に混ぜてある保管ファイルの更新時刻が
    変わり、**次の生成ではこの曲だけが作り直される**（差分再生成）。
    """
    original = Path(song.source_file_path)
    duration = import_song_audio(addon, song.slug, original)
    mtime, size = db_module.source_stat(original)
    db.set_song_source(song.id, str(original), duration, mtime, size)
    return duration


def reload_sources(
    db,
    addon: Addon,
    song_ids: Optional[list] = None,
    include_unknown: bool = False,
    progress: Optional[Callable[[int, int, str], None]] = None,
) -> ReloadReport:
    """元ファイルが差し替わっている曲を取り込み直す。

    外部の編集ソフトで曲を直したあと、ツール側に反映させるための入り口。
    **変わっていない曲は触らない。** 全部入れ直すと変換に時間がかかるうえ、
    保管ファイルの更新時刻が動いて差分再生成の意味が無くなる。

    @param song_ids  対象を絞る場合の曲 id。None なら全曲を見る。
    @param include_unknown  取り込み時の記録が無い曲も入れ直すか。
    """
    report = ReloadReport()
    targets = [
        song
        for category in addon.categories
        for song in category.songs
        if song_ids is None or song.id in set(song_ids)
    ]
    total = len(targets)

    for index, song in enumerate(targets, start=1):
        if progress:
            progress(index, total, song.display_name)

        status = source_status(song)
        if status == SOURCE_MISSING:
            report.missing.append(
                f"「{song.display_name}」: 元ファイルが見つかりません（{song.source_file_path}）"
            )
            continue
        if status == SOURCE_OK or (status == SOURCE_UNKNOWN and not include_unknown):
            report.unchanged += 1
            continue

        try:
            duration = refresh_song_source(db, addon, song)
        except (audio.AudioError, OSError) as err:
            report.failed.append(f"「{song.display_name}」: {err}")
            continue

        note = _reconcile_edits(db, db.get_song(song.id), duration)
        if note:
            report.adjusted.append(note)
        report.refreshed.append(f"「{song.display_name}」（{duration:.1f} 秒）")

    return report


#: `song_audio_options` の `part`。イントロを持つ曲は .ogg を 2 本に分ける。
PART_FULL = "full"
PART_INTRO = "intro"
PART_MAIN = "main"


def song_audio_options(
    addon: Addon, song: Song, part: str = PART_FULL
) -> audio.AudioOptions:
    """その曲を .ogg にするときの加工内容。

    音量と区間・フェードは曲ごと、ラウドネス正規化とモノラル化と音質は
    プロジェクト全体の設定。

    **曲に区間やフェードが入っていれば `trim_silence` は掛けない。** プロジェクト
    全体の無音カットは「まとめて雑に落とす」手段で、音源エディタで自分で決めた
    開始位置より手前から無音判定で削られると、なぜそこが消えたのかを説明できなく
    なる（音源エディタ設計書 7章）。曲ごとの指定のほうを優先する。

    `part` はイントロを持つ曲のどちらを作るか:

    * `PART_FULL` … 曲まるごと（試聴や波形の描画。イントロは考えない）
    * `PART_INTRO` … `[edit_start, intro_end)`
    * `PART_MAIN` … `[intro_end, edit_end)`

    イントロを持たない曲ではどれも同じものを返す（呼ぶ側が場合分けしないため）。

    🔴 **フェードインはイントロ側、フェードアウトは本体側へ割り振る。**
    両方に掛けると、イントロから本体へ移る繋ぎ目で音が凹む
    （イントロの終わりで消えて、本体の頭でまた上がってくる）。

    **切り出すときは `trim_silence` も落とす。** 自分でイントロの切れ目を
    決めているのに、その手前から無音判定で削られたら繋ぎ目がずれる
    （区間を指定したときと同じ理由）。
    """
    has_edits = song.has_edits()
    slicing = part in (PART_INTRO, PART_MAIN) and song.has_intro()

    start = float(song.edit_start or 0.0)
    end = song.edit_end
    fade_in = float(song.fade_in or 0.0)
    fade_out = float(song.fade_out or 0.0)
    if slicing:
        if part == PART_INTRO:
            end = float(song.intro_end)
            fade_out = 0.0
        else:
            start = float(song.intro_end)
            fade_in = 0.0

    return audio.AudioOptions(
        volume=float(song.volume),
        normalize_loudness=bool(addon.normalize_loudness),
        mono=bool(addon.mono),
        quality=audio.QUALITY_BY_KEY.get(addon.audio_quality, audio.DEFAULT_QUALITY),
        trim_silence=bool(addon.trim_silence) and not has_edits and not slicing,
        start=start,
        end=end,
        fade_in=fade_in,
        fade_out=fade_out,
        equalizer=song.equalizer,
        effects=song.effects,
        cuts=tuple(song.cuts or ()),
    )


def build_cache_path(addon: Addon, song: Song) -> Path:
    """加工済み .ogg（パックへ入れるのと同じもの）の置き場所。"""
    return paths.project_build_dir(addon.id, addon.slug) / f"{song.slug}.ogg"


def intro_build_cache_path(addon: Addon, song: Song) -> Path:
    """イントロの加工済み .ogg の置き場所（`<slug>_intro.ogg`）。

    本体と同じフォルダに置く。`build_key` はイントロも含めた 1 本で持つので、
    イントロを付け替えれば本体も一緒に作り直される（片方だけ古いのが残らない）。
    """
    return paths.project_build_dir(addon.id, addon.slug) / f"{song.slug}{INTRO_SUFFIX}.ogg"


def remove_build_cache(addon: Addon, song: Song) -> bool:
    """1曲ぶんの加工済み .ogg を捨てる。曲を削除したときに呼ぶ。

    **捨てるのは `build/` だけ。`audio/` の保管ファイルには触らない。**
    保管ファイルは元ファイルを失ったときの最後の砦なので、
    曲を消した拍子に音源そのものが消えるのは割に合わない
    （そちらは「使っていない音声を整理」で明示的に消す）。
    """
    removed = False
    for cached in (build_cache_path(addon, song), intro_build_cache_path(addon, song)):
        try:
            if cached.is_file():
                cached.unlink()
                removed = True
        except OSError:
            pass
    return removed


def sweep_build_cache(addon: Addon) -> int:
    """今のプロジェクトに無い曲の加工済み .ogg を回収する。捨てた件数を返す。

    削除の経路は 1 つではない（曲の削除・カテゴリごと削除・取り込みのやり直し）ので、
    生成のたびにここで拾い直す。`build/` は再現できるので、
    間違って消しても次の生成で作られるだけ。
    """
    directory = paths.project_build_dir(addon.id, addon.slug)
    if not directory.is_dir():
        return 0
    alive = {song.slug for category in addon.categories for song in category.songs}
    removed = 0
    for path in directory.glob("*.ogg"):
        if cache_stem_slug(path.stem) in alive:
            continue
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def cache_stem_slug(stem: str) -> str:
    """`build/` のファイル名から曲の slug を割り出す。

    **イントロは `<slug>-intro.ogg` という別ファイル。** ここで印を外さずに
    「slug と一致するか」だけで見ると、**生成のたびにイントロの加工済み
    ファイルが「知らない曲」として捨てられる**（差分再生成が毎回外れる）。
    """
    if stem.endswith(INTRO_SUFFIX):
        return stem[: -len(INTRO_SUFFIX)]
    return stem


@dataclass
class UnusedFile:
    """どのプロジェクトの何が使われていないか。画面にそのまま出す。"""

    path: Path
    size: int
    reason: str


def find_unused_audio(db) -> List[UnusedFile]:
    """プロジェクトフォルダの中で、もう使われていない音声を探す。

    **消さずに一覧を返すだけ。** 実際に消すのは `remove_unused_files`。
    保管ファイルを消すのは取り返しがつかないので、必ず中身を見せてから確認を取る。

    拾うもの:
      * 削除済みプロジェクトのフォルダごと
      * 生きているプロジェクトの、DB に無い曲の .ogg（`audio/` と `build/` の両方）
    """
    root = paths.projects_dir()
    if not root.is_dir():
        return []

    expected = {}
    for row in db.list_addons():
        addon = db.load_addon(row["id"])
        expected[paths.project_dir(addon.id, addon.slug).resolve()] = {
            song.slug for category in addon.categories for song in category.songs
        }

    found: List[UnusedFile] = []
    for directory in sorted(root.iterdir()):
        if not directory.is_dir():
            continue
        slugs = expected.get(directory.resolve())
        if slugs is None:
            # プロジェクトごと消えている。
            for path in sorted(directory.rglob("*")):
                if path.is_file():
                    found.append(
                        UnusedFile(path, path.stat().st_size, f"削除済みプロジェクト（{directory.name}）")
                    )
            continue
        for sub, label in (("audio", "保管ファイル"), ("build", "加工済み")):
            folder = directory / sub
            if not folder.is_dir():
                continue
            for path in sorted(folder.glob("*.ogg")):
                # `build/` にはイントロの `<slug>_intro.ogg` も居る。
                if cache_stem_slug(path.stem) in slugs or path.stem in slugs:
                    continue
                found.append(
                    UnusedFile(path, path.stat().st_size, f"削除された曲の{label}（{path.stem}）")
                )
    return found


def remove_unused_files(files: List[UnusedFile]) -> tuple:
    """一覧で示したファイルを消す。(消せた件数, 空けたバイト数, 消せなかったもの)。"""
    removed = 0
    freed = 0
    failed = []
    directories = set()
    for item in files:
        try:
            size = item.path.stat().st_size
            item.path.unlink()
            removed += 1
            freed += size
            directories.add(item.path.parent)
        except OSError as err:
            failed.append(f"{item.path.name}: {err}")

    # 空になったフォルダも畳む（プロジェクトごと消えている場合の後始末）。
    # **projects/ そのものより上へは絶対に遡らない。**
    root = paths.projects_dir().resolve()
    for directory in sorted(directories, key=lambda p: len(p.parts), reverse=True):
        for target in (directory, directory.parent):
            try:
                resolved = target.resolve()
                if resolved == root or root not in resolved.parents:
                    continue
                if resolved.is_dir() and not any(resolved.iterdir()):
                    resolved.rmdir()
            except OSError:
                pass
    return (removed, freed, failed)


def build_key(addon: Addon, song: Song) -> str:
    """加工済み .ogg を作り直す必要があるかの判定に使う鍵。

    **加工の指示だけでなく、素材ファイルの姿（更新時刻とサイズ）も混ぜる。**
    指示が同じでも元ファイルが差し替わっていれば作り直さなければならない。
    元と保管の両方を見るのは、どちらが使われるかが「そのとき存在するほう」で
    決まるため（`_build_song_audio` の説明を参照）。
    """
    options = song_audio_options(addon, song)
    original = Path(song.source_file_path)
    managed = _managed_audio_path(addon, song)
    payload = [
        round(options.volume, 6),
        options.normalize_loudness,
        options.mono,
        options.quality,
        options.trim_silence,
        round(options.start, 4),
        None if options.end is None else round(options.end, 4),
        round(options.fade_in, 4),
        round(options.fade_out, 4),
        # イコライザも鍵に混ぜる。混ぜ忘れると、EQ を変えても
        # 前回の加工済みファイルが使い回されて「変えたのに音が変わらない」になる。
        options.equalizer.to_json() if options.equalizer is not None else "",
        # エフェクトも同じ理由で混ぜる（混ぜ忘れると
        # 「速さを変えたのに前の .ogg が使い回される」ことになる）。
        options.effects.to_json() if options.effects is not None else "",
        db_module.dump_cuts(options.cuts),
        [str(original), *db_module.source_stat(original)],
        [str(managed), *db_module.source_stat(managed)],
    ]
    # 🔴 **イントロも鍵に混ぜる。** 混ぜ忘れると、イントロを付け替えても
    # 前回の加工済みファイルが使い回されて「変えたのに切れ目が動かない」になる。
    #
    # **持たない曲では末尾に足さない。** 足すと既存のプロジェクト全曲の鍵が
    # 変わって、イントロと関係なく一度だけ全曲が作り直される。
    if song.has_intro():
        payload.append(["intro", round(float(song.intro_end), 4)])
    return hashlib.sha1(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()


def _is_usable_ogg(path: Path) -> bool:
    try:
        return path.is_file() and audio.is_bedrock_ready_ogg(path)
    except audio.AudioError:
        return False


def measure_packed_duration(target: Path, song: Song, options: audio.AudioOptions, warnings: List[str]):
    """パックへ入れた .ogg の実尺。長さが変わらない加工なら測り直さない。

    ffprobe を 1 曲ごとに呼ぶぶんだけ遅くなるので、必要なときだけ測る。
    """
    if not options.changes_duration():
        return None
    try:
        return audio.probe_duration(target)
    except audio.AudioError as err:
        warnings.append(
            f"「{song.display_name}」: 加工後の長さを測れませんでした（{err}）。"
            "登録時の長さを使います。"
        )
        return None


def _ensure_managed_audio(addon: Addon, song: Song, warnings: List[str]) -> bool:
    """保管ファイル（加工なしの .ogg）が使える状態にする。

    プロジェクト側の保管ファイルは「変換しただけ・加工なし」で持つ。音量などは
    生成のたびにここから掛け直すので、設定を変えても二重に掛からない。
    """
    managed = _managed_audio_path(addon, song)
    original = Path(song.source_file_path)
    if _is_usable_ogg(managed):
        return True
    if not original.is_file():
        return False
    try:
        audio.convert_to_ogg(original, managed)
        return True
    except (audio.AudioError, OSError) as err:
        warnings.append(f"「{song.display_name}」: 保管ファイルを作り直せませんでした（{err}）")
        return False


#: 加工を同時に走らせる本数の上限。
#:
#: 音声だけの ffmpeg はほぼ 1 コアしか使わないので、曲を並べて走らせたぶんだけ速くなる。
#: ただし上げ続けても頭打ちになる。16 コアの環境で 16 曲 × 90 秒（フェード付き）を
#: 実測した結果:
#:
#:     1 本 14.74 秒 / 2 本 7.09 / 4 本 3.80 / 8 本 2.37 / 16 本 2.46
#:
#: 8 本で 6.2 倍まで縮み、**16 本はむしろ僅かに遅い**。読み書きが同じディスクに
#: 集中するためで、コア数をそのまま使う意味は無い。だから上限を 8 に置いてある。
MAX_BUILD_WORKERS = 8


def build_workers(song_count: int) -> int:
    """同時に走らせる本数。曲数より多く立てても意味がないので絞る。

    設定で明示されていればそれを使う（0 は自動）。**曲数での頭打ちは
    設定を無視しない** — 3 曲しかないのに 16 本立てても速くならないし、
    設定した本数がそのまま立つと思っている人はいない。
    """
    wanted = preferences.get("build_workers")
    if wanted > 0:
        return max(1, min(wanted, max(1, song_count)))
    cpu = os.cpu_count() or 1
    return max(1, min(cpu, MAX_BUILD_WORKERS, max(1, song_count)))


@dataclass
class _BuiltAudio:
    """1 曲ぶんの加工結果。**DB には触らない**（別スレッドで作るため）。

    sqlite の接続はスレッドをまたいで使えないので、書き込みは呼び出し側が
    順番に行う。警告も曲ごとに分けて持ち、呼び出し側が曲順に並べ直す
    （完了順に混ぜると、同じ操作で毎回違う順に警告が出て読みにくい）。
    """

    path: Optional[Path] = None
    duration: Optional[float] = None
    #: イントロを持つ曲だけ入る（`<slug>_intro.ogg` と、その実尺）。
    #: **`intro_path` が None ならイントロはパックに入らない** —
    #: カタログにもサウンドイベントにも出さない判断をここでする。
    intro_path: Optional[Path] = None
    intro_duration: Optional[float] = None
    key: Optional[str] = None
    cached: bool = False
    warnings: List[str] = field(default_factory=list)


def _build_song_audio(addon: Addon, song: Song) -> _BuiltAudio:
    """加工済み .ogg を作る本体。スレッドから呼ぶので DB には一切触らない。

    **条件が前回と同じなら作り直さない。** 50 曲入ったプロジェクトで 1 曲だけ
    音源エディタで直したときに、残り 49 曲まで ffmpeg に通し直すのは待ち時間の
    無駄でしかない。条件のハッシュ（`build_key`）が一致していて、加工済み
    ファイルが実際に残っていれば、それをそのまま使う。

    キャッシュに乗らない・壊れている場合は素直に作り直すだけなので、
    `build/` フォルダごと消しても動作は変わらない（次が遅くなるだけ）。
    """
    result = _BuiltAudio()
    key = build_key(addon, song)
    cached = build_cache_path(addon, song)
    intro_cached = intro_build_cache_path(addon, song)
    has_intro = song.has_intro()

    if song.intro_end is not None and not has_intro:
        # **黙ってイントロ無しにしない。** 元ファイルを短いものへ差し替えると
        # 起こりうるし、気づけるのは「実機でイントロが鳴らない」でしかない。
        result.warnings.append(
            f"「{song.display_name}」: イントロの終わり（{float(song.intro_end):.2f} 秒）が"
            "使う区間の外にあるので、イントロなしで作りました。"
        )

    if (
        song.build_key
        and song.build_key == key
        and _is_usable_ogg(cached)
        and (not has_intro or _is_usable_ogg(intro_cached))
    ):
        result.path = cached
        result.duration = song.build_duration
        result.key = key
        result.cached = True
        if has_intro:
            # **イントロの実尺は DB に控えていないので、ここで測る。**
            # 列を増やさない代わりに ffprobe を 1 回だけ余分に呼ぶ
            # （イントロを持つ曲だけ・1 回だけなので、差分再生成の意味は残る）。
            result.intro_path = intro_cached
            result.intro_duration = measure_packed_duration(
                intro_cached,
                song,
                song_audio_options(addon, song, PART_INTRO),
                result.warnings,
            )
        return result

    options = song_audio_options(addon, song, PART_MAIN if has_intro else PART_FULL)
    managed = _managed_audio_path(addon, song)
    managed_ok = _ensure_managed_audio(addon, song, result.warnings)
    original = Path(song.source_file_path)

    # 加工が要る場合は元ファイルを優先する。
    # 保管済みの .ogg から作り直すと Vorbis を二度通すことになり、余計に音質が落ちる。
    if options.is_noop():
        source = managed if managed_ok else (original if original.is_file() else None)
    else:
        source = original if original.is_file() else (managed if managed_ok else None)
    if source is None:
        return result

    cached.parent.mkdir(parents=True, exist_ok=True)
    try:
        audio.convert_to_ogg(source, cached, options)
    except (audio.AudioError, OSError) as err:
        cached.unlink(missing_ok=True)
        result.warnings.append(f"「{song.display_name}」: {err} この曲をスキップしました。")
        return result

    # 長さが変わる加工（無音カット・区間の切り出し）を掛けたときだけ測り直す。
    # ffprobe を 1 曲ごとに呼ぶぶんだけ遅くなるので、必要なときしか測らない。
    result.duration = measure_packed_duration(cached, song, options, result.warnings)
    result.path = cached
    result.key = key

    if has_intro:
        # **イントロは同じ素材から区間だけ変えて切り出す。** フェードインは
        # こちら、フェードアウトは本体側（`song_audio_options` を参照）。
        intro_options = song_audio_options(addon, song, PART_INTRO)
        try:
            audio.convert_to_ogg(source, intro_cached, intro_options)
        except (audio.AudioError, OSError) as err:
            # **イントロだけ失敗したら曲は落とさない。** イントロが鳴らない
            # だけで曲は聞けるので、除外するほうが損（契約書 §2 と同じ方針）。
            intro_cached.unlink(missing_ok=True)
            result.warnings.append(
                f"「{song.display_name}」: イントロを作れませんでした（{err}）。"
                "イントロなしで入れます。"
            )
        else:
            result.intro_path = intro_cached
            result.intro_duration = measure_packed_duration(
                intro_cached, song, intro_options, result.warnings
            )
    return result


def _record_build_state(db, song: Song, built: _BuiltAudio) -> None:
    """加工結果を DB と Song に書き戻す。**呼び出し元スレッドから順番に呼ぶこと。**"""
    if built.path is None or built.cached:
        return
    # 次回のために目印を残す。DB に書けなくても生成そのものは続ける
    # （次の生成でもう一度作り直すだけ）。
    if db is not None and song.id is not None:
        try:
            db.set_song_build_state(song.id, built.key, built.duration)
        except Exception:  # noqa: BLE001 - キャッシュの記録に失敗しても生成は止めない
            pass
    song.build_key = built.key
    song.build_duration = built.duration


def ensure_built_audio(db, addon: Addon, song: Song, warnings: List[str]):
    """加工済み .ogg を用意して (パス, 実尺 or None) を返す。作れなければ None。

    1 曲だけ欲しいとき（試聴など）用。生成では `build_all_audio` を使う。
    """
    built = _build_song_audio(addon, song)
    warnings.extend(built.warnings)
    if built.path is None:
        return None
    _record_build_state(db, song, built)
    return (built.path, built.duration)


def build_all_audio(
    db,
    addon: Addon,
    songs: List[Song],
    progress: Optional[Callable[[Song], None]] = None,
    workers: Optional[int] = None,
) -> Dict[int, _BuiltAudio]:
    """全曲の加工を**並べて**走らせ、song.id -> 結果 を返す。

    ffmpeg は別プロセスなので、待っている間 Python 側のロックは離れている。
    スレッドを並べるだけでコア数ぶん実際に速くなる（プロセスを起こす必要はない）。

    **DB への書き込みはこの関数が曲順に行う**（sqlite はスレッドをまたげない）。
    警告は結果に入れたまま返し、呼び出し側が曲ごとに取り込む。完了順に混ぜると、
    同じプロジェクトを生成するたびに警告の順が変わってしまう。
    """
    results: Dict[int, _BuiltAudio] = {}
    if not songs:
        return results

    count = workers if workers is not None else build_workers(len(songs))
    if count <= 1:
        for song in songs:
            if progress:
                progress(song)
            results[song.id] = _build_song_audio(addon, song)
    else:
        with ThreadPoolExecutor(max_workers=count) as pool:
            futures = {song.id: pool.submit(_build_song_audio, addon, song) for song in songs}
            for song in songs:
                if progress:
                    progress(song)
                results[song.id] = futures[song.id].result()

    for song in songs:
        _record_build_state(db, song, results[song.id])
    return results


def _stage_song_audio(song: Song, built: _BuiltAudio, stage_rp: Path, warnings: List[str]) -> tuple:
    """加工済みの音声を RP へ配置する。失敗したらこの曲だけスキップする（FR-8 / 7-5）。

    @returns (入れられたか, 実尺 or None)。実尺は測り直したときだけ入る。
             `None` も正常な戻り値なので、成否と一緒には返さない
             （偽値と失敗を取り違えると、鳴らない曲が黙って混ざる）。
    """
    # 理由がまだ何も出ていないときだけ「見つかりません」を足す。
    #
    # **判定は件数で行う。** 曲名がどこかの警告に含まれるかで見ると、
    # 「戦闘」と「戦闘2」のように片方が他方の一部になっている名前で取り違え、
    # **理由を出さないままスキップする**ことになる（禁止事項 8-2 違反）。
    if built.path is None:
        if not built.warnings:
            warnings.append(
                f"「{song.display_name}」: 音声ファイルが見つかりません"
                f"（{song.source_file_path}）。この曲をスキップしました。"
                "元ファイルを選び直してください。"
            )
        return (False, None)

    source, duration = built.path, built.duration
    target = stage_rp / SOUND_DIR / f"{song.slug}.ogg"
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copyfile(source, target)
    except OSError as err:
        target.unlink(missing_ok=True)
        warnings.append(f"「{song.display_name}」: {err} この曲をスキップしました。")
        return (False, None)

    # イントロは別ファイル（`<slug>_intro.ogg`）。**入れられなければ
    # `intro_path` を消す** — カタログとサウンドイベントの判断はここを見るので、
    # 消さないと定義の無い .ogg を指すイベントが残る。
    if built.intro_path is not None:
        intro_target = stage_rp / SOUND_DIR / f"{song.slug}{INTRO_SUFFIX}.ogg"
        try:
            shutil.copyfile(built.intro_path, intro_target)
        except OSError as err:
            intro_target.unlink(missing_ok=True)
            built.intro_path = None
            warnings.append(
                f"「{song.display_name}」: イントロを入れられませんでした（{err}）。"
                "イントロなしで入れます。"
            )
    return (True, duration)


def generate(
    db,
    addon: Addon,
    output_dir: Path,
    template_root: Optional[Path] = None,
    progress: Optional[Callable[[int, int, str], None]] = None,
) -> GenerateResult:
    """.mcaddon を生成して出力先に置く。DB のバージョン確定は成功後のみ行う。"""
    output_dir = Path(output_dir)
    template_root = Path(template_root) if template_root else paths.template_dir()

    _validate_before_generate(addon)
    _check_output_dir(output_dir)

    # 「動く状態」のスナップショットを 1 世代残す。
    # カテゴリを誤って消すと中の曲ごと消えるので、その保険。
    db.backup()

    if not (template_root / BP_NAME / "manifest.json").is_file():
        raise GenerateError(
            f"テンプレートが見つかりません: {template_root}\n"
            "開発時は python tool/sync_templates.py を実行してください。"
        )

    version = addon.next_version()
    warnings: List[str] = []
    total_steps = 5 + addon.song_count()
    step = 0

    def report(message: str) -> None:
        nonlocal step
        step += 1
        if progress:
            progress(step, total_steps, message)

    # 削除された曲の加工済みファイルをここで回収する。削除の経路が複数あるので、
    # 生成のたびに拾い直すのが確実（`build/` は再現できるので消して困らない）。
    sweep_build_cache(addon)

    stage_root = Path(tempfile.mkdtemp(prefix="bgmjb_build_"))
    try:
        report("テンプレートを展開しています")
        stage_bp = stage_root / BP_NAME
        stage_rp = stage_root / RP_NAME
        shutil.copytree(template_root / BP_NAME, stage_bp)
        shutil.copytree(template_root / RP_NAME, stage_rp)

        # --- 音声 ---
        # 加工はコア数ぶん並べて走らせる。RP への配置と警告の取り込みは、
        # そのあとで**曲順に**行う（結果が同じ順に並ぶようにするため）。
        included = {}
        durations = {}
        intro_durations = {}
        songs = [song for category in addon.categories for song in category.songs]
        built_all = build_all_audio(
            db, addon, songs, progress=lambda s: report(f"音声を処理しています: {s.display_name}")
        )
        for song in songs:
            built = built_all[song.id]
            warnings.extend(built.warnings)
            # 無音カットや区間の切り出しは長さを変えるので、
            # 加工済みファイルを作った時点で測った実尺を受け取る。
            ok, measured = _stage_song_audio(song, built, stage_rp, warnings)
            if not ok:
                continue
            included[song.id] = song
            if measured is not None:
                durations[song.id] = measured
            if built.intro_path is not None:
                # 測れなかったときは指定した区間の長さで代用する。
                # **書かないという選択はしない** — カタログに
                # `intro_duration_seconds` が無いイントロはアドオン側が落とす。
                nominal = song_audio_options(addon, song, PART_INTRO).effective_duration(
                    song.duration_seconds
                )
                intro_durations[song.id] = (
                    built.intro_duration
                    if built.intro_duration is not None
                    else (nominal or 0.0)
                )

        # --- カタログ / サウンド定義 ---
        report("カタログを生成しています")
        catalog = build_catalog_dict(addon, included, durations, intro_durations)
        sound_definitions = build_sound_definitions(addon, included, intro_durations)

        _write_json(stage_bp / "data" / "bgm_catalog.json", catalog)
        _write_json(stage_rp / "sounds" / "sound_definitions.json", sound_definitions)
        (stage_bp / "scripts" / "data").mkdir(parents=True, exist_ok=True)
        (stage_bp / "scripts" / "data" / "catalog_data.js").write_text(
            render_catalog_module(catalog, list(sound_definitions["sound_definitions"].keys())),
            encoding="utf-8",
        )

        # --- manifest / lang ---
        report("manifest を生成しています")
        for stage, name, is_bp, label in (
            (stage_bp, BP_NAME, True, "BP"),
            (stage_rp, RP_NAME, False, "RP"),
        ):
            template_manifest = json.loads(
                (template_root / name / "manifest.json").read_text(encoding="utf-8")
            )
            _write_json(stage / "manifest.json", patch_manifest(template_manifest, addon, version, is_bp))

            texts_dir = stage / "texts"
            if texts_dir.is_dir():
                for lang_file in texts_dir.glob("*.lang"):
                    lang_file.write_text(
                        patch_lang(lang_file.read_text(encoding="utf-8"), addon, version, label),
                        encoding="utf-8",
                    )

        # --- 梱包 ---
        report(".mcaddon にまとめています")
        staged_mcaddon = stage_root / "output.mcaddon"
        _zip_packs(stage_root, [BP_NAME, RP_NAME], staged_mcaddon)

        # --- 出力先へ（全工程が成功したときだけ・7-6） ---
        report("出力先へコピーしています")
        target = output_dir / f"{safe_filename(addon.name)}.mcaddon"
        temp_target = target.with_suffix(".mcaddon.part")
        try:
            shutil.copyfile(staged_mcaddon, temp_target)
            os.replace(temp_target, target)
        except OSError as err:
            Path(temp_target).unlink(missing_ok=True)
            raise GenerateError(
                f"出力先へのコピーに失敗しました: {target}\n({err})\n"
                "ディスクの空き容量と書き込み権限を確認してください。"
            ) from err

    finally:
        shutil.rmtree(stage_root, ignore_errors=True)

    # FR-6: ここまで来て初めてバージョンを確定させる。
    db.record_generation(addon.id, version)
    addon.version_major, addon.version_minor, addon.version_patch = version
    addon.generated = True

    return GenerateResult(
        mcaddon_path=target,
        version=version,
        included_songs=len(included),
        skipped_songs=addon.song_count() - len(included),
        warnings=warnings,
    )


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _zip_packs(stage_root: Path, pack_names: List[str], destination: Path) -> None:
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        for pack_name in pack_names:
            pack_root = stage_root / pack_name
            for file_path in sorted(pack_root.rglob("*")):
                if file_path.is_file():
                    archive.write(file_path, file_path.relative_to(stage_root).as_posix())
