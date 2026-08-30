# -*- coding: utf-8 -*-
"""曲に付けるタグ（「戦闘」「静か」「ループ向き」など）と、その絞り込み。

**なぜ要るか。** 50 曲を超えると、一覧を上から眺めて目当ての曲を探すのが
現実的でなくなる。カテゴリは「アドオンの中でどう並ぶか」を決めるものなので
作業用の分類には使えない（カテゴリを作業で切り分けると、そのまま
ゲーム内のメニューが荒れる）。**ゲームに出ない軸**がもう 1 本要る。

**保存は 1 列にカンマ区切り。** 正規化した別表にすると、曲の読み書きのたびに
結合が要る。この規模（数十〜千曲）なら 1 列に入れて Python 側で絞るほうが速いし、
`_song_from_row` の 1 か所を読むだけで曲の全体像が分かる状態を保てる。

UI からは独立させてある（絞り込みの判定までがここの責務）。
"""

from __future__ import annotations

from typing import Iterable, List, Sequence, Tuple

#: タグ 1 つの長さの上限。長い文章はタグではなくメモなので、そこは別の道具の仕事。
MAX_TAG_LENGTH = 24

#: 1 曲に付けられるタグの数。増やしすぎると絞り込みの役に立たなくなる。
MAX_TAGS_PER_SONG = 12

#: 区切りとして扱う文字。カンマ（半角・全角）と読点。
#: **空白では区切らない** — 「静かな 夜」のような 1 語を割ってしまうため。
_SEPARATORS = (",", "、", "，")


def normalize(value: str) -> str:
    """タグ 1 つを保存してよい形にする。空になったら空文字を返す。

    区切り文字はタグの中に入れられない（入れると読み戻せなくなる）ので落とす。
    改行とタブも潰す（一覧に出すときに行が崩れる）。
    """
    if not isinstance(value, str):
        return ""
    cleaned = value
    for separator in _SEPARATORS:
        cleaned = cleaned.replace(separator, " ")
    cleaned = cleaned.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    # 連続する空白は 1 つに畳む（見た目が同じで一致しないタグを作らない）。
    cleaned = " ".join(cleaned.split())
    return cleaned[:MAX_TAG_LENGTH].strip()


def parse(text) -> Tuple[str, ...]:
    """DB の 1 列からタグの並びへ。壊れた値でも落ちない。

    **同じタグは 1 つに畳む。** 大文字小文字は区別しない（英字のタグで
    「Battle」と「battle」が別物になるのは理不尽）。畳むときは
    **先に出てきたほうの表記を残す**。
    """
    if not isinstance(text, str) or not text:
        return ()
    parts: List[str] = [text]
    for separator in _SEPARATORS:
        parts = [piece for chunk in parts for piece in chunk.split(separator)]

    seen = set()
    tags: List[str] = []
    for part in parts:
        tag = normalize(part)
        if not tag:
            continue
        key = tag.lower()
        if key in seen:
            continue
        seen.add(key)
        tags.append(tag)
        if len(tags) >= MAX_TAGS_PER_SONG:
            break
    return tuple(tags)


def dump(tags: Iterable[str]) -> str:
    """DB に入れる形。付いていなければ空文字（列を無駄に埋めない）。"""
    return ",".join(parse(",".join(str(tag) for tag in (tags or ()))))


def matches(song_tags: Sequence[str], wanted: Sequence[str], match_all: bool = True) -> bool:
    """絞り込みの判定。`wanted` が空なら常に True（絞っていない）。

    `match_all` が True なら**すべて**を持つ曲だけ、False なら
    **どれか 1 つでも**持つ曲を通す。
    """
    if not wanted:
        return True
    have = {str(tag).lower() for tag in (song_tags or ())}
    need = [str(tag).lower() for tag in wanted if str(tag).strip()]
    if not need:
        return True
    if match_all:
        return all(tag in have for tag in need)
    return any(tag in have for tag in need)


def collect(songs: Iterable) -> Tuple[Tuple[str, int], ...]:
    """使われているタグと、その曲数。**多い順、同数なら名前順。**

    絞り込みの候補として出すので、よく使うものが上に来るほうが早い。
    表記ゆれ（大文字小文字）は畳んで数え、**最初に見た表記**で返す。
    """
    counts = {}
    labels = {}
    for song in songs:
        for tag in getattr(song, "tags", ()) or ():
            key = str(tag).lower()
            counts[key] = counts.get(key, 0) + 1
            labels.setdefault(key, str(tag))
    ordered = sorted(counts.items(), key=lambda item: (-item[1], labels[item[0]]))
    return tuple((labels[key], count) for key, count in ordered)
