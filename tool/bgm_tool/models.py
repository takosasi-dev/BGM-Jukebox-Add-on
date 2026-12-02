# -*- coding: utf-8 -*-
"""DB の行を持ち回るためのデータクラス。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from .effects import Effects
from .equalizer import Equalizer


@dataclass
class Song:
    id: Optional[int]
    category_id: int
    display_name: str
    source_file_path: str
    slug: str
    sound_event_id: str
    duration_seconds: float
    loop: bool
    volume: float
    sort_order: int

    # --- 音源エディタが決める編集内容（非破壊。生成のたびに掛け直す） ---
    #: 使う区間の開始位置（秒）。
    edit_start: float = 0.0
    #: 使う区間の終了位置（秒）。**None は「最後まで」**（0 とは別物）。
    edit_end: Optional[float] = None
    #: フェードイン / フェードアウトの長さ（秒）。
    fade_in: float = 0.0
    fade_out: float = 0.0

    # --- 元ファイルの取り込み直し（リロード）の判定材料 ---
    #: 取り込んだ時点の元ファイルの更新時刻とサイズ。
    #: 外で差し替えられたかどうかは、この 2 つと今の値を比べて判断する。
    source_mtime: Optional[float] = None
    source_size: Optional[int] = None

    # --- 差分再生成のためのキャッシュ管理 ---
    #: 加工済み .ogg を作ったときの条件のハッシュ。今の条件と一致すれば作り直さない。
    build_key: str = ""
    #: そのとき測った加工後の長さ（秒）。カタログの duration_seconds に使う。
    build_duration: Optional[float] = None

    #: 統合ラウドネス（LUFS）と、測ったときの保管ファイルの姿。
    #: 測るのに曲を丸ごと復号するので、変わっていなければ測り直さない。
    loudness_lufs: Optional[float] = None
    loudness_key: str = ""

    #: イコライザ。区間やフェードと同じく非破壊で、生成のたびに掛け直す。
    equalizer: Equalizer = field(default_factory=Equalizer)

    #: エフェクト（残響・音圧・速さ・高さ）。これも非破壊で掛け直す。
    effects: Effects = field(default_factory=Effects)

    #: 途中から取り除く区間 `((開始, 終了), ...)`。残りは繋ぎ合わせる。
    cuts: tuple = ()

    #: 絞り込み用のタグ（「戦闘」「静か」など）。並びは登録順。
    tags: tuple = ()

    #: イントロの終わり（秒）。**None はイントロ無し。**
    #:
    #: 区間の意味は「イントロ = `[edit_start, intro_end)`、
    #: 本体 = `[intro_end, edit_end)`」。**ここも非破壊**で、生成のたびに
    #: 同じ素材から .ogg を 2 本切り出す（イントロを 1 回鳴らしたあと
    #: 本体をループさせるのはアドオン側の仕事）。
    intro_end: Optional[float] = None

    #: 打ち込んだ歌詞（LRC の文字列そのまま）。カタログへ出すときだけ
    #: `lyrics.catalog_lines` で秒と行に直す。生のまま持つのは、打刻の
    #: やり直しや外部の .lrc との行き来が普通の作業だから。
    lyrics: str = ""

    def has_edits(self) -> bool:
        """音源エディタで区間やフェードを付けてあるか。

        **イコライザは含めない。** ここは「曲の長さを変えうる編集」の判定にも
        使っていて（全体の無音カットを掛けるかの分岐）、EQ は長さを変えないため。
        一覧の印には `has_any_edit()` を使う。
        """
        return (
            self.edit_start > 1e-6
            or self.edit_end is not None
            or self.fade_in > 1e-6
            or self.fade_out > 1e-6
            or bool(self.cuts)
        )

    def has_intro(self) -> bool:
        """イントロが使える形で入っているか。**妥当性の判定もここに含める。**

        妥当なのは `edit_start < intro_end < (edit_end もしくは duration_seconds)`
        のときだけ。外れていたら **False**（イントロ無し）に倒す。
        **例外にはしない** — 元ファイルを短いものへ差し替えると区間の外に
        出うるし、そこでプロジェクトが開けなくなるのは割に合わない。
        外れていることは生成時に警告で伝える（`builder._build_song_audio`）。
        """
        if self.intro_end is None:
            return False
        end = self.edit_end if self.edit_end is not None else self.duration_seconds
        try:
            intro_end = float(self.intro_end)
            limit = float(end)
        except (TypeError, ValueError):
            return False
        return float(self.edit_start or 0.0) + 1e-6 < intro_end < limit - 1e-6

    def has_equalizer(self) -> bool:
        return self.equalizer is not None and self.equalizer.is_active()

    def has_effects(self) -> bool:
        return self.effects is not None and self.effects.is_active()

    def has_any_edit(self) -> bool:
        """音源エディタで何かしら触ってあるか（一覧の印に使う）。"""
        return self.has_edits() or self.has_equalizer() or self.has_effects()

    def edited_duration(self) -> float:
        """編集後の長さ（秒）の見込み。実尺は生成時に測り直す。

        **速さを変えていればそのぶんを掛ける。** フェードの長さの検査にも使うので、
        ここが元の長さのままだと「1.5 倍速にした 2 分の曲」に 2 分のフェードを
        入れられてしまう（実際に掛かるのは 80 秒の音）。
        """
        end = self.edit_end if self.edit_end is not None else self.duration_seconds
        length = max(0.0, float(end) - float(self.edit_start))
        # カットしたぶんを引く（重なりは考えない。見込みなので十分）。
        for begin, finish in self.cuts:
            low = max(float(self.edit_start), float(begin))
            high = min(float(end), float(finish))
            length -= max(0.0, high - low)
        if self.effects is not None:
            length *= self.effects.duration_scale()
        return max(0.0, length)


@dataclass
class Category:
    id: Optional[int]
    addon_id: int
    name: str
    slug: str
    sort_order: int
    songs: List[Song] = field(default_factory=list)


@dataclass
class Addon:
    id: Optional[int]
    name: str
    slug: str
    bp_header_uuid: str
    bp_module_uuid: str
    bp_script_uuid: str
    rp_header_uuid: str
    rp_module_uuid: str
    version_major: int
    version_minor: int
    version_patch: int
    generated: bool
    created_at: str
    updated_at: str
    #: プロジェクト全体にかかる音声加工（6-6 のラウドネス正規化と、定位のためのモノラル化）
    normalize_loudness: bool = False
    #: 既定 ON。ステレオのままだとジュークボックス型の距離減衰が効かない。
    mono: bool = True
    #: 次の生成でどこを上げるか（patch / minor / major）
    pending_bump: str = "patch"
    #: 音質（high / standard / small）。パックのサイズに直結する。
    audio_quality: str = "standard"
    #: 前後の無音を切る。曲の長さが変わるので、生成時に測り直してカタログへ書く。
    trim_silence: bool = False
    #: ゲーム内の音量の刻み（fine=1% / normal=5% / coarse=10%）。
    #: 細かくするほど sound_definitions.json の項目数が増える。
    volume_step: str = "fine"
    categories: List[Category] = field(default_factory=list)

    @property
    def version(self) -> tuple:
        return (self.version_major, self.version_minor, self.version_patch)

    @property
    def version_text(self) -> str:
        return f"{self.version_major}.{self.version_minor}.{self.version_patch}"

    def next_version(self) -> tuple:
        """次に出力する .mcaddon のバージョン。

        7-2 のとおり既定は patch の自動 +1。`pending_bump` で minor / major も選べる。
        一度も生成していないうちは 1.0.0 のまま出す（patch の場合）。
        """
        if self.pending_bump == "major":
            return (self.version_major + 1, 0, 0)
        if self.pending_bump == "minor":
            return (self.version_major, self.version_minor + 1, 0)
        if not self.generated:
            return self.version
        return (self.version_major, self.version_minor, self.version_patch + 1)

    def song_count(self) -> int:
        return sum(len(c.songs) for c in self.categories)
