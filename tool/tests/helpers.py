# -*- coding: utf-8 -*-
"""テスト共通の下ごしらえ。

ffmpeg を実際に呼ばずに済むよう、audio モジュールの 3 関数だけ差し替える。
「壊れたファイル」は中身が `BROKEN` で始まるファイルとして表現する。
"""

from __future__ import annotations

import gc
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOL_ROOT = Path(__file__).resolve().parent.parent
if str(TOOL_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOL_ROOT))

from bgm_tool import audio, paths  # noqa: E402
from bgm_tool.db import Database  # noqa: E402

BROKEN_MARKER = b"BROKEN"
FAKE_DURATION = 123.5


def _is_broken(path: Path) -> bool:
    try:
        return Path(path).read_bytes().startswith(BROKEN_MARKER)
    except OSError:
        return True


def _fake_probe_duration(path):
    path = Path(path)
    if not path.is_file() or _is_broken(path):
        raise audio.AudioError(f"音声ファイルを読み取れません: {path.name}")
    return FAKE_DURATION


def _fake_is_ready_ogg(path):
    path = Path(path)
    return path.is_file() and path.suffix.lower() == ".ogg" and not _is_broken(path)


#: モックした変換の呼び出し履歴。どんな加工が指示されたかの検証に使う。
CONVERSIONS = []


def _fake_convert(source, destination, options=None):
    source = Path(source)
    destination = Path(destination)
    if not source.is_file():
        raise audio.AudioError(f"音声ファイルが見つかりません: {source}")
    if _is_broken(source):
        raise audio.AudioError(f"変換に失敗しました: {source.name} (Invalid data found)")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    CONVERSIONS.append(
        {"source": source, "destination": destination, "options": options or audio.AudioOptions()}
    )


def close_tk(case, *names) -> None:
    """Tk のウィジェットを壊し、**その場で主スレッドから回収する。**

    後始末に `widget.destroy` を並べるだけでは足りない。ウィジェットは親子で
    参照し合っている（循環参照）ので、壊しても解放されず、しかも
    **TestCase 自身が `self.root` / `self.editor` で握っている**。結局
    あとの適当なタイミングの GC まで残ることになる。

    それが**ワーカースレッドの中で起きる**と、`tkinter.Variable.__del__` が
    `RuntimeError: main thread is not in main loop` を投げる。実際そうなった:

    * 残していたのは test_player の `self.editor`（Variable を 23 個持つ）
    * 回収していたのは test_waveform_editor の並列描画のワーカー
      （ffmpeg を待っている間に世代 2 の GC が走る）
    * Python は例外を無視するが、標準エラーへ 78 行吐いたうえで
      **プロセスが 0xC0000003 で落ちる**。テストは 390 件すべて通っているのに
      終了コードだけが失敗になり、check.ps1 が本物の失敗と区別できない
    * 3 回に 1〜2 回という出方だったので、原因を掴むまで「たまに落ちる」に見えた

    **配っているアプリでは起きない。** Tk の mainloop が回っていれば、
    別スレッドからの呼び出しは主スレッドへ渡されて普通に動く。
    mainloop に入らないテストだけの話。

    名前は**壊す順**に渡す（子から先に）。
    """
    for name in names:
        widget = getattr(case, name, None)
        setattr(case, name, None)
        if widget is None:
            continue
        try:
            widget.destroy()
        except Exception:  # noqa: BLE001 - 既に壊れていても後始末は続ける
            pass
    gc.collect()


class IsolatedTestCase(unittest.TestCase):
    """**本物の設定ファイルを読ませない**だけの土台。DB もモックも作らない。

    設定（`preferences.py`）が入ってから、ffmpeg も DB も使わないテストでも
    `%LOCALAPPDATA%` の `settings.json` を読むようになった。素の
    `unittest.TestCase` のままだと**使っている人が画面で変えた値**をそのまま
    読んでしまい、**手元では通るのに他所では落ちる**（実際に踏んだ:
    「帯域を測る窓の数」を 24 に変えていたせいで、既定の 6 を期待した
    テストが落ちた）。

    重い下ごしらえが要るテストは `ToolTestCase` を使う。
    """

    def setUp(self) -> None:
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="bgmjb_iso_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = mock.patch.dict(
            os.environ, {paths.DATA_DIR_ENV: str(self.tmp / "data")}, clear=False
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        paths.ensure_data_dirs()


class ToolTestCase(unittest.TestCase):
    """一時フォルダにデータディレクトリを切って DB を用意する。"""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="bgmjb_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

        self._env = mock.patch.dict(
            os.environ, {paths.DATA_DIR_ENV: str(self.tmp / "data")}, clear=False
        )
        self._env.start()
        self.addCleanup(self._env.stop)

        for name, fake in (
            ("probe_duration", _fake_probe_duration),
            ("is_bedrock_ready_ogg", _fake_is_ready_ogg),
            ("convert_to_ogg", _fake_convert),
            ("is_available", lambda: True),
        ):
            patcher = mock.patch.object(audio, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

        CONVERSIONS.clear()
        self.addCleanup(CONVERSIONS.clear)

        paths.ensure_data_dirs()
        self.db = Database(paths.db_path())
        self.addCleanup(self.db.close)

        self.source_dir = self.tmp / "sources"
        self.source_dir.mkdir()
        self.output_dir = self.tmp / "out"

    # --- 素材づくり ---------------------------------------------------------

    def make_audio(self, name: str, broken: bool = False) -> Path:
        path = self.source_dir / name
        path.write_bytes(BROKEN_MARKER + b"\x00" * 16 if broken else b"OggS" + b"\x00" * 64)
        return path

    def make_addon(self, name: str = "テストアドオン"):
        return self.db.create_addon(name)

    def add_song(self, addon, category_id: int, display_name: str, filename: str, **kwargs):
        """曲を登録して、変換済み .ogg をプロジェクトフォルダへ入れるところまでやる。"""
        from bgm_tool import builder

        source = self.make_audio(filename, broken=kwargs.pop("broken_source", False))
        song = self.db.add_song(
            category_id=category_id,
            display_name=display_name,
            source_file_path=str(source),
            duration_seconds=kwargs.pop("duration_seconds", FAKE_DURATION),
            **kwargs,
        )
        addon = self.db.load_addon(addon.id)
        builder.import_song_audio(addon, song.slug, source)
        return self.db.get_song(song.id)
