# -*- coding: utf-8 -*-
"""画面（モニタ）の広さを測る。**複数のモニタをまたぐ前提で測る。**

**なぜ要るか。** Tk の `winfo_screenwidth()` は Windows では**主モニタの幅**しか
返さない。窓の位置を覚えて開き直す処理は「覚えた位置が画面の外なら既定へ戻す」と
判断しているので、そのままだと**副モニタへ持っていった窓が必ず主モニタへ戻る**
（実際そう報告された）。

実測（このマシン、モニタ 3 枚）:

    Tk winfo_screenwidth   : 1920 x 1080   ← 主モニタだけ
    Tk winfo_vrootwidth    : 5120 x 1080   ← 広さは合うが左端が分からない
    SM_XVIRTUALSCREEN..    : -1280, 0, 5120, 1080

**左端が負になりうる**のが肝。主モニタの左に置いたモニタは x が負になるので、
「0 以上か」で判断すると、そこへ置いた窓も外れていると見なされる。

Windows 以外（テストの都合で Linux でも動かす）は Tk の値に落とす。
"""

from __future__ import annotations

import ctypes
from typing import Tuple

#: GetSystemMetrics の番号（仮想画面 = 全モニタを囲む長方形）。
_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79


def _windows_bounds():
    """(左, 上, 幅, 高さ)。Windows でなければ None。"""
    try:
        metrics = ctypes.windll.user32.GetSystemMetrics
    except (AttributeError, OSError):  # pragma: no cover - Windows 以外
        return None
    try:
        left = int(metrics(_SM_XVIRTUALSCREEN))
        top = int(metrics(_SM_YVIRTUALSCREEN))
        width = int(metrics(_SM_CXVIRTUALSCREEN))
        height = int(metrics(_SM_CYVIRTUALSCREEN))
    except OSError:  # pragma: no cover - 呼べない環境
        return None
    if width <= 0 or height <= 0:  # pragma: no cover - 取れないとき
        return None
    return (left, top, width, height)


def virtual_bounds(widget) -> Tuple[int, int, int, int]:
    """全モニタを囲む長方形 `(左, 上, 右, 下)`。

    `widget` は Tk の値に落ちたときだけ使う。渡せないときは主モニタだけの
    大きさになる（それでも「必ず主モニタへ戻す」よりはましな挙動になる）。
    """
    bounds = _windows_bounds()
    if bounds is not None:
        left, top, width, height = bounds
        return (left, top, left + width, top + height)

    try:  # pragma: no cover - Windows ではここへ来ない
        width = int(widget.winfo_vrootwidth() or widget.winfo_screenwidth())
        height = int(widget.winfo_vrootheight() or widget.winfo_screenheight())
        left = int(widget.winfo_vrootx() or 0)
        top = int(widget.winfo_vrooty() or 0)
    except Exception:  # noqa: BLE001 - 測れなくても窓は出す
        return (0, 0, 1920, 1080)
    return (left, top, left + width, top + height)


def is_visible_at(widget, x: int, y: int, margin: int = 100) -> bool:
    """左上が `(x, y)` の窓を、掴める場所に出せるか。

    **「完全に中に入るか」では見ない。** 窓の右端や下端がモニタからはみ出す
    置き方はごく普通にする（画面の右端に寄せる、など）。見たいのは
    **タイトルバーを掴めるか**なので、左上が仮想画面の中にあり、右と下に
    `margin` ぶんの余地があるかだけを見る。
    """
    left, top, right, bottom = virtual_bounds(widget)
    # 上に少しはみ出す（-20 くらい）のは許す。Windows が最大化を解いたときに
    # そのくらいの位置になることがある。
    return (left - 20) <= x <= (right - margin) and (top - 20) <= y <= (bottom - margin)


def keep_on_screen(window, fallback: str) -> bool:
    """窓が画面の外に出ていたら `fallback` の geometry へ戻す。戻したら True。"""
    try:
        window.update_idletasks()
        x, y = window.winfo_x(), window.winfo_y()
    except Exception:  # noqa: BLE001 - pragma: no cover
        return False
    if is_visible_at(window, x, y):
        return False
    try:
        window.geometry(fallback)
    except Exception:  # noqa: BLE001 - pragma: no cover
        return False
    return True
