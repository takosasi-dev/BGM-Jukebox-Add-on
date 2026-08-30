# -*- coding: utf-8 -*-
"""画面（モニタ）の広さの測り方。

**マルチモニタで窓が主モニタへ引き戻されていた**（実際に報告された）。
原因は Tk の `winfo_screenwidth()` が主モニタの幅しか返さないこと。
ここは「全モニタを囲む長方形で見ているか」を押さえる。
"""

from __future__ import annotations

import unittest
from unittest import mock

from helpers import IsolatedTestCase

from bgm_tool.ui import screens


class _FakeWidget:
    """Tk の値に落ちたときの経路を試すための最小の代役。"""

    def __init__(self, width=1920, height=1080, vwidth=None, vheight=None, x=0, y=0):
        self._width, self._height = width, height
        self._vwidth = vwidth if vwidth is not None else width
        self._vheight = vheight if vheight is not None else height
        self._x, self._y = x, y

    def winfo_screenwidth(self):
        return self._width

    def winfo_screenheight(self):
        return self._height

    def winfo_vrootwidth(self):
        return self._vwidth

    def winfo_vrootheight(self):
        return self._vheight

    def winfo_vrootx(self):
        return self._x

    def winfo_vrooty(self):
        return self._y


class VirtualBoundsTest(IsolatedTestCase):
    def test_Windowsでは全モニタを囲む長方形を返す(self):
        # 実測（モニタ 3 枚）: 左 -1280 / 幅 5120。**左端が負になる。**
        with mock.patch.object(screens, "_windows_bounds", lambda: (-1280, 0, 5120, 1080)):
            self.assertEqual(screens.virtual_bounds(None), (-1280, 0, 3840, 1080))

    def test_取れなければTkの値に落ちる(self):
        with mock.patch.object(screens, "_windows_bounds", lambda: None):
            widget = _FakeWidget(width=1920, height=1080, vwidth=5120, vheight=1080)
            self.assertEqual(screens.virtual_bounds(widget), (0, 0, 5120, 1080))

    def test_何も測れなくても落ちない(self):
        with mock.patch.object(screens, "_windows_bounds", lambda: None):
            self.assertEqual(screens.virtual_bounds(None), (0, 0, 1920, 1080))


class VisibilityTest(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(
            screens, "_windows_bounds", lambda: (-1280, 0, 5120, 1080)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_主モニタの中は当然見える(self):
        self.assertTrue(screens.is_visible_at(None, 100, 100))

    def test_右の副モニタも見えると判定する(self):
        # **これが直したかった挙動。** 主モニタの幅（1920）で見ていたころは
        # ここが False になり、「次の曲へ」のたびに主モニタへ戻されていた。
        self.assertTrue(screens.is_visible_at(None, 2400, 200))
        self.assertTrue(screens.is_visible_at(None, 3700, 900))

    def test_左の副モニタ_座標が負でも見える(self):
        self.assertTrue(screens.is_visible_at(None, -1200, 50))

    def test_どのモニタにも無い場所は見えない(self):
        self.assertFalse(screens.is_visible_at(None, 4000, 100))
        self.assertFalse(screens.is_visible_at(None, -2000, 100))
        self.assertFalse(screens.is_visible_at(None, 100, 1500))

    def test_右端に寄せた窓は締め出さない(self):
        # 窓の右側がモニタからはみ出す置き方は普通にする。見るのは左上だけ。
        self.assertTrue(screens.is_visible_at(None, 3700, 100))


class KeepOnScreenTest(IsolatedTestCase):
    class _Window:
        def __init__(self, x, y):
            self._x, self._y = x, y
            self.moved_to = None

        def update_idletasks(self):
            pass

        def winfo_x(self):
            return self._x

        def winfo_y(self):
            return self._y

        def geometry(self, value):
            self.moved_to = value

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(
            screens, "_windows_bounds", lambda: (-1280, 0, 5120, 1080)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_副モニタに置いた窓は動かさない(self):
        window = self.__class__._Window(2400, 300)
        self.assertFalse(screens.keep_on_screen(window, "640x340"))
        self.assertIsNone(window.moved_to)

    def test_画面の外なら既定へ戻す(self):
        window = self.__class__._Window(9000, 300)
        self.assertTrue(screens.keep_on_screen(window, "640x340"))
        self.assertEqual(window.moved_to, "640x340")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
