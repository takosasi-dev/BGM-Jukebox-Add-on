# -*- coding: utf-8 -*-
"""BGM ジュークボックスブロックのテクスチャアトラスを生成し、パックアイコン(tools/art/pack_icon.png)を写す。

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

import hashlib
import json
import random
from pathlib import Path
from typing import NamedTuple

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


class Palette(NamedTuple):
    """ジュークボックス1枚分の塗り分け。`WOOD` が既定（bgmjb:style 0）。

    ブロック状態 `bgmjb:style` の 0/1/2/3 が WOOD/DARK/LIGHT/BRASS_PALETTE に対応する。
    **WOOD の色は既存 bgmjb_jukebox.png の見た目そのもの。値を触らないこと**
    （style 0 が今までと同じであることが契約。build_atlas の自己チェックが守っている）。
    """

    wood_dark: tuple
    wood_mid: tuple
    wood_light: tuple
    wood_edge: tuple
    top_dark: tuple
    top_light: tuple
    grill: tuple
    cone: tuple
    cone_light: tuple
    dust_cap: tuple
    knob: tuple
    knob_dark: tuple
    accent: tuple  # 正面下部に 1px 入れるライン


WOOD = Palette(
    WOOD_DARK, WOOD_MID, WOOD_LIGHT, WOOD_EDGE,
    TOP_DARK, TOP_LIGHT,
    GRILL, CONE, CONE_LIGHT, DUST_CAP,
    KNOB, KNOB_DARK, BRASS,
)

DARK = Palette(
    wood_dark=(26, 26, 30, 255),
    wood_mid=(40, 40, 46, 255),
    wood_light=(58, 58, 66, 255),
    wood_edge=(16, 16, 19, 255),
    top_dark=(14, 14, 17, 255),
    top_light=(48, 48, 56, 255),
    grill=(18, 18, 20, 255),
    cone=(40, 40, 46, 255),
    cone_light=(78, 78, 88, 255),
    dust_cap=(150, 150, 160, 255),
    knob=KNOB,
    knob_dark=KNOB_DARK,
    accent=(200, 200, 210, 255),
)

LIGHT = Palette(
    wood_dark=(176, 172, 166, 255),
    wood_mid=(216, 212, 205, 255),
    wood_light=(242, 240, 234, 255),
    wood_edge=(148, 144, 138, 255),
    top_dark=(232, 230, 224, 255),
    top_light=(255, 255, 252, 255),
    grill=(96, 92, 88, 255),
    cone=(130, 126, 120, 255),
    cone_light=(176, 172, 166, 255),
    dust_cap=(58, 56, 54, 255),
    knob=KNOB,
    knob_dark=KNOB_DARK,
    accent=(150, 146, 140, 255),
)

BRASS_PALETTE = Palette(
    wood_dark=(120, 88, 36, 255),
    wood_mid=(162, 124, 58, 255),
    wood_light=(204, 164, 88, 255),
    wood_edge=(86, 62, 24, 255),
    top_dark=(62, 46, 20, 255),
    top_light=(128, 100, 48, 255),
    grill=(44, 34, 16, 255),
    cone=(86, 66, 30, 255),
    cone_light=(150, 118, 60, 255),
    dust_cap=(232, 196, 120, 255),
    knob=(240, 214, 140, 255),
    knob_dark=(150, 112, 44, 255),
    accent=(244, 222, 150, 255),
)

#: bgmjb:style の値 -> (テクスチャ名, パレット)。terrain_texture.json と揃える。
JUKEBOX_STYLES = (
    ("bgmjb_jukebox", WOOD),
    ("bgmjb_jukebox_dark", DARK),
    ("bgmjb_jukebox_light", LIGHT),
    ("bgmjb_jukebox_brass", BRASS_PALETTE),
)

#: build_atlas(WOOD) の RGBA 画素列の sha256。style 0 の見た目が変わったら落ちる。
WOOD_ATLAS_SHA256 = "26cb1994b60bd7ace533fd7a4de70ee62dbe1af3ee94af3c694e3d2dcd05a891"

#: ジュークボックス以外の絵の sha256（RGBA 画素列）。WOOD_ATLAS_SHA256 と同じ作法で、
#: 描き直したつもりのない変更をここで落とす。意図した描き直しのときだけ値を更新する。
TEXTURE_SHA256 = {
    "bgmjb_speaker": "df5cc5ed79db2a334128726645839a699802d2f6db309bc78de496d8bfb8276b",
    "bgmjb_area": "dbd2f575ae98508d2ed60334a42d4ab1b93241618ab33e9acd1637a58c0b512e",
    "bgmjb_jingle": "64edeba410822272eef4fd62ee0aebda6c81e7279441f5fd103a2bc8d89ef395",
    "bgmjb_broadcaster": "4165e1884fcc2766303f17d468665e47c420fc5bba992c3966ab5e4097a4fcfc",
    "bgmjb_selector": "3aa41f7a0e1894b112f0b5b54cfe0b3550c8eb3eb344f421a6ee6e3557f5313a",
    "bgmjb_selector_front": "56187c5aba91575dcc0e8913a236126dc4183395bd82860142d978fc85c6ceb7",
    "bgmjb_mute": "e753321b061f359221e273c3ba7f22dbcce27edfe72eb7a72772a8a86d94d588",
    "bgmjb_shelf": "0405c61cfdb149b717a1e4aba1553ede0a49a5f0476f8024a2a74377b26a980e",
    "bgmjb_shelf_top": "a16992e9c56406a8da3c305b28c18b1f2da84e3630d1c474e2813bf564f0dc59",
    "bgmjb_amp": "f6d72a719870f26a517f846c304c1749e06a684d6c032cc7c5444fc2cd065d95",
    "bgmjb_mic": "f27423782ddb8d346fa1c8f980d4fb6a16cfa494de9f6895a4f020f81d11a871",
    "bgmjb_blank": "df3f619804a92fdb4057192dc43dd748ea778adc52bc498ce80524c014b81119",
}


def check_digest(name: str, img: Image.Image) -> Image.Image:
    """`TEXTURE_SHA256` に載っている絵なら、書き出す前に見た目が変わっていないか確かめる。"""
    expected = TEXTURE_SHA256.get(name)
    if expected is not None:
        digest = hashlib.sha256(img.tobytes()).hexdigest()
        if digest != expected:
            raise SystemExit(
                f"{name}.png の見た目が変わっています。\n"
                f"  期待 {expected}\n  実際 {digest}\n"
                f'描画を戻すか、意図した変更なら TEXTURE_SHA256["{name}"] を更新してください。'
            )
    return img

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


def wood_grain(draw, rect, rng, base=WOOD_MID, dark=WOOD_DARK, light=WOOD_LIGHT, edge=WOOD_EDGE):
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
    draw.line([(x, y), (x + w - 1, y)], fill=edge)
    draw.line([(x, y + h - 1), (x + w - 1, y + h - 1)], fill=edge)


def speaker_cone(draw, rect, palette: Palette = WOOD):
    """同心円状のスピーカーコーン。"""
    x, y, w, h = rect
    fill(draw, rect, palette.grill)
    cx = x + (w - 1) / 2.0
    cy = y + (h - 1) / 2.0
    radius = min(w, h) / 2.0
    for py in range(h):
        for px in range(w):
            dx = (px + x - cx) / max(radius, 0.001)
            dy = (py + y - cy) / max(radius, 0.001)
            dist = (dx * dx + dy * dy) ** 0.5
            if dist <= 0.30:
                color = palette.dust_cap
            elif dist <= 0.55:
                color = palette.cone_light
            elif dist <= 0.92:
                color = palette.cone
            else:
                color = palette.grill
            draw.point((px + x, py + y), fill=color)


def build_atlas(palette: Palette = WOOD) -> Image.Image:
    """ジュークボックス1体分のアトラス。`palette` だけが見た目を決める。

    既定の `WOOD` は bgmjb:style 0（従来の木製）。乱数の種は固定なので、
    同じパレットなら何度走らせても同じ PNG になる。
    """
    rng = random.Random(20260802)
    img = Image.new("RGBA", (ATLAS_SIZE, ATLAS_SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # --- 本体（木製キャビネット） ---
    faces = box_uv_faces(CUBES["body"]["size"], CUBES["body"]["uv"])
    for name in ("north", "south", "east", "west"):
        wood_grain(
            draw, faces[name], rng,
            base=palette.wood_mid, dark=palette.wood_dark,
            light=palette.wood_light, edge=palette.wood_edge,
        )
    fill(draw, faces["down"], palette.wood_edge)
    wood_grain(
        draw, faces["up"], rng,
        base=palette.wood_dark, dark=palette.wood_edge,
        light=palette.wood_mid, edge=palette.wood_edge,
    )
    # 正面下部にブラスの足かけラインを 1px 入れる
    fx, fy, fw, fh = faces["north"]
    draw.line([(fx, fy + fh - 2), (fx + fw - 1, fy + fh - 2)], fill=palette.accent)

    # --- 天板（黒い光沢パネル） ---
    faces = box_uv_faces(CUBES["top"]["size"], CUBES["top"]["uv"])
    for name in ("north", "south", "east", "west", "down"):
        fill(draw, faces[name], palette.top_dark)
    fill(draw, faces["up"], palette.top_dark)
    ux, uy, uw, uh = faces["up"]
    # 天板に光沢の斜めハイライト
    for i in range(min(uw, uh)):
        draw.point((ux + i, uy + i), fill=palette.top_light)
        if i + 1 < uw:
            draw.point((ux + i + 1, uy + i), fill=palette.top_light)

    # --- ウーファー / ツイーター ---
    for key in ("woofer", "tweeter"):
        faces = box_uv_faces(CUBES[key]["size"], CUBES[key]["uv"])
        for name in ("up", "down", "east", "west", "south"):
            fill(draw, faces[name], palette.grill)
        speaker_cone(draw, faces["north"], palette)

    # --- ツマミ ---
    faces = box_uv_faces(CUBES["knob"]["size"], CUBES["knob"]["uv"])
    for name in ("up", "down", "east", "west", "south"):
        fill(draw, faces[name], palette.knob_dark)
    fill(draw, faces["north"], palette.knob)
    kx, ky, _, _ = faces["north"]
    draw.point((kx, ky), fill=palette.knob_dark)

    return img


# --- スピーカーブロック（bgmjb:bgm_speaker）------------------------------------
SPEAKER_FRAME = (58, 58, 64, 255)
SPEAKER_FRAME_LIGHT = (92, 92, 100, 255)
SPEAKER_EDGE = (26, 26, 30, 255)


def build_speaker_texture() -> Image.Image:
    """16x16。全面これ1枚（向きを持たないブロックなので6面同じ）。

    金属枠 + サランネット + コーン。コーンは `speaker_cone` の使い回し。
    """
    img = Image.new("RGBA", (16, 16), SPEAKER_FRAME)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 15, 15], outline=SPEAKER_EDGE)
    # 左上からの光
    draw.line([(1, 1), (14, 1)], fill=SPEAKER_FRAME_LIGHT)
    draw.line([(1, 1), (1, 14)], fill=SPEAKER_FRAME_LIGHT)
    # 四隅のビス
    for point in ((2, 2), (13, 2), (2, 13), (13, 13)):
        draw.point(point, fill=BRASS)

    speaker_cone(draw, (3, 3, 10, 10), DARK)
    # サランネットの横糸
    for y in (5, 8, 11):
        draw.line([(3, y), (12, y)], fill=SPEAKER_EDGE)
    return img


# --- エリア標（bgmjb:bgm_area）------------------------------------------------
AREA_BASE = (46, 52, 56, 255)
AREA_BASE_LIGHT = (70, 78, 84, 255)
AREA_EDGE = (22, 26, 30, 255)
AREA_MARK = (72, 208, 214, 255)
AREA_MARK_DIM = (36, 124, 132, 255)


def build_area_texture() -> Image.Image:
    """16x16。向きを持たないブロックなので 6 面同じ。

    「範囲の角」を表す L 字のブラケットを四隅に置く。拡声器と取り違えないよう
    色は青緑で統一し、中央に光点を 1 つだけ置く。
    """
    img = Image.new("RGBA", (16, 16), AREA_BASE)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 15, 15], outline=AREA_EDGE)
    draw.line([(1, 1), (14, 1)], fill=AREA_BASE_LIGHT)
    draw.line([(1, 1), (1, 14)], fill=AREA_BASE_LIGHT)

    # 四隅の L 字ブラケット（内向き）
    for x0, y0, dx, dy in ((3, 3, 1, 1), (12, 3, -1, 1), (3, 12, 1, -1), (12, 12, -1, -1)):
        draw.line([(x0, y0), (x0 + dx * 3, y0)], fill=AREA_MARK)
        draw.line([(x0, y0), (x0, y0 + dy * 3)], fill=AREA_MARK)
        draw.point((x0 + dx, y0 + dy), fill=AREA_MARK_DIM)

    # 中央の光点（範囲の基準点）
    draw.rectangle([7, 7, 8, 8], fill=AREA_MARK)
    draw.point((7, 7), fill=(210, 250, 252, 255))
    return img


# --- ジングル装置（bgmjb:bgm_jingle）------------------------------------------
JINGLE_NOTE = (240, 214, 140, 255)
JINGLE_NOTE_EDGE = (120, 88, 36, 255)


def build_jingle_texture() -> Image.Image:
    """16x16。音符ブロックと同じ木の板に、真鍮の 8 分音符を 1 つ。"""
    rng = random.Random(20260916)
    img = Image.new("RGBA", (16, 16), WOOD_MID)
    draw = ImageDraw.Draw(img)
    wood_grain(draw, (0, 0, 16, 16), rng)
    draw.rectangle([0, 0, 15, 15], outline=WOOD_EDGE)

    # 音符: 符頭 + 符幹 + 符尾
    draw.ellipse([4, 9, 8, 12], fill=JINGLE_NOTE, outline=JINGLE_NOTE_EDGE)
    draw.line([(8, 3), (8, 10)], fill=JINGLE_NOTE)
    draw.line([(9, 3), (11, 6)], fill=JINGLE_NOTE)
    draw.point((8, 3), fill=(255, 244, 200, 255))
    return img


# --- 拡声器（bgmjb:bgm_broadcaster）-------------------------------------------
BROADCAST_HORN = (176, 178, 186, 255)
BROADCAST_HORN_DARK = (104, 106, 114, 255)
BROADCAST_WAVE = (240, 200, 110, 255)


def build_broadcaster_texture() -> Image.Image:
    """16x16。金属の枠にメガホンと電波。スピーカーと同じ枠色で仲間だと分かるようにする。"""
    img = Image.new("RGBA", (16, 16), SPEAKER_FRAME)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 15, 15], outline=SPEAKER_EDGE)
    draw.line([(1, 1), (14, 1)], fill=SPEAKER_FRAME_LIGHT)
    draw.line([(1, 1), (1, 14)], fill=SPEAKER_FRAME_LIGHT)
    for point in ((2, 2), (13, 2), (2, 13), (13, 13)):
        draw.point(point, fill=BRASS)

    # メガホン（左が口、右へ開く）
    draw.polygon([(3, 7), (3, 9), (7, 12), (7, 4)], fill=BROADCAST_HORN, outline=BROADCAST_HORN_DARK)
    draw.line([(4, 7), (4, 9)], fill=BROADCAST_HORN_DARK)

    # 電波（右へ 2 本）
    draw.arc([5, 3, 12, 13], start=300, end=60, fill=BROADCAST_WAVE)
    draw.arc([4, 1, 14, 15], start=305, end=55, fill=BROADCAST_WAVE)
    return img


# --- 選曲装置（bgmjb:bgm_selector）--------------------------------------------
# スピーカー・拡声器と同じ金属の枠色を使い、「音の機械の仲間」だと分かるようにする。
SELECTOR_VENT = (38, 38, 44, 255)
SELECTOR_SCREEN = (16, 34, 36, 255)
SELECTOR_SCREEN_LINE = AREA_MARK
SELECTOR_BTN_STOP = (206, 80, 68, 255)
SELECTOR_BTN_PLAY = (96, 200, 116, 255)
SELECTOR_BTN_NEXT = (240, 200, 110, 255)


def metal_case(draw) -> None:
    """スピーカー・拡声器と共通の金属枠（縁・光・四隅のビス）。16x16 前提。"""
    draw.rectangle([0, 0, 15, 15], outline=SPEAKER_EDGE)
    draw.line([(1, 1), (14, 1)], fill=SPEAKER_FRAME_LIGHT)
    draw.line([(1, 1), (1, 14)], fill=SPEAKER_FRAME_LIGHT)
    for point in ((2, 2), (13, 2), (2, 13), (13, 13)):
        draw.point(point, fill=BRASS)


def build_selector_texture() -> Image.Image:
    """16x16。選曲装置の側面・上下（正面以外の 5 面）。放熱スリットだけの素っ気ない面。"""
    img = Image.new("RGBA", (16, 16), SPEAKER_FRAME)
    draw = ImageDraw.Draw(img)
    metal_case(draw)
    for x in (5, 7, 9, 11):
        draw.line([(x, 4), (x, 11)], fill=SELECTOR_VENT)
    return img


def build_selector_front_texture() -> Image.Image:
    """16x16。選曲装置の正面。曲名の窓 + 3 つのボタン + 2 つのつまみ。

    ボタンの色は動作に揃えてある（赤=止める / 緑=鳴らす / 黄=次へ）。
    """
    img = Image.new("RGBA", (16, 16), SPEAKER_FRAME)
    draw = ImageDraw.Draw(img)
    metal_case(draw)

    # 曲名の窓
    draw.rectangle([3, 3, 12, 6], fill=SELECTOR_SCREEN, outline=SPEAKER_EDGE)
    draw.line([(4, 4), (8, 4)], fill=SELECTOR_SCREEN_LINE)
    draw.line([(4, 5), (10, 5)], fill=AREA_MARK_DIM)

    # ボタン 3 つ
    for x, color in ((3, SELECTOR_BTN_STOP), (7, SELECTOR_BTN_PLAY), (11, SELECTOR_BTN_NEXT)):
        draw.rectangle([x, 8, x + 1, 9], fill=color)
        draw.point((x, 8), fill=(255, 255, 255, 255))

    # つまみ 2 つ
    for x in (4, 10):
        draw.rectangle([x, 11, x + 1, 12], fill=KNOB)
        draw.point((x + 1, 12), fill=KNOB_DARK)
    return img


# --- 消音標（bgmjb:bgm_mute）--------------------------------------------------
# エリア標と同じ形（四隅の L 字 + 中央の印）で、色だけ赤。「範囲を指す標だが逆の働き」。
MUTE_BASE = (56, 44, 44, 255)
MUTE_BASE_LIGHT = (84, 68, 68, 255)
MUTE_EDGE = (28, 20, 20, 255)
MUTE_MARK = (226, 96, 84, 255)
MUTE_MARK_DIM = (132, 52, 46, 255)


def build_mute_texture() -> Image.Image:
    """16x16。向きを持たないブロックなので 6 面同じ。

    エリア標（青緑・中央に光点）の対。こちらは赤で、中央は光点ではなく横棒
    （「鳴らさない」の印）。並べたときに一目で逆だと分かることを優先した。
    """
    img = Image.new("RGBA", (16, 16), MUTE_BASE)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 15, 15], outline=MUTE_EDGE)
    draw.line([(1, 1), (14, 1)], fill=MUTE_BASE_LIGHT)
    draw.line([(1, 1), (1, 14)], fill=MUTE_BASE_LIGHT)

    # 四隅の L 字ブラケット（エリア標とまったく同じ座標）
    for x0, y0, dx, dy in ((3, 3, 1, 1), (12, 3, -1, 1), (3, 12, 1, -1), (12, 12, -1, -1)):
        draw.line([(x0, y0), (x0 + dx * 3, y0)], fill=MUTE_MARK)
        draw.line([(x0, y0), (x0, y0 + dy * 3)], fill=MUTE_MARK)
        draw.point((x0 + dx, y0 + dy), fill=MUTE_MARK_DIM)

    # 中央の横棒（消音の印）
    draw.rectangle([5, 7, 10, 8], fill=MUTE_MARK)
    draw.line([(5, 7), (10, 7)], fill=(252, 200, 190, 255))
    return img


# --- レコード棚（bgmjb:bgm_shelf・飾り）---------------------------------------
SHELF_SPINES = (
    (188, 74, 66, 255),
    (222, 196, 130, 255),
    (72, 122, 176, 255),
    (96, 160, 104, 255),
    (168, 112, 190, 255),
    (208, 140, 70, 255),
)


def build_shelf_texture() -> Image.Image:
    """16x16。棚板 1 枚で上下 2 段、レコードの背表紙が並んでいる面（側面 4 面）。"""
    rng = random.Random(20260930)
    img = Image.new("RGBA", (16, 16), WOOD_MID)
    draw = ImageDraw.Draw(img)
    wood_grain(draw, (0, 0, 16, 16), rng)

    for top, bottom in ((2, 6), (10, 14)):
        fill(draw, (2, top, 12, bottom - top + 1), WOOD_DARK)
        for i, x in enumerate(range(2, 14)):
            if x % 2 == 1:
                draw.line([(x, top), (x, bottom)], fill=WOOD_EDGE)
                continue
            color = SHELF_SPINES[(i // 2) % len(SHELF_SPINES)]
            draw.line([(x, top), (x, bottom)], fill=color)
            draw.point((x, top), fill=WOOD_EDGE)

    # 棚板と外枠
    draw.line([(1, 8), (14, 8)], fill=WOOD_LIGHT)
    draw.line([(1, 9), (14, 9)], fill=WOOD_DARK)
    draw.rectangle([0, 0, 15, 15], outline=WOOD_EDGE)
    return img


def build_shelf_top_texture() -> Image.Image:
    """16x16。レコード棚の天板・底板。木目だけ（背表紙が天面に出ると変なので分けた）。"""
    rng = random.Random(20260931)
    img = Image.new("RGBA", (16, 16), WOOD_MID)
    draw = ImageDraw.Draw(img)
    wood_grain(draw, (0, 0, 16, 16), rng)
    draw.rectangle([0, 0, 15, 15], outline=WOOD_EDGE)
    draw.rectangle([2, 2, 13, 13], outline=WOOD_DARK)
    return img


# --- アンプ（bgmjb:bgm_amp・飾り）---------------------------------------------
AMP_TOLEX = (44, 36, 32, 255)
AMP_TOLEX_EDGE = (22, 18, 16, 255)
AMP_PANEL = (120, 96, 52, 255)
AMP_CLOTH = (78, 68, 58, 255)
AMP_CLOTH_DARK = (56, 48, 42, 255)


def build_amp_texture() -> Image.Image:
    """16x16。上にコントロールパネル、下にサランネット。6 面同じ（飾りなので向き無し）。"""
    img = Image.new("RGBA", (16, 16), AMP_TOLEX)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 15, 15], outline=AMP_TOLEX_EDGE)

    # コントロールパネルとつまみ 4 つ
    draw.rectangle([2, 2, 13, 4], fill=AMP_PANEL, outline=AMP_TOLEX_EDGE)
    for x in (4, 7, 10, 12):
        draw.point((x, 3), fill=KNOB)

    # サランネット（市松の織り）
    for y in range(7, 14):
        for x in range(2, 14):
            draw.point((x, y), fill=AMP_CLOTH if (x + y) % 2 == 0 else AMP_CLOTH_DARK)
    draw.rectangle([2, 7, 13, 13], outline=AMP_TOLEX_EDGE)

    # 四隅の金具
    for point in ((1, 1), (14, 1), (1, 14), (14, 14)):
        draw.point(point, fill=BRASS)
    return img


# --- スタンドマイク（bgmjb:bgm_mic・飾り）-------------------------------------
MIC_BG = (36, 38, 44, 255)
MIC_BG_EDGE = (20, 21, 25, 255)
MIC_STAND = (150, 152, 160, 255)
MIC_STAND_DARK = (96, 98, 106, 255)
MIC_HEAD = (86, 88, 96, 255)
MIC_MESH = (170, 172, 180, 255)


def build_mic_texture() -> Image.Image:
    """16x16。暗い背景に銀のスタンドとマイク。6 面同じ（飾りなので向き無し）。"""
    img = Image.new("RGBA", (16, 16), MIC_BG)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 15, 15], outline=MIC_BG_EDGE)

    # 台座 -> 支柱 -> マイクの胴 -> 網の球、と下から順に細くしていく。
    # 各段の幅を変えないと、ふちがつながって脚付きグラスのように見えてしまう。
    draw.rectangle([4, 13, 11, 14], fill=MIC_STAND_DARK)
    draw.line([(5, 13), (10, 13)], fill=MIC_STAND)
    draw.rectangle([7, 9, 8, 12], fill=MIC_STAND)
    draw.line([(8, 9), (8, 12)], fill=MIC_STAND_DARK)

    # マイクの胴（支柱より太く、球より細い）
    draw.rectangle([6, 6, 9, 9], fill=MIC_STAND_DARK, outline=MIC_BG_EDGE)

    # 網の球
    draw.ellipse([4, 1, 10, 7], fill=MIC_HEAD, outline=MIC_BG_EDGE)
    for y in (3, 5):
        draw.line([(5, y), (9, y)], fill=MIC_MESH)
    draw.point((5, 2), fill=(230, 232, 240, 255))
    return img


# --- 曲名表示エンティティ（bgmjb:bgm_label）------------------------------------


def build_blank_texture() -> Image.Image:
    """完全に透明な 1x1。曲名表示は名札だけを見せたいので、実体は描かない。

    `bgm_label.geo.json` は cube が 0 個なので、この絵は一度もサンプルされない。
    それでも RP の client_entity が textures を要求するため 1 枚必要。
    """
    return Image.new("RGBA", (1, 1), (0, 0, 0, 0))


# --- BGMディスク（bgmjb:bgm_disc）のアイコン ----------------------------------
DISC_VINYL = (28, 26, 32, 255)
DISC_VINYL_EDGE = (14, 13, 16, 255)
DISC_GROOVE = (62, 58, 70, 255)
DISC_LABEL = (188, 74, 66, 255)
DISC_LABEL_LIGHT = (232, 128, 112, 255)


def build_disc_icon() -> Image.Image:
    """16x16 のアイテムアイコン。レコード盤 + 中央のラベル。

    リモコンと同じく item_texture.json 側で参照する（terrain とはアトラスが別）。
    """
    img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    draw.ellipse([1, 1, 14, 14], fill=DISC_VINYL, outline=DISC_VINYL_EDGE)
    # 溝（左上からの光が当たっている側だけ）
    draw.arc([3, 3, 12, 12], start=170, end=310, fill=DISC_GROOVE)

    # ラベル（中心穴は 7,7-8,8 の 2x2 = 16px のちょうど真ん中）
    draw.ellipse([5, 5, 10, 10], fill=DISC_LABEL)
    draw.point((6, 6), fill=DISC_LABEL_LIGHT)
    draw.rectangle([7, 7, 8, 8], fill=DISC_VINYL_EDGE)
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


def load_pack_icon() -> Image.Image:
    """パックアイコン(128x128)。Blender で描いた立体の絵(tools/art/pack_icon.png)をそのまま使う。"""
    return Image.open(ROOT / "tools" / "art" / "pack_icon.png")


def main() -> None:
    blocks = RP / "textures" / "blocks"
    blocks.mkdir(parents=True, exist_ok=True)

    # style 0 が今までと 1px も違わないことを、書き出す前に確かめる。
    wood = build_atlas(WOOD)
    digest = hashlib.sha256(wood.tobytes()).hexdigest()
    if digest != WOOD_ATLAS_SHA256:
        raise SystemExit(
            "bgmjb_jukebox.png (bgmjb:style 0) の見た目が変わっています。\n"
            f"  期待 {WOOD_ATLAS_SHA256}\n  実際 {digest}\n"
            "WOOD パレットか描画順を戻すか、意図した変更なら WOOD_ATLAS_SHA256 を更新してください。"
        )

    for name, palette in JUKEBOX_STYLES:
        out = blocks / f"{name}.png"
        (wood if palette is WOOD else build_atlas(palette)).save(out)
        print(f"wrote {out.relative_to(ROOT)}")

    extra_blocks = (
        ("bgmjb_speaker", build_speaker_texture),
        ("bgmjb_area", build_area_texture),
        ("bgmjb_jingle", build_jingle_texture),
        ("bgmjb_broadcaster", build_broadcaster_texture),
        ("bgmjb_selector", build_selector_texture),
        ("bgmjb_selector_front", build_selector_front_texture),
        ("bgmjb_mute", build_mute_texture),
        ("bgmjb_shelf", build_shelf_texture),
        ("bgmjb_shelf_top", build_shelf_top_texture),
        ("bgmjb_amp", build_amp_texture),
        ("bgmjb_mic", build_mic_texture),
    )
    for name, build in extra_blocks:
        out = blocks / f"{name}.png"
        check_digest(name, build()).save(out)
        print(f"wrote {out.relative_to(ROOT)}")

    entity = RP / "textures" / "entity"
    entity.mkdir(parents=True, exist_ok=True)
    out_blank = entity / "bgmjb_blank.png"
    check_digest("bgmjb_blank", build_blank_texture()).save(out_blank)
    print(f"wrote {out_blank.relative_to(ROOT)}")

    items = RP / "textures" / "items"
    items.mkdir(parents=True, exist_ok=True)

    out_remote = items / "bgmjb_remote.png"
    build_remote_icon().save(out_remote)
    print(f"wrote {out_remote.relative_to(ROOT)}")

    out_disc = items / "bgmjb_disc.png"
    build_disc_icon().save(out_disc)
    print(f"wrote {out_disc.relative_to(ROOT)}")

    for pack in (BP, RP):
        icon = pack / "pack_icon.png"
        load_pack_icon().save(icon)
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
