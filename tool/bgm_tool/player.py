# -*- coding: utf-8 -*-
"""音を鳴らす（Windows の MCI / winmm）。

**`winsound` ではなくこれを使う理由。** `winsound.PlaySound` は「鳴らす」と
「全部止める」しかできない。一時停止も、途中から鳴らすことも、今どこを
鳴らしているか聞くこともできないので、音源エディタでは

* 一時停止が作れない
* 再生カーソルを**経過時間から推測**するしかない（ずれても気づけない）
* 「ここから」を選び直すたびに鳴らし直すしかない

という制約がそのまま画面に出ていた。MCI は `ctypes` で叩けるので
**同梱物は 1 つも増えない**（`build.spec` が numpy / PIL を外している方針と
同じ理由で、再生のためにライブラリを増やしたくない）。

実測で確かめたこと（`tests/test_player.py`）:

* `play ... from 15000` で 15 秒地点から鳴る
* `status ... position` が実測値を返す（推定ではない）
* `pause` で位置が止まり、`resume` で続きから鳴る

Windows 以外では `AVAILABLE` が False になり、呼んでも黙って何もしない
（例外にはしない。波形の編集は Windows 以外でも使えるため）。
"""

from __future__ import annotations

import ctypes
import itertools
import threading
from pathlib import Path
from typing import Optional

try:  # pragma: no cover - Windows 以外
    _winmm = ctypes.windll.winmm
    AVAILABLE = True
except (AttributeError, OSError):  # pragma: no cover - Windows 以外
    _winmm = None
    AVAILABLE = False

#: MCI に付ける別名の連番。開き直すたびに変える。
#:
#: 同じ別名を使い回すと、閉じ損ねた前の装置が残っていたときに
#: 「既にその別名は使われている」で開けなくなる。番号を変えれば巻き込まれない。
_alias_counter = itertools.count(1)

#: MCI の呼び出しをまたいだ排他。装置は 1 つしか使わないので全体で 1 本。
_lock = threading.RLock()


class PlayerError(Exception):
    """MCI が受け付けなかった。"""


def _send(command: str) -> str:
    """MCI へ 1 コマンド送る。失敗したら理由付きで送出する。"""
    if not AVAILABLE:  # pragma: no cover - Windows 以外
        raise PlayerError("この環境では音を鳴らせません。")
    buffer = ctypes.create_unicode_buffer(512)
    code = _winmm.mciSendStringW(command, buffer, 511, 0)
    if code != 0:
        message = ctypes.create_unicode_buffer(512)
        _winmm.mciGetErrorStringW(code, message, 511)
        raise PlayerError(message.value or f"MCI エラー {code}")
    return buffer.value


class Player:
    """WAV を 1 つ鳴らす。開き直すたびに前のものは閉じる。

    **スレッドから触らない。** Tk のイベントループから呼ぶ前提。
    """

    def __init__(self) -> None:
        self._alias: Optional[str] = None
        #: 鳴らしているファイルの先頭が、曲全体の何秒目にあたるか。
        self.origin: float = 0.0
        #: **ファイルの 1 秒が、元の曲の何秒にあたるか。**
        #:
        #: 速さを変えるエフェクトを掛けて切り出すと、ファイルは元より短く（長く）
        #: なる。装置が言う位置をそのまま使うと、画面の再生カーソルが音より
        #: 遅れる（1.5 倍速なら 1.5 倍ずつ離れていく）。倍率をここに預けて、
        #: `position()` で元の曲の時間へ戻す。
        self.scale: float = 1.0

    # --- 装置の開け閉め ------------------------------------------------------

    def open(self, path: Path, origin: float = 0.0, scale: float = 1.0) -> None:
        """ファイルを開く。既に開いていれば閉じてから。"""
        self.close()
        if not AVAILABLE:  # pragma: no cover - Windows 以外
            return
        alias = f"bgmjb{next(_alias_counter)}"
        with _lock:
            # **パスは必ず二重引用符で囲む。** 空白や全角を含むパス
            # （`%LOCALAPPDATA%` の下にユーザ名が入る）で、囲まないと
            # 途中で切れて「ファイルが見つからない」になる。
            _send(f'open "{path}" type waveaudio alias {alias}')
            try:
                _send(f"set {alias} time format milliseconds")
            except PlayerError:
                _send(f"close {alias}")
                raise
        self._alias = alias
        self.origin = float(origin)
        self.scale = float(scale) if scale and scale > 0 else 1.0

    def close(self) -> None:
        if self._alias is None:
            return
        alias, self._alias = self._alias, None
        with _lock:
            try:
                _send(f"close {alias}")
            except PlayerError:
                pass  # 既に閉じている・装置が消えている

    # --- 操作 ---------------------------------------------------------------

    def play(self, begin_ms: int = 0, end_ms: Optional[int] = None) -> None:
        """`begin_ms` から鳴らす。`end_ms` を渡すとそこで止まる。"""
        if self._alias is None:
            return
        command = f"play {self._alias} from {max(0, int(begin_ms))}"
        if end_ms is not None:
            command += f" to {max(0, int(end_ms))}"
        with _lock:
            _send(command)

    def pause(self) -> None:
        if self._alias is None:
            return
        with _lock:
            try:
                _send(f"pause {self._alias}")
            except PlayerError:
                pass

    def resume(self) -> None:
        if self._alias is None:
            return
        with _lock:
            try:
                _send(f"resume {self._alias}")
            except PlayerError:
                # resume が効かない装置もあるので、その場合は今の位置から鳴らし直す。
                position = self.position_ms()
                if position is not None:
                    self.play(position)

    def stop(self) -> None:
        if self._alias is None:
            return
        with _lock:
            try:
                _send(f"stop {self._alias}")
            except PlayerError:
                pass

    # --- 状態 ---------------------------------------------------------------

    def position_ms(self) -> Optional[int]:
        """今鳴らしている位置（ファイルの先頭からの ms）。**推定ではない。**"""
        if self._alias is None:
            return None
        with _lock:
            try:
                return int(_send(f"status {self._alias} position"))
            except (PlayerError, ValueError):
                return None

    def length_ms(self) -> Optional[int]:
        if self._alias is None:
            return None
        with _lock:
            try:
                return int(_send(f"status {self._alias} length"))
            except (PlayerError, ValueError):
                return None

    def mode(self) -> Optional[str]:
        """`playing` / `paused` / `stopped` など。開いていなければ None。"""
        if self._alias is None:
            return None
        with _lock:
            try:
                return _send(f"status {self._alias} mode")
            except PlayerError:
                return None

    def is_playing(self) -> bool:
        return self.mode() == "playing"

    def is_paused(self) -> bool:
        return self.mode() == "paused"

    @property
    def is_open(self) -> bool:
        return self._alias is not None

    def position(self) -> Optional[float]:
        """曲全体の中での再生位置（秒）。

        `origin` を足し、**`scale` で元の曲の時間へ戻す**（速さを変えて切り出した
        ファイルは、元の曲より短いか長い）。
        """
        position = self.position_ms()
        if position is None:
            return None
        return self.origin + (position / 1000.0) * self.scale

    def offset_ms(self, seconds: float) -> int:
        """元の曲の `seconds` は、ファイルの何 ms 目にあたるか。

        `position()` の逆。頭出し（`play ... from`）に渡す値を作る。
        """
        return max(0, int((float(seconds) - self.origin) / self.scale * 1000.0))
