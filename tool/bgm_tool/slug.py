# -*- coding: utf-8 -*-
"""内部 ID（スラッグ）の生成。

仕様書 6.2 のとおり、曲の id はファイル名または表示名をスラッグ化して自動生成し、
ユーザーには内部 ID を意識させない。日本語だけのタイトルは英数字が残らないので、
その場合は連番付きの汎用スラッグにフォールバックする。

FR-10 の「曲の id は初回登録時に確定し、以降の編集では変更しない」を守るため、
呼び出し側はここで得たスラッグを DB に保存し、表示名を変えても作り直さないこと。
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable

_INVALID = re.compile(r"[^a-z0-9]+")


def slugify(text: str) -> str:
    """英数字とアンダースコアだけの文字列にする。残るものが無ければ空文字。"""
    if not text:
        return ""
    # 全角英数字は半角に畳んでから落とす（「ＢＧＭ」→「bgm」）
    normalized = unicodedata.normalize("NFKC", text).lower()
    slug = _INVALID.sub("_", normalized).strip("_")
    return slug


def unique_slug(base: str, taken: Iterable[str], fallback: str = "song") -> str:
    """`taken` と衝突しないスラッグを返す。衝突時は _2, _3 … と連番を付ける。"""
    taken_set = set(taken)
    candidate = slugify(base) or fallback
    if candidate not in taken_set:
        return candidate
    index = 2
    while f"{candidate}_{index}" in taken_set:
        index += 1
    return f"{candidate}_{index}"


def song_slug(display_name: str, source_filename: str, taken: Iterable[str]) -> str:
    """曲のスラッグ。ファイル名を優先し、駄目なら表示名、最後は song にフォールバック。"""
    for source in (source_filename, display_name):
        candidate = slugify(source)
        if candidate:
            return unique_slug(candidate, taken)
    return unique_slug("song", taken)


def category_slug(name: str, taken: Iterable[str]) -> str:
    return unique_slug(slugify(name) or "category", taken, fallback="category")
