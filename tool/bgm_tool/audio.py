# -*- coding: utf-8 -*-
"""ffmpeg / ffprobe による音声変換と長さの取得。

7-4 の決定どおり ffmpeg は exe に同梱する前提だが、開発中や同梱前でも動くよう
「同梱 → exe と同じフォルダ → tool/vendor/ffmpeg → PATH」の順に探す。
見つからない場合は明示的なエラーにする（無音でスキップしない・8-2）。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from .effects import Effects
from .equalizer import Equalizer
from .paths import bundled_ffmpeg_dirs

#: Windows でコンソールウィンドウを出さないためのフラグ。
_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class AudioError(Exception):
    """変換・解析に失敗したことを表す。メッセージはそのまま警告一覧に出す。"""


def _executable_name(base: str) -> str:
    return f"{base}.exe" if sys.platform == "win32" else base


def find_tool(base: str) -> Optional[Path]:
    name = _executable_name(base)
    for directory in bundled_ffmpeg_dirs():
        candidate = directory / name
        if candidate.is_file():
            return candidate
    found = shutil.which(base)
    return Path(found) if found else None


def ffmpeg_path() -> Path:
    path = find_tool("ffmpeg")
    if path is None:
        raise AudioError(
            "ffmpeg が見つかりません。tool/vendor/ffmpeg/ に ffmpeg.exe と ffprobe.exe を"
            " 置くか、PATH の通った場所にインストールしてください。"
        )
    return path


def ffprobe_path() -> Path:
    path = find_tool("ffprobe")
    if path is None:
        raise AudioError(
            "ffprobe が見つかりません。tool/vendor/ffmpeg/ に ffmpeg.exe と ffprobe.exe を"
            " 置くか、PATH の通った場所にインストールしてください。"
        )
    return path


def is_available() -> bool:
    return find_tool("ffmpeg") is not None and find_tool("ffprobe") is not None


def _run(args: list, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=_CREATE_NO_WINDOW,
        timeout=timeout,
    )


def _stderr_tail(result: subprocess.CompletedProcess, lines: int = 3) -> str:
    text = result.stderr.decode("utf-8", errors="replace").strip()
    return " / ".join(text.splitlines()[-lines:]) if text else "(詳細なし)"


def probe(path: Path) -> dict:
    """ffprobe の JSON をそのまま返す。読めないファイルは AudioError。"""
    result = _run(
        [
            str(ffprobe_path()),
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ]
    )
    if result.returncode != 0:
        raise AudioError(f"音声ファイルを読み取れません: {path.name} ({_stderr_tail(result)})")
    try:
        return json.loads(result.stdout.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as err:
        raise AudioError(f"ffprobe の出力を解釈できません: {path.name} ({err})") from err


def probe_duration(path: Path) -> float:
    """FR-5 手順 2: 曲の長さ（秒）を自動抽出する。"""
    info = probe(Path(path))
    audio_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    if not audio_streams:
        raise AudioError(f"音声ストリームがありません: {Path(path).name}")

    duration = info.get("format", {}).get("duration")
    if duration is None:
        duration = audio_streams[0].get("duration")
    try:
        seconds = float(duration)
    except (TypeError, ValueError):
        raise AudioError(f"再生時間を取得できません: {Path(path).name}") from None
    if seconds <= 0:
        raise AudioError(f"再生時間が 0 秒です: {Path(path).name}")
    # duration_seconds は 0 より大きい必要があるので、切り捨てず切り上げ側に丸める。
    return round(seconds, 3)


def channel_count(path: Path) -> int:
    """音声ストリームのチャンネル数。"""
    for stream in probe(Path(path)).get("streams", []):
        if stream.get("codec_type") == "audio":
            return int(stream.get("channels") or 0)
    raise AudioError(f"音声ストリームがありません: {Path(path).name}")


def is_bedrock_ready_ogg(path: Path) -> bool:
    """既に Bedrock がそのまま読める .ogg (Vorbis) かどうか。

    FR-5 手順 1 の「変換をスキップしてよい」条件。
    """
    path = Path(path)
    if path.suffix.lower() != ".ogg":
        return False
    try:
        info = probe(path)
    except AudioError:
        return False
    for stream in info.get("streams", []):
        if stream.get("codec_type") == "audio":
            return stream.get("codec_name") == "vorbis"
    return False


#: Vorbis の品質（ffmpeg の -q:a）。プロジェクトの保管ファイルはこの値で作る。
DEFAULT_QUALITY = 5

#: UI に出す選択肢。(キー, 表示名, -q:a, 目安のビットレート)
#:
#: 目安のビットレートはステレオ 44.1kHz での値。モノラル化（既定 ON）を掛けると
#: 実際はこれより下がる。
#:
#: **元の音源より高いビットレートで詰め直しても音質は上がらない**（失われた情報は
#: 戻らない）。128kbps の mp3 が素材なら 128kbps を選ぶのが無駄がない。
QUALITY_CHOICES = (
    ("high", "高音質（約192kbps）", 6, 192),
    ("standard", "標準（約160kbps）", 5, 160),
    ("medium", "中音質（約128kbps）", 4, 128),
    ("small", "軽量（約110kbps）", 3, 110),
)

QUALITY_BY_KEY = {key: q for key, _label, q, _kbps in QUALITY_CHOICES}

#: モノラル化したときの実測ビットレート（kbps）。
#:
#: **半分にはならない。** ステレオの Vorbis は左右の相関を使って詰めるので、
#: 片方を捨てても情報量はそこまで減らない。2026-08-12 に 60 秒の合成音源
#: （左右で別内容）で実測した値:
#:
#: ```
#: q=3 ステレオ 116kbps → モノラル 71kbps （0.61）
#: q=4 ステレオ 129kbps → モノラル 79kbps （0.61）
#: q=5 ステレオ 168kbps → モノラル 86kbps （0.51）
#: q=6 ステレオ 204kbps → モノラル 99kbps （0.49）
#: ```
#:
#: 合成音源での 1 回の測定なので、**目安以上のものではない**（サイズの見積りに
#: しか使っていない）。実際の曲では素材次第で上下する。
MONO_KBPS_BY_KEY = {"high": 100, "standard": 86, "medium": 80, "small": 72}


def quality_kbps(key: str, mono: bool = False) -> int:
    """その音質設定でのおおよそのビットレート（kbps）。サイズの見積りに使う。"""
    if mono:
        return MONO_KBPS_BY_KEY.get(key, MONO_KBPS_BY_KEY["standard"])
    rates = {name: kbps for name, _label, _q, kbps in QUALITY_CHOICES}
    return rates.get(key, rates["standard"])


@dataclass(frozen=True)
class AudioOptions:
    """変換時に音そのものへ加える加工。

    どれも既定値のままなら加工なしと見なされ、変換をスキップできる（FR-5 手順 1）。
    """

    #: 曲ごとの音量（0.0〜1.0）。1.0 以外なら .ogg 側に焼き込む。
    #:
    #: `/playsound` の音量引数は「音量」と「聞こえる距離」の両方を決めるため、
    #: 0.8 を渡すと到達半径も 16 → 12.8 ブロックに縮んでしまう。仕様書の
    #: 「半径16ブロック固定」(6-1) と「volume をそのまま渡す」(AC-11) は
    #: 素直に実装すると両立しない。音量を音声側に持たせてコマンドには常に 1.0 を
    #: 渡すことで、半径を固定したまま曲ごとの音量差を表現できる。
    volume: float = 1.0

    #: EBU R128 のラウドネス正規化。曲ごとの音量差をそろえる。
    #: 仕様書 6-6 が「制作側で一度正規化すれば解決する」と書いている、その手段。
    normalize_loudness: bool = False

    #: モノラル化。Bedrock はステレオ音源に定位を付けないので、
    #: ジュークボックス型で方向感が欲しい場合に使う。ファイルサイズも半分になる。
    mono: bool = False

    #: Vorbis の品質（-q:a）。大きいほど高音質でサイズも増える。
    #: マルチプレイではリソースパックを全員がダウンロードし終えるまで音が鳴らないので、
    #: 配る相手が多い・回線が細い場合はここを下げてパックを軽くする。
    quality: int = DEFAULT_QUALITY

    #: 前後の無音を切る。ループ再生の繋ぎ目に無音が挟まるのを防ぐ。
    #:
    #: **これだけは曲の長さを変える。** アドオン側は duration_seconds を基準に
    #: 鳴らし直すので、切ったあとの長さを測り直してカタログへ書く必要がある
    #: （builder が生成時に測り直している）。
    #:
    #: 曲ごとに区間（start / end）が指定されている場合、builder はこちらを OFF にする。
    #: 両方掛けると、自分で決めた開始位置よりさらに無音判定で削られることになり、
    #: 「なぜそこが消えたのか」を説明できなくなる。
    trim_silence: bool = False

    #: 使う区間の開始位置（秒）。音源エディタが決める。
    start: float = 0.0

    #: 使う区間の終了位置（秒）。**None は「最後まで」**。
    #: 0 と混同してはいけない（0 だと「長さ 0」になってしまう）。
    end: Optional[float] = None

    #: フェードイン / フェードアウトの長さ（秒）。区間を切り出したあとの音に掛ける。
    fade_in: float = 0.0
    fade_out: float = 0.0

    #: 曲ごとのイコライザ。掛けるものが無ければ None と同じ扱い。
    equalizer: Optional[Equalizer] = None

    #: 曲ごとのエフェクト（残響・音圧・速さ・高さ）。掛けるものが無ければ None と同じ。
    effects: Optional[Effects] = None

    #: 途中から取り除く区間 `((開始, 終了), ...)`。残りは繋ぎ合わせる。
    #:
    #: 「区間は 1 つだけ」から踏み込んだ唯一の点。間奏を落とす・繰り返しを削るなど、
    #: 前後を切るだけでは届かない編集のために要る。
    cuts: tuple = ()

    def is_noop(self) -> bool:
        return (
            abs(self.volume - 1.0) < 1e-6
            and not self.normalize_loudness
            and not self.mono
            and not self.trim_silence
            and self.quality == DEFAULT_QUALITY
            and not self.has_edits()
            and not self.has_equalizer()
            and not self.has_effects()
        )

    def has_equalizer(self) -> bool:
        return self.equalizer is not None and self.equalizer.is_active()

    def has_effects(self) -> bool:
        return self.effects is not None and self.effects.is_active()

    def has_edits(self) -> bool:
        """音源エディタで付けた区間・フェード・カットがあるか。"""
        return (
            self.start > 1e-6
            or self.end is not None
            or self.fade_in > 1e-6
            or self.fade_out > 1e-6
            or bool(self.cuts)
        )

    def kept_segments(self, source_duration: Optional[float] = None) -> list:
        """カットを除いて実際に残る区間 `[(開始, 長さ), ...]`。

        カットが無ければ区間そのもの 1 つ。重なったカットは 1 つにまとめる
        （重なりを別々に扱うと同じところを二度削って区間が消える）。
        """
        end = self.end if self.end is not None else source_duration
        if end is None:
            # 終わりが分からない＝カットの外側を測れない。切らずに全部返す。
            return [(float(self.start), None)]
        begin = float(self.start)
        end = float(end)
        if end <= begin:
            return []

        # 範囲内へ丸めてから、重なりをまとめる。
        ranges = []
        for cut_start, cut_end in self.cuts:
            low = max(begin, min(float(cut_start), end))
            high = max(begin, min(float(cut_end), end))
            if high - low > 1e-6:
                ranges.append((low, high))
        ranges.sort()
        merged = []
        for low, high in ranges:
            if merged and low <= merged[-1][1] + 1e-6:
                merged[-1] = (merged[-1][0], max(merged[-1][1], high))
            else:
                merged.append((low, high))

        segments = []
        cursor = begin
        for low, high in merged:
            if low - cursor > 1e-6:
                segments.append((cursor, low - cursor))
            cursor = max(cursor, high)
        if end - cursor > 1e-6:
            segments.append((cursor, end - cursor))
        return segments

    def changes_duration(self) -> bool:
        """長さが変わりうる加工かどうか（変わるなら測り直しが要る）。

        区間の指定は当然 長さを変える。ここに足し忘れると、カタログの
        `duration_seconds` が切る前の値のまま残り、アドオン側のループが実尺とずれて
        「繋ぎ目に無音が入る / 曲が重なる」という形で表面化する。
        """
        return (
            self.trim_silence
            or self.start > 1e-6
            or self.end is not None
            or bool(self.cuts)
            # 速さを変えれば当然長さが変わる。残響は尾を引くぶんだけ伸びる。
            # どちらも測り直さないと、カタログの長さが実尺とずれて
            # ループの繋ぎ目に無音が入る。
            or (self.effects is not None and self.effects.is_active())
        )

    def effective_duration(self, source_duration: Optional[float]) -> Optional[float]:
        """区間を切り出し、カットを除いたあとの長さ。分からなければ None。

        フェードアウトの開始位置を決めるのに要る。

        **速さを変えたぶんも掛ける。** フェードは時間軸のフィルタ（速さ・高さ）の
        **あと**に掛かるので、元の長さで位置を決めると掛かる場所がずれる
        （1.5 倍速の曲で、フェードアウトが終わりの 1.5 倍手前から始まる）。
        残響の尾は足さない — フェードは尾に掛けたいものではない。
        """
        end = self.end if self.end is not None else source_duration
        if end is None:
            return None
        if not self.cuts:
            length = max(0.0, float(end) - float(self.start))
        else:
            length = sum(length for _start, length in self.kept_segments(source_duration))
        if self.effects is not None:
            length *= self.effects.duration_scale()
        return length

    def _pre_board_filters(
        self, source_channels: int = 2, source_duration: Optional[float] = None
    ) -> List[str]:
        """エフェクトの板より前に掛けるもの（時間軸・フェード・モノラル化・無音カット・EQ）。

        1. `atempo` 等 … **時間軸を変えるので一番先**。あとに置くと、フェードを
                         掛けた位置まで一緒に伸び縮みする
        2. `afade`     … 切り出したあとの長さを基準に掛けたいので、時間軸の次
        3. `pan`       … 以降の測定が「実際に出る音」になるように
        4. `equalizer` … **板より前**。EQ は音量そのものを動かすので、
                         後に置くと「そろえたはずの音量」が EQ でずれる

        モノラル化のミックス係数を明示するのは、`-ac 1` 任せのダウンミックスが
        実装依存の係数を掛けるため（実測でステレオ素材が約 3dB 大きくなった）。
        """
        filters = []
        if self.effects is not None:
            filters.extend(self.effects.time_filters())
        if self.fade_in > 1e-6:
            filters.append(f"afade=t=in:st=0:d={self.fade_in:.3f}")
        if self.fade_out > 1e-6:
            duration = self.effective_duration(source_duration)
            # 長さが分からないとフェードアウトの開始位置を決められない。
            # 黙って落とすと「掛けたはずのフェードが無い」になるので、
            # 呼び出し側（convert_to_ogg）が必ず長さを渡すようにしてある。
            if duration is not None and duration > self.fade_out:
                start_at = duration - self.fade_out
                filters.append(f"afade=t=out:st={start_at:.3f}:d={self.fade_out:.3f}")
            elif duration is not None:
                # フェードが曲より長い場合は全体を掛けきる。
                filters.append(f"afade=t=out:st=0.000:d={max(duration, 0.001):.3f}")
        if self.mono and source_channels >= 2:
            filters.append("pan=mono|c0=0.5*c0+0.5*c1")
        if self.trim_silence:
            # 先頭の無音を落とし、いったん反転して末尾ぶんも同じ手で落として戻す。
            # silenceremove は「先頭」しか扱えないので、末尾は areverse で挟む。
            # 正規化より前に置くのは、無音を含んだまま測ると値がぶれるため。
            filters.append("silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0")
            filters.append("areverse")
            filters.append("silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0")
            filters.append("areverse")
        if self.has_equalizer():
            filters.extend(self.equalizer.filters())
        return filters

    def _post_board_filters(self) -> List[str]:
        """エフェクトの板より後に掛けるもの（正規化・音量）。

        5. `loudnorm`  … 無音やフェードを含んだまま測ると値がぶれる
        6. `volume`    … 最後に掛ける
        """
        filters = []
        if self.normalize_loudness:
            # loudnorm の既定値（I=-24 LUFS）は放送向けで BGM には静かすぎるので、
            # 音楽配信で一般的な -16 LUFS に寄せる。
            filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
        if abs(self.volume - 1.0) >= 1e-6:
            filters.append(f"volume={self.volume:.4f}")
        return filters

    def filter_chain(
        self, source_channels: int = 2, source_duration: Optional[float] = None
    ) -> str:
        """ffmpeg の -filter:a に渡す文字列。加工なしなら空文字。

        並び順は板の前後に分かれている（`_pre_board_filters` / `_post_board_filters`）。
        板（`effects.sound_filters()`）は**並列があっても構わずすべて繋げた近似**。
        実際に鳴らす経路（`_encode`）は並列があれば `board_graph()` で正確に組む。

        区間の切り出しそのものはここではなく入力側の `-ss` / `-t` で行う
        （`atrim` + `asetpts` より速く、書くことも減る）。
        """
        filters = self._pre_board_filters(source_channels, source_duration)
        if self.effects is not None:
            filters += self.effects.sound_filters()
        filters += self._post_board_filters()
        return ",".join(filters)


DEFAULT_OPTIONS = AudioOptions()


#: 書き出せる形式。**Bedrock へ入れるのは .ogg だけ**（`is_bedrock_ready_ogg`）で、
#: ここは「編集した音を外へ出す」ための一覧。同梱の LGPL ビルドで動くものに限る
#: （.mp3 は入っていない場合があるので出さない）。
EXPORT_FORMATS = {
    ".ogg": (["-c:a", "libvorbis"], "Ogg Vorbis（パックに入るのと同じ形式）"),
    ".wav": (["-c:a", "pcm_s16le"], "WAV（無圧縮。他のソフトへ渡すとき）"),
    ".flac": (["-c:a", "flac"], "FLAC（可逆圧縮）"),
}


def convert_to_ogg(
    source: Path, destination: Path, options: "AudioOptions" = DEFAULT_OPTIONS
) -> None:
    """FR-5 手順 1: .ogg (Vorbis) に変換する。

    加工が要らず、既に Vorbis の .ogg ならコピーで済ませる
    （再エンコードは音質を落とすだけなので）。
    """
    source = Path(source)
    if options.is_noop() and source.is_file() and is_bedrock_ready_ogg(source):
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        return
    _encode(source, destination, options, ["-c:a", "libvorbis", "-q:a", str(options.quality)])


def export_audio(
    source: Path, destination: Path, options: "AudioOptions" = DEFAULT_OPTIONS
) -> None:
    """編集した音を**好きな場所・好きな形式**で書き出す。

    形式は拡張子で決める（`EXPORT_FORMATS`）。パックに入れるのと同じ加工を
    同じ順序で掛けるので、**.ogg で出せばパックの中身と同じ音**になる。

    **`convert_to_ogg` のコピー扱い（加工なしならそのまま複製）は通さない。**
    書き出しは「指定した形式で欲しい」という指示なので、
    元が .ogg だからといって .wav の名前で .ogg を置くわけにはいかない。
    """
    destination = Path(destination)
    suffix = destination.suffix.lower()
    if suffix not in EXPORT_FORMATS:
        known = " / ".join(sorted(EXPORT_FORMATS))
        raise AudioError(f"書き出せない形式です: {suffix or '(拡張子なし)'}（{known}）")
    codec_args = list(EXPORT_FORMATS[suffix][0])
    if suffix == ".ogg":
        codec_args += ["-q:a", str(options.quality)]
    _encode(source, destination, options, codec_args)


def _encode(
    source: Path, destination: Path, options: "AudioOptions", codec_args: list
) -> None:
    """区間を切り出し、フィルタを掛けて 1 本のファイルにする。

    `convert_to_ogg`（パック用）と `export_audio`（書き出し）で**同じ経路を通す**。
    分けて書いていると、片方にだけ入れた加工が生成に乗らない、という形で
    「聴いた音と配る音が違う」が起きる。
    """
    source = Path(source)
    destination = Path(destination)
    if not source.is_file():
        raise AudioError(f"音声ファイルが見つかりません: {source}")

    destination.parent.mkdir(parents=True, exist_ok=True)

    source_channels = 2
    if options.mono:
        try:
            source_channels = channel_count(source)
        except AudioError:
            source_channels = 2

    # フェードアウトは「切り出したあとの長さ」を基準に位置を決めるので、
    # 終了位置が指定されていない場合だけ元の長さを測りに行く。
    # カットがある場合は、残る区間を決めるのにも元の長さが要る。
    source_duration = None
    if options.end is None and (options.fade_out > 1e-6 or options.cuts):
        try:
            source_duration = probe_duration(source)
        except AudioError:
            source_duration = None

    command = [str(ffmpeg_path()), "-hide_banner", "-loglevel", "error", "-y"]
    segments = options.kept_segments(source_duration) if options.cuts else None
    has_cuts = segments is not None and len(segments) != 1
    # 並列の板（asplit + amix）は 1 本の -filter:a 文字列では表せないので、
    # カットが無くても filter_complex 経路を使う。
    has_parallel_board = options.effects is not None and options.effects.has_parallel_board()

    if has_cuts or has_parallel_board:
        command += ["-i", str(source), "-vn", "-map_metadata", "-1"]
        if segments is not None and not segments:
            raise AudioError(f"カットで区間が残りません: {source.name}")

        parts: List[str] = []
        pin = "0:a"
        if has_cuts:
            # **カットがある場合は入力側で切れない**（残る区間が飛び飛びになるため）。
            # `asplit` で同じ入力を分岐させ、区間ごとに `atrim` して `concat` で繋ぐ。
            # `asetpts` で各断片の時刻を 0 から振り直さないと、繋いだ先に
            # 元の時刻ぶんの隙間が空く。
            parts.append(
                f"[0:a]asplit={len(segments)}" + "".join(f"[c{i}]" for i in range(len(segments)))
            )
            for index, (begin, length) in enumerate(segments):
                parts.append(
                    f"[c{index}]atrim=start={begin:.4f}:end={begin + length:.4f},"
                    f"asetpts=N/SR/TB[p{index}]"
                )
            parts.append(
                "".join(f"[p{i}]" for i in range(len(segments)))
                + f"concat=n={len(segments)}:v=0:a=1[cut]"
            )
            pin = "cut"

        # 板の前後（時間軸・フェード・EQ／正規化・音量）は普通の直列なので、
        # そのままラベルを繋いで1段ずつ足す。板だけ `board_graph` に任せる
        # （並列があればここだけ asplit/amix の枝分かれになる）。
        pre = options._pre_board_filters(source_channels, source_duration)
        if pre:
            parts.append(f"[{pin}]{','.join(pre)}[pre]")
            pin = "pre"
        if options.effects is not None:
            board_parts, pin = options.effects.board_graph(pin)
            parts.extend(board_parts)
        post = options._post_board_filters()
        if post:
            parts.append(f"[{pin}]{','.join(post)}[out]")
            pin = "out"
        # ここまで来る条件（has_cuts か has_parallel_board）は、どちらも必ず
        # 途中で何か1段は積むので、pin が "0:a"（未加工の入力）のまま
        # -map に渡ることはない。

        command += ["-filter_complex", ";".join(parts), "-map", f"[{pin}]"]
    else:
        # 区間の切り出しは入力側で行う。`-ss` を `-i` の前に置くと目的の位置まで
        # 読み飛ばしてくれるので、長い曲の後ろのほうを切り出すときに速い。
        begin = segments[0][0] if segments else options.start
        length = segments[0][1] if segments else None
        if begin > 1e-6:
            command += ["-ss", f"{begin:.3f}"]
        command += ["-i", str(source)]
        if length is not None:
            command += ["-t", f"{length:.3f}"]
        elif options.end is not None:
            # 終了位置の指定が無ければ `-t` は付けない（最後まで出す）。
            span = max(0.0, float(options.end) - float(options.start))
            if span > 0:
                command += ["-t", f"{span:.3f}"]
        command += ["-vn", "-map_metadata", "-1"]

        chain = options.filter_chain(source_channels, source_duration)
        if chain:
            command += ["-filter:a", chain]
    if options.mono:
        # pan は先頭2チャンネルしか見ないので、3ch 以上の素材への保険として残す。
        command += ["-ac", "1"]
    command += list(codec_args) + [str(destination)]

    result = _run(command)
    if result.returncode != 0 or not destination.is_file():
        destination.unlink(missing_ok=True)
        raise AudioError(f"変換に失敗しました: {source.name} ({_stderr_tail(result)})")


#: 無音とみなす音量の閾値（dB）と、その長さの下限（秒）。
#: 画面から変えられるようにしてあるので、ここは既定値。
DEFAULT_SILENCE_NOISE_DB = -50.0
DEFAULT_SILENCE_MIN_SECONDS = 0.3


def detect_silence(
    path: Path,
    noise_db: float = DEFAULT_SILENCE_NOISE_DB,
    min_seconds: float = DEFAULT_SILENCE_MIN_SECONDS,
) -> list:
    """無音区間の一覧 [(開始秒, 終了秒), ...] を返す。

    `silencedetect` は結果を stderr にログとして出すだけで、フィルタとしては
    音を素通しする。なので出力は捨てて（`-f null -`）ログだけ読む。

    末尾の無音は `silence_end` が出ないまま終わることがある（曲の終わりで
    切れるため）。その場合は「最後まで無音」として扱う。
    """
    path = Path(path)
    result = _run(
        [
            str(ffmpeg_path()),
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-af",
            f"silencedetect=noise={noise_db}dB:d={min_seconds}",
            "-f",
            "null",
            "-",
        ]
    )
    text = result.stderr.decode("utf-8", errors="replace")
    if result.returncode != 0 and "silence_start" not in text:
        raise AudioError(f"無音を検出できません: {path.name} ({_stderr_tail(result)})")

    ranges = []
    pending = None
    for line in text.splitlines():
        if "silence_start:" in line:
            try:
                pending = float(line.split("silence_start:", 1)[1].split("|")[0].strip())
            except ValueError:
                pending = None
        elif "silence_end:" in line and pending is not None:
            try:
                end = float(line.split("silence_end:", 1)[1].split("|")[0].strip())
            except ValueError:
                pending = None
                continue
            ranges.append((pending, end))
            pending = None
    if pending is not None:
        try:
            ranges.append((pending, probe_duration(path)))
        except AudioError:
            pass
    return ranges


def measure_loudness(path: Path) -> float:
    """統合ラウドネス（LUFS）を測る。

    `loudnorm` の 1 パス目の解析結果（`input_i`）をそのまま読む。
    実際に正規化を掛けるときと同じ物差しなので、「正規化したらどこへ行くか」が
    そのまま読める（目標は -16 LUFS）。

    **曲の頭から終わりまで復号する**ので、1 曲あたり数秒かかる。
    まとめて測るときは進捗を出すこと。
    """
    path = Path(path)
    result = _run(
        [
            str(ffmpeg_path()),
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-af",
            "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ]
    )
    text = result.stderr.decode("utf-8", errors="replace")

    # JSON はログの最後にまとめて出る。前後にログが混ざるので括弧で切り出す。
    start = text.rfind("{")
    finish = text.rfind("}")
    if start < 0 or finish < start:
        raise AudioError(f"音量を測れません: {path.name} ({_stderr_tail(result)})")
    try:
        measured = json.loads(text[start : finish + 1])
        value = float(measured["input_i"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as err:
        raise AudioError(f"音量の測定結果を読めません: {path.name} ({err})") from err

    # 完全な無音は -inf（実際は -70 以下）になる。数値として扱えないので弾く。
    if value < -70:
        raise AudioError(f"無音に近すぎて測れません: {path.name}")
    return round(value, 2)


def suggest_trim_range(
    path: Path,
    duration: Optional[float] = None,
    noise_db: float = DEFAULT_SILENCE_NOISE_DB,
    min_seconds: float = DEFAULT_SILENCE_MIN_SECONDS,
) -> tuple:
    """先頭と末尾の無音だけを落とした (開始秒, 終了秒) を返す。

    **曲の途中の無音は触らない。** 曲間の「タメ」まで詰めてしまうと、
    自分で決めたつもりのない場所が変わって驚くことになる。
    """
    if duration is None:
        duration = probe_duration(path)
    ranges = detect_silence(path, noise_db, min_seconds)

    start = 0.0
    end = float(duration)
    for begin, finish in ranges:
        if begin <= 0.01 and finish > start:
            start = min(finish, end)
    for begin, finish in ranges:
        if finish >= duration - 0.01 and begin < end:
            end = max(begin, start)
    if end - start < 0.1:
        # 全体が無音判定になった場合は諦めて元のままにする。
        return (0.0, float(duration))
    return (round(start, 3), round(end, 3))
