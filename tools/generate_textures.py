# -*- coding: utf-8 -*-
"""BGM ジュークボックスブロックのテクスチャアトラスとパックアイコンを生成する。

ブロックのジオメトリ (`BgmJukeboxRP/models/blocks/bgm_jukebox.geo.json`) は
Box UV (Blockbench の "Box UV" モード) を使っている。Box UV は
「立方体のサイズ (w, h, d) と UV 原点 (u, v) から 6 面の展開図が一意に決まる」
方式なので、このスクリプトも同じ展開規則でアトラスを塗り分けている。

    down  : (u + d,          v,      w, d)
    up    : (u + d + w,      v,      w, d)
    east  : (u,              v + d,  d, h)
    north : (u + d,          v + d,  w, h)   ← ブロックの正面
    west  : (u + d + w,      v + d,  d, h)
    south : (u + 2*d + w,    v + d,  w, h)

geo.json 側の cube を変更したらこのスクリプトの CUBES も合わせて更新すること。
`node tools/validate.cjs` が両者のサイズ・UV 原点の一致を検査する。

使い方:  python tools/generate_textures.py
"""

from __future__ import annotations

import json
import random
from pathlib import Path

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover - 環境セットアップ用のメッセージ
    raise SystemExit("Pillow が必要です:  pip install Pillow")

ROOT = Path(__file__).resolve().parent.parent
RP = ROOT / "addon" / "BgmJukeboxRP"
BP = ROOT / "addon" / "BgmJukeboxBP"

ATLAS_SIZE = 64

# --- パレット ---------------------------------------------------------------
WOOD_DARK = (68, 44, 30, 255)
WOOD_MID = (96, 64, 43, 255)
WOOD_LIGHT = (122, 85, 58, 255)
WOOD_EDGE = (52, 33, 22, 255)
TOP_DARK = (38, 30, 26, 255)
TOP_LIGHT = (58, 47, 41, 255)
GRILL = (26, 24, 24, 255)
CONE = (50, 43, 39, 255)
CONE_LIGHT = (86, 74, 65, 255)
DUST_CAP = (150, 118, 74, 255)
KNOB = (214, 152, 54, 255)
KNOB_DARK = (138, 92, 28, 255)
BRASS = (178, 140, 76, 255)

# geo.json の cube と 1:1 で対応する定義。
# name: (origin, size, uv)
CUBES = {
    "body": {"size": (16, 14, 16), "uv": (0, 0)},
    "top": {"size": (14, 2, 14), "uv": (0, 30)},
    "woofer": {"size": (10, 7, 1), "uv": (0, 46)},
    "tweeter": {"size": (6, 3, 1), "uv": (24, 46)},
    "knob": {"size": (2, 2, 1), "uv": (40, 46)},
}


def box_uv_faces(size, uv):
    """Box UV の展開規則から 6 面の矩形 (x, y, w, h) を返す。"""
    w, h, d = size
    u, v = uv
    return {
        "down": (u + d, v, w, d),
        "up": (u + d + w, v, w, d),
        "east": (u, v + d, d, h),
        "north": (u + d, v + d, w, h),
        "west": (u + d + w, v + d, d, h),
        "south": (u + 2 * d + w, v + d, w, h),
    }


def fill(draw, rect, color):
    x, y, w, h = rect
    if w <= 0 or h <= 0:
        return
    draw.rectangle([x, y, x + w - 1, y + h - 1], fill=color)


def wood_grain(draw, rect, rng, base=WOOD_MID, dark=WOOD_DARK, light=WOOD_LIGHT):
    """縦方向の木目。板の継ぎ目を数本入れて単色に見えないようにする。"""
    x, y, w, h = rect
    fill(draw, rect, base)
    for col in range(w):
        roll = rng.random()
        if roll < 0.18:
            shade = dark
        elif roll < 0.30:
            shade = light
        else:
            continue
        draw.line([(x + col, y), (x + col, y + h - 1)], fill=shade)
    # 上下の縁を締める
    draw.line([(x, y), (x + w - 1, y)], fill=WOOD_EDGE)
    draw.line([(x, y + h - 1), (x + w - 1, y + h - 1)], fill=WOOD_EDGE)


