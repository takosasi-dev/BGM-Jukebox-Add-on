# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller のビルド定義（5章: Python 実行環境の要らない .exe）。

    cd tool
    python sync_templates.py
    pyinstaller build.spec --noconfirm            # 既定: onedir（起動が速い）
    set BGMJB_ONEFILE=1 & pyinstaller build.spec --noconfirm   # 単一 .exe

7-4 の決定どおり ffmpeg は同梱する。`tool/vendor/ffmpeg/` に
ffmpeg.exe / ffprobe.exe と、それらが要求する DLL 一式を置いてからビルドする。

同梱するのは BtbN の **LGPL 共有ビルド**で、DLL 込みで約 128MB ある。
onefile にすると起動のたびにこれを丸ごと一時フォルダへ展開するので、
既定は onedir（フォルダごと配る形）にしてある。配布時はフォルダを zip で渡す。
LGPL の条件として vendor/ に入れた LICENSE / README も一緒に配布すること。
"""

import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

SPEC_DIR = Path(os.path.abspath(SPECPATH))
ONEFILE = os.environ.get("BGMJB_ONEFILE") == "1"
APP_NAME = "BGMアドオン生成ツール"

datas = [
    (str(SPEC_DIR / "bgm_tool" / "templates"), "templates"),
]
binaries = []
hiddenimports = []

# ドラッグ&ドロップ。tkdnd の Tcl 拡張（バイナリ）が要るので一式まとめて拾う。
# 入っていなくてもツールは動く（複数選択での追加は使える）。
try:
    dnd_datas, dnd_binaries, dnd_hidden = collect_all("tkinterdnd2")
    datas += dnd_datas
    binaries += dnd_binaries
    hiddenimports += dnd_hidden
except Exception as err:  # pragma: no cover - 未導入環境
    print(f"WARNING: tkinterdnd2 を同梱できません（{err}）。D&D 無しでビルドします。")

vendor_ffmpeg = SPEC_DIR / "vendor" / "ffmpeg"
if any(vendor_ffmpeg.glob("ffmpeg.*")):
    # ffmpeg 一式はサブフォルダではなくバンドルのルートに置く。
    # サブフォルダに入れると PyInstaller が DLL を依存物としてルートにも複製し、
    # 128MB がまるごと二重になる。またルートに置けば ffmpeg.exe が
    # 自分と同じフォルダで DLL を見つけられる（子プロセスの DLL 探索は
    # 起動した exe 自身のフォルダが最優先）。
    for item in sorted(vendor_ffmpeg.iterdir()):
        if item.is_file():
            datas.append((str(item), "."))
else:
    print("WARNING: tool/vendor/ffmpeg に ffmpeg.exe / ffprobe.exe がありません。")
    print("         同梱せずにビルドします（実行時に PATH の ffmpeg を探します）。")

a = Analysis(
    ["main.py"],
    pathex=[str(SPEC_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["numpy", "PIL", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

if ONEFILE:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name=APP_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=APP_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name=APP_NAME,
    )
