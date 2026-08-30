# -*- coding: utf-8 -*-
"""同梱リソースが正しく解決できているかの自己診断。

`BGMアドオン生成ツール.exe --selftest` で実行する。
PyInstaller の windowed ビルドは標準出力が無いので、結果はファイルに書き、
終了コード（0=OK / 1=NG）で成否を返す。

exe を配ったあとに「動かない」と言われたときの一次切り分け用でもある。
"""

from __future__ import annotations

import tempfile
import traceback
from pathlib import Path

from . import audio, paths


def _report_path() -> Path:
    try:
        paths.ensure_data_dirs()
        return paths.data_dir() / "selftest.txt"
    except OSError:
        return Path(tempfile.gettempdir()) / "bgmjb_selftest.txt"


def run() -> int:
    lines = []
    ok = True

    def check(name: str, fn):
        nonlocal ok
        try:
            lines.append(f"[OK]  {name}: {fn()}")
        except Exception as err:  # 診断なので何が起きたかを全部出す
            ok = False
            lines.append(f"[NG]  {name}: {err}")
            lines.append(traceback.format_exc())

    lines.append(f"frozen        : {paths.is_frozen()}")
    lines.append(f"resource_root : {paths.resource_root()}")
    lines.append(f"data_dir      : {paths.data_dir()}")
    lines.append("")

    def templates():
        template_dir = paths.template_dir()
        missing = [
            name
            for name in (
                "BgmJukeboxBP/manifest.json",
                "BgmJukeboxBP/blocks/bgm_jukebox.json",
                "BgmJukeboxBP/scripts/main.js",
                "BgmJukeboxRP/manifest.json",
                "BgmJukeboxRP/models/blocks/bgm_jukebox.geo.json",
                "BgmJukeboxRP/textures/blocks/bgmjb_jukebox.png",
            )
            if not (template_dir / name).is_file()
        ]
        if missing:
            raise RuntimeError(f"{template_dir} に不足: {', '.join(missing)}")
        count = sum(1 for p in template_dir.rglob("*") if p.is_file())
        return f"{template_dir} ({count} ファイル)"

    check("テンプレート", templates)
    check("ffmpeg", lambda: audio.ffmpeg_path())
    check("ffprobe", lambda: audio.ffprobe_path())

    def conversion():
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "tone.wav"
            audio._run(
                [
                    str(audio.ffmpeg_path()),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=3",
                    str(source),
                ]
            )
            if not source.is_file():
                raise RuntimeError("テスト用の wav を作れませんでした")
            duration = audio.probe_duration(source)
            destination = tmp_path / "tone.ogg"
            audio.convert_to_ogg(source, destination)
            if not audio.is_bedrock_ready_ogg(destination):
                raise RuntimeError("変換後のファイルが Vorbis の .ogg になっていません")
            return f"{source.stat().st_size} bytes ({duration}秒) -> {destination.stat().st_size} bytes"

    check("wav → ogg 変換", conversion)

    def waveform_render():
        """音源エディタが使う showwavespic が同梱 ffmpeg にあるか。

        LGPL ビルドではフィルタが削られていることがあり、その場合は
        「波形編集を押しても何も出ない」という形で出る。ここで先に分かるようにする。
        """
        from . import waveform

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "tone.wav"
            audio._run(
                [
                    str(audio.ffmpeg_path()),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=3",
                    str(source),
                ]
            )
            png = waveform.render(source, 0.0, 3.0, 320, 80, cache_dir=tmp_path / "cache")
            if png.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
                raise RuntimeError("PNG になっていません（Tk が読めない形式です）")
            wav = waveform.extract_wav(source, tmp_path / "play.wav", 0.0, 1.0)
            return f"波形 {png.stat().st_size} bytes / 再生用 {wav.stat().st_size} bytes"

    check("波形の描画（音源エディタ）", waveform_render)

    def database():
        from .db import Database

        with Database(paths.data_dir() / "selftest.db") as db:
            addon = db.create_addon("セルフテスト")
            db.delete_addon(addon.id)
        (paths.data_dir() / "selftest.db").unlink(missing_ok=True)
        return "作成・削除に成功"

    check("SQLite", database)

    def drag_and_drop():
        """tkdnd の Tcl 拡張は同梱に失敗しやすいので、実際に読めるか確かめる。"""
        from .ui.main import HAS_DND, create_root

        if not HAS_DND:
            return "未導入（複数選択での追加は使えます）"
        root = create_root()
        try:
            if type(root).__name__ != "Tk" or not hasattr(root, "drop_target_register"):
                raise RuntimeError("TkinterDnD の Tk になっていません")
            root.withdraw()
            root.drop_target_register("DND_Files")
            return "利用できます"
        finally:
            root.destroy()

    check("ドラッグ&ドロップ", drag_and_drop)

    def startup_screen():
        """起動画面が実際に画面に出るところまで確かめる。

        ウィジェットを組み立てられても「表示されない」ことがある
        （withdraw した root の transient な Toplevel は withdrawn 扱いになる）。
        プロセスだけ生きて画面が出ない、という形で表面化するので、
        winfo_viewable まで見る。
        """
        from .db import Database
        from .ui.main import build_startup, create_root

        root = create_root()
        try:
            root.title("selftest")
            db = Database(paths.data_dir() / "selftest_ui.db")
            try:
                frame = build_startup(root, db, lambda _addon: None)
                root.update()
                if not frame.winfo_viewable():
                    raise RuntimeError("起動画面が画面に出ません")
                return f"{frame.winfo_width()}x{frame.winfo_height()} で表示できました"
            finally:
                db.close()
        finally:
            root.destroy()
            (paths.data_dir() / "selftest_ui.db").unlink(missing_ok=True)

    check("起動画面の表示", startup_screen)

    lines.append("")
    lines.append("結果: " + ("すべて OK" if ok else "問題があります"))

    report = "\n".join(lines) + "\n"
    try:
        _report_path().write_text(report, encoding="utf-8")
    except OSError:
        pass
    return 0 if ok else 1
