# -*- coding: utf-8 -*-
"""入力上限。アドオン本体側の仕様書 6-5 と同じ値でなければならない。

上限を超えた状態のまま生成処理を走らせてはいけない（禁止事項 8-3）ので、
追加操作の時点（FR-7）と生成の直前（builder）の両方でここを参照する。
"""

MAX_SONGS_PER_CATEGORY = 50
MAX_CATEGORIES = 20

#: 対応する入力音声フォーマット（FR-4）。
SUPPORTED_AUDIO_EXTENSIONS = (".mp3", ".wav", ".ogg", ".flac")


class LimitError(Exception):
    """上限を超える操作を拒否したときに送出する。"""


def check_can_add_category(current_count: int) -> None:
    if current_count >= MAX_CATEGORIES:
        raise LimitError(
            f"カテゴリは最大 {MAX_CATEGORIES} 件までです（現在 {current_count} 件）。"
        )


def check_can_add_song(current_count_in_category: int, category_name: str) -> None:
    if current_count_in_category >= MAX_SONGS_PER_CATEGORY:
        raise LimitError(
            f"カテゴリ「{category_name}」の曲は最大 {MAX_SONGS_PER_CATEGORY} 件までです"
            f"（現在 {current_count_in_category} 件）。"
        )
