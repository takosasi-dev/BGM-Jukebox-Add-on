# -*- coding: utf-8 -*-
"""BGM アドオン生成ツールのエントリポイント（PyInstaller のビルド対象）。

開発中の起動:  python tool/main.py
自己診断    :  python tool/main.py --selftest
               BGMアドオン生成ツール.exe --selftest
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    if "--selftest" in sys.argv[1:]:
        from bgm_tool.selftest import run as selftest

        return selftest()

    from bgm_tool.ui import run

    return run()


if __name__ == "__main__":
    raise SystemExit(main())
