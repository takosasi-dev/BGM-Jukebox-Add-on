# -*- coding: utf-8 -*-
"""歌詞（LRC）の読み書き。**UI から独立させてある。**

打ち込んだ歌詞は LRC の文字列そのままで DB に持ち（`Song.lyrics`）、
カタログへ出すときにだけ `[[秒, "行"], ...]` へ直す。生の文字列を残すのは、
打刻をやり直したり外部の .lrc と行き来したりするのが普通の作業だから。

**ここは「ゲーム内に出る文字」を扱う唯一のツール側モジュール。**
Minecraft のフォントは JIS ではないので、JIS X 0208 に入っている記号でも
実機では □ になる（`引き継ぎメモ.md` 4 章）。歌詞はそのままアクションバーに
出るため、通らない文字を `warnings_for` で必ず本人に見せること。
"""

from __future__ import annotations

import re
from typing import List, Tuple

#: 1 曲に持てる行数と、1 行の長さ。
#:
#: **`addon/BgmJukeboxBP/scripts/constants.js` の同名の定数と同じ値でなければならない。**
#: ツール側が 300 行まで出せてもアドオン側が 200 行で切れば、切られたことに
#: 気づけるのは実機だけになる。食い違いは
#: `tool/tests/test_intro_lyrics_data.py` が constants.js を読んで落とす。
MAX_LYRIC_LINES = 200
MAX_LYRIC_LENGTH = 60

#: `[mm:ss.xx]` / `[mm:ss]` / `[m:s.xxx]` の時刻タグ。
#: 分は 3 桁まで（長い曲で 100 分を越えることは無いが、弾く理由も無い）。
_TAG = re.compile(r"\[(\d{1,3}):([0-5]?\d(?:[.:]\d{1,3})?)\]")

#: 実機で出せる文字。**`tools/validate.cjs` の `GAME_TEXT_OK` と同じ集合。**
#: ASCII・ひらがな・カタカナ・漢字と、日本語で普通に使う句読点（、。々〆〇「」）だけ。
#: 片方だけ広げると「ツールは通したのに実機で □」になるので、必ず両方そろえる。
_GAME_TEXT_OK = re.compile(
    "[ -~、。々-〇「」"
    "ぁ-ゟ゠-ヿ一-鿿]"
)


def _line_tags(line: str) -> Tuple[List[float], str]:
    """1 行から先頭の時刻タグを全部剥がして (秒の一覧, 残りの文字) を返す。

    **1 行に時刻タグが複数付く書き方は LRC の仕様にある**（同じ歌詞が何度も
    出てくる曲で、行を書き写さずに済ませるため）。1 つしか読まないと
    2 度目以降が黙って消える。
    """
    times: List[float] = []
    rest = line
    while True:
        match = _TAG.match(rest)
        if match is None:
            break
        minutes = int(match.group(1))
        seconds = float(match.group(2).replace(":", "."))
        times.append(round(minutes * 60 + seconds, 3))
        rest = rest[match.end() :]
    return (times, rest.strip())


def parse_lrc(text: str) -> tuple:
    """LRC を `((秒, 行), ...)` にする。昇順。**例外は投げない。**

    時刻タグの無い行は読み飛ばす（理由は `warnings_for` が出す）。ここで
    落とすと、1 行打ち間違えただけで歌詞の画面が開かなくなる。

    **同じ時刻の行は後ろに書いたほうを残す。** 打ち直したときに前の行が
    生き残ると、実機で「直したのに古い歌詞が出る」になる。
    """
    found = {}
    for line in str(text or "").splitlines():
        times, body = _line_tags(line)
        for at in times:
            if at < 0:
                continue
            found[at] = body
    return tuple(sorted(found.items()))


def format_lrc(lines) -> str:
    """`((秒, 行), ...)` を LRC の文字列に戻す。`[mm:ss.xx]` 形式・昇順。

    書き出しは百分の 1 秒まで。打刻はマウスと耳でやるもので、
    それ以上の精度に意味が無いうえ、読み直したときに丸めで揺れる。
    """
    out = []
    for at, body in sorted((round(float(a), 2), str(b or "")) for a, b in (lines or ())):
        at = max(0.0, at)
        minutes = int(at // 60)
        seconds = at - minutes * 60
        out.append(f"[{minutes:02d}:{seconds:05.2f}]{body}")
    return "\n".join(out)


def catalog_lines(text: str) -> list:
    """カタログに書く形 `[[秒, "行"], ...]`。

    **上限で切る。** アドオン側（`catalog.js`）も同じ上限で切るので、
    ここで通しても実機に届かない。切ること自体は `warnings_for` が
    先に本人へ伝えている（黙って捨てているわけではない）。
    """
    return [
        [at, body[:MAX_LYRIC_LENGTH]]
        for at, body in parse_lrc(text)[:MAX_LYRIC_LINES]
    ]


def unsupported_chars(text: str) -> list:
    """実機で □ になる文字の一覧（出てきた順・重複なし）。"""
    bad = []
    for ch in str(text or ""):
        if not _GAME_TEXT_OK.match(ch) and ch not in bad:
            bad.append(ch)
    return bad


def warnings_for(text: str) -> list:
    """歌詞の警告（日本語の文のリスト）。空なら問題なし。

    一番の目的は **実機で □ になる文字を拾うこと**。矢印も記号も絵文字も
    Minecraft のフォントには無く、しかもツール側の画面では普通に見えるので、
    ここで言わないと実機に入れるまで気づけない。
    """
    notes: List[str] = []

    lines = str(text or "").splitlines()
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        times, _body = _line_tags(line)
        if not times:
            notes.append(f"{number} 行目に時刻がありません（この行は入りません）: {line.strip()}")

    entries = parse_lrc(text)
    if len(entries) > MAX_LYRIC_LINES:
        notes.append(
            f"歌詞が {len(entries)} 行あります。{MAX_LYRIC_LINES} 行までなので、"
            "後ろは入りません。"
        )
    for at, body in entries:
        if len(body) > MAX_LYRIC_LENGTH:
            notes.append(
                f"{at:.2f} 秒の行が {len(body)} 文字あります。"
                f"{MAX_LYRIC_LENGTH} 文字で切られます: {body[:MAX_LYRIC_LENGTH]}"
            )

    bad = unsupported_chars(" ".join(body for _at, body in entries))
    if bad:
        notes.append(
            "実機で □ になる文字が入っています: "
            + " ".join(bad)
            + "（ひらがな・カタカナ・漢字と ASCII だけが出せます）"
        )
    return notes