def speaker_cone(draw, rect):
    """同心円状のスピーカーコーン。"""
    x, y, w, h = rect
    fill(draw, rect, GRILL)
    cx = x + (w - 1) / 2.0
    cy = y + (h - 1) / 2.0
    radius = min(w, h) / 2.0
    for py in range(h):
        for px in range(w):
            dx = (px + x - cx) / max(radius, 0.001)
            dy = (py + y - cy) / max(radius, 0.001)
            dist = (dx * dx + dy * dy) ** 0.5
            if dist <= 0.30:
                color = DUST_CAP
            elif dist <= 0.55:
                color = CONE_LIGHT
            elif dist <= 0.92:
                color = CONE
            else:
                color = GRILL
            draw.point((px + x, py + y), fill=color)


def build_atlas() -> Image.Image:
    rng = random.Random(20260802)
    img = Image.new("RGBA", (ATLAS_SIZE, ATLAS_SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # --- 本体（木製キャビネット） ---
    faces = box_uv_faces(CUBES["body"]["size"], CUBES["body"]["uv"])
    for name in ("north", "south", "east", "west"):
        wood_grain(draw, faces[name], rng)
    fill(draw, faces["down"], WOOD_EDGE)
    wood_grain(draw, faces["up"], rng, base=WOOD_DARK, dark=WOOD_EDGE, light=WOOD_MID)
    # 正面下部にブラスの足かけラインを 1px 入れる
    fx, fy, fw, fh = faces["north"]
    draw.line([(fx, fy + fh - 2), (fx + fw - 1, fy + fh - 2)], fill=BRASS)

    # --- 天板（黒い光沢パネル） ---
    faces = box_uv_faces(CUBES["top"]["size"], CUBES["top"]["uv"])
    for name in ("north", "south", "east", "west", "down"):
        fill(draw, faces[name], TOP_DARK)
    fill(draw, faces["up"], TOP_DARK)
    ux, uy, uw, uh = faces["up"]
    # 天板に光沢の斜めハイライト
    for i in range(min(uw, uh)):
        draw.point((ux + i, uy + i), fill=TOP_LIGHT)
        if i + 1 < uw:
            draw.point((ux + i + 1, uy + i), fill=TOP_LIGHT)

    # --- ウーファー / ツイーター ---
    for key in ("woofer", "tweeter"):
        faces = box_uv_faces(CUBES[key]["size"], CUBES[key]["uv"])
        for name in ("up", "down", "east", "west", "south"):
            fill(draw, faces[name], GRILL)
        speaker_cone(draw, faces["north"])

    # --- ツマミ ---
    faces = box_uv_faces(CUBES["knob"]["size"], CUBES["knob"]["uv"])
    for name in ("up", "down", "east", "west", "south"):
        fill(draw, faces[name], KNOB_DARK)
    fill(draw, faces["north"], KNOB)
    kx, ky, _, _ = faces["north"]
    draw.point((kx, ky), fill=KNOB_DARK)

    return img


#: リモコン（bgmjb:bgm_remote）のアイコン用のパレット。
REMOTE_BODY = (46, 46, 52, 255)
REMOTE_BODY_LIGHT = (74, 74, 84, 255)
REMOTE_EDGE = (24, 24, 28, 255)
REMOTE_SCREEN = (58, 128, 84, 255)
REMOTE_SCREEN_LIGHT = (110, 196, 132, 255)
REMOTE_BUTTON = (188, 188, 196, 255)
REMOTE_PLAY = (108, 208, 120, 255)
REMOTE_STOP = (208, 96, 88, 255)
ANTENNA = (150, 150, 158, 255)


def build_remote_icon() -> Image.Image:
    """16x16 のアイテムアイコン。縦長の本体・画面・ボタン2つ・アンテナ。

    アイテムアイコンは terrain_texture.json ではなく item_texture.json 側で
    参照する（アトラスが別）。
    """
    img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # アンテナ（右上へ伸ばす）
    draw.line([(11, 4), (13, 1)], fill=ANTENNA)
    draw.point((13, 0), fill=KNOB)

    # 本体
    draw.rectangle([4, 3, 11, 15], fill=REMOTE_BODY, outline=REMOTE_EDGE)
    # 左側に光が当たっている想定のハイライト
    draw.line([(5, 4), (5, 14)], fill=REMOTE_BODY_LIGHT)

    # 画面
    draw.rectangle([6, 5, 10, 7], fill=REMOTE_SCREEN, outline=REMOTE_EDGE)
    draw.point((7, 6), fill=REMOTE_SCREEN_LIGHT)
    draw.point((9, 6), fill=REMOTE_SCREEN_LIGHT)

    # ボタン（再生 / 停止 / その他）
    draw.point((6, 9), fill=REMOTE_PLAY)
    draw.point((7, 9), fill=REMOTE_PLAY)
    draw.point((9, 9), fill=REMOTE_STOP)
    draw.point((10, 9), fill=REMOTE_STOP)
    for y in (11, 13):
        for x in (6, 8, 10):
            draw.point((x, y), fill=REMOTE_BUTTON)

    return img


def build_pack_icon(accent) -> Image.Image:
    """パックアイコン。ブロック正面のミニチュアを 128x128 で描く。"""
    size = 128
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, size - 1, size - 1], fill=(30, 24, 20, 255))
    draw.rectangle([10, 8, size - 11, size - 9], fill=WOOD_MID, outline=WOOD_EDGE, width=3)
    draw.rectangle([10, 8, size - 11, 26], fill=TOP_DARK)
    # ウーファー
    draw.ellipse([32, 62, 96, 116], fill=GRILL, outline=(12, 12, 12, 255), width=2)
    draw.ellipse([42, 71, 86, 107], fill=CONE)
    draw.ellipse([56, 82, 72, 96], fill=DUST_CAP)
    # ツイーター
    draw.ellipse([46, 34, 82, 56], fill=GRILL, outline=(12, 12, 12, 255), width=2)
    draw.ellipse([54, 39, 74, 51], fill=CONE_LIGHT)
    # ツマミ
    draw.ellipse([96, 36, 114, 54], fill=accent, outline=KNOB_DARK, width=2)
    return img


def main() -> None:
    out_atlas = RP / "textures" / "blocks" / "bgmjb_jukebox.png"
    out_atlas.parent.mkdir(parents=True, exist_ok=True)
    build_atlas().save(out_atlas)
    print(f"wrote {out_atlas.relative_to(ROOT)}")

    out_remote = RP / "textures" / "items" / "bgmjb_remote.png"
    out_remote.parent.mkdir(parents=True, exist_ok=True)
    build_remote_icon().save(out_remote)
    print(f"wrote {out_remote.relative_to(ROOT)}")

    for pack, accent in ((BP, KNOB), (RP, BRASS)):
        icon = pack / "pack_icon.png"
        build_pack_icon(accent).save(icon)
        print(f"wrote {icon.relative_to(ROOT)}")

    # geo.json との整合を軽く自己チェックしておく（validate.cjs が本チェック）
    geo = json.loads((RP / "models" / "blocks" / "bgm_jukebox.geo.json").read_text("utf-8"))
    cubes = geo["minecraft:geometry"][0]["bones"][0]["cubes"]
    if len(cubes) != len(CUBES):
        raise SystemExit(
            f"geo.json の cube 数 ({len(cubes)}) と CUBES ({len(CUBES)}) が一致しません"
        )


if __name__ == "__main__":
    main()
