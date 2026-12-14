"""Рендер карточки поста по шаблону из Figma (фрейм «Ilg Plus», 1080×1080).

Слои:
  template/background.png  — фон шаблона (красные лучи, шум, логотип)
  template/cover_mask.png  — форма обложки с вырезом под логотип
Поверх кладутся обложка, два скриншота и плашка скидки.
"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).parent
TPL = ROOT / "template"
FONT_DIRS = [ROOT / "fonts"]

# Геометрия из Figma (px)
COVER = (30, 30, 1020, 563)
SHOT1 = (30, 623, 624, 428)
SHOT2 = (684, 623, 366, 428)
SHOT_RADIUS = 40
SHOT_BORDER = (255, 255, 255, 38)  # #ffffff26

RED = (254, 0, 47)  # #fe002f
BADGE_RIGHT, BADGE_BOTTOM = 1080 - 58, 1080 - 507
BADGE_RADIUS, BADGE_GAP = 20, 22
BADGE_PAD = (20, 10, 10, 10)  # left, top, right, bottom
BOX_RADIUS, BOX_PAD, BOX_GAP = 10, 10, 11
SIZE_PCT, SIZE_OLD, SIZE_NEW = 70.692, 26.509, 53.019


def _font(size: float) -> ImageFont.FreeTypeFont:
    for name in ("e-Ukraine-Bold.otf", "e-Ukraine-Bold.ttf", "fallback-bold.ttf"):
        for d in FONT_DIRS:
            p = d / name
            if p.exists():
                return ImageFont.truetype(str(p), round(size))
    raise FileNotFoundError("Нет шрифта в fonts/")


def _cover_fit(img: Image.Image, w: int, h: int) -> Image.Image:
    return ImageOps.fit(img.convert("RGB"), (w, h), Image.LANCZOS, centering=(0.5, 0.5))


def _rounded_mask(w, h, r, scale=4):
    m = Image.new("L", (w * scale, h * scale), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w * scale - 1, h * scale - 1), r * scale, fill=255)
    return m.resize((w, h), Image.LANCZOS)


def _text_box(font, text):
    """Габариты по капителям (как text-box-trim в Figma): ширина и высота цифр."""
    l, t, r, b = font.getbbox(text, anchor="ls")
    cap = -font.getbbox("0", anchor="ls")[1]
    return r - l, cap, l


def _draw_badge(canvas: Image.Image, pct: str, old: str, new: str):
    f_pct, f_old, f_new = _font(SIZE_PCT), _font(SIZE_OLD), _font(SIZE_NEW)
    pw, ph, pl = _text_box(f_pct, pct)
    ow, oh, ol = _text_box(f_old, old)
    nw, nh, nl = _text_box(f_new, new)

    box_w = max(ow, nw) + BOX_PAD * 2
    box_h = oh + BOX_GAP + nh + BOX_PAD * 2
    pad_l, pad_t, pad_r, pad_b = BADGE_PAD
    badge_h = max(ph, box_h) + pad_t + pad_b
    badge_w = pad_l + pw + BADGE_GAP + box_w + pad_r
    x0, y0 = BADGE_RIGHT - badge_w, BADGE_BOTTOM - badge_h

    s = 4  # суперсэмплинг для гладких углов
    layer = Image.new("RGBA", (badge_w * s, badge_h * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle((0, 0, badge_w * s - 1, badge_h * s - 1), BADGE_RADIUS * s, fill=RED)
    bx = (pad_l + pw + BADGE_GAP) * s
    by = (badge_h - box_h) // 2 * s
    d.rounded_rectangle((bx, by, bx + box_w * s - 1, by + box_h * s - 1), BOX_RADIUS * s, fill="white")
    layer = layer.resize((badge_w, badge_h), Image.LANCZOS)
    d = ImageDraw.Draw(layer)

    # «-90%»
    d.text((pad_l - pl, (badge_h + ph) / 2), pct, font=f_pct, fill="white", anchor="ls")
    # старая цена, перечёркнутая
    bx, by = bx // s, by // s
    ox = bx + (box_w - ow) / 2 - ol
    oy = by + BOX_PAD + oh
    d.text((ox, oy), old, font=f_old, fill=(30, 30, 30), anchor="ls")
    line_y = oy - oh * 0.42
    d.line((ox + ol, line_y, ox + ol + ow, line_y), fill=(30, 30, 30), width=2)
    # новая цена
    nx = bx + (box_w - nw) / 2 - nl
    ny = oy + BOX_GAP + nh
    d.text((nx, ny), new, font=f_new, fill=RED, anchor="ls")

    canvas.alpha_composite(layer, (x0, y0))


def _paste_shot(canvas, img, box):
    x, y, w, h = box
    shot = _cover_fit(img, w, h).convert("RGBA")
    mask = _rounded_mask(w, h, SHOT_RADIUS)
    border = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    s = 4
    b = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
    ImageDraw.Draw(b).rounded_rectangle((0, 0, w * s - 1, h * s - 1), SHOT_RADIUS * s,
                                        outline=SHOT_BORDER, width=s)
    border = b.resize((w, h), Image.LANCZOS)
    shot.alpha_composite(border)
    canvas.paste(shot, (x, y), mask)


LOGO_CENTER = (58, 59)   # центр місця під логотип у вирізі обкладинки
LOGO_SIZE = 60
SHADE_CORE, SHADE_EDGE = 44, 78  # радіуси затемнення під логотипом


def _shade(canvas):
    """Темна м'яка пляма під логотипом: перекриває старий логотип шаблону й дає контраст."""
    import numpy as np
    w, h = canvas.size
    yy, xx = np.mgrid[0:h, 0:w]
    d = np.hypot(xx - LOGO_CENTER[0], yy - LOGO_CENTER[1])
    a = np.clip((SHADE_EDGE - d) / (SHADE_EDGE - SHADE_CORE), 0, 1) ** 1.5
    layer = Image.new("RGBA", (w, h), (8, 2, 3, 0))
    layer.putalpha(Image.fromarray((a * 245).astype("uint8")))
    canvas.alpha_composite(layer)


def _paste_logo(canvas):
    logo = Image.open(TPL / "logo.png").convert("RGBA")
    s = LOGO_SIZE / max(logo.size)
    logo = logo.resize((round(logo.width * s), round(logo.height * s)), Image.LANCZOS)
    canvas.alpha_composite(logo, (LOGO_CENTER[0] - logo.width // 2, LOGO_CENTER[1] - logo.height // 2))


def render(cover: Image.Image, shot1: Image.Image, shot2: Image.Image,
           discount: int, old_price: int, new_price: int) -> Image.Image:
    canvas = Image.open(TPL / "background.png").convert("RGBA")
    _shade(canvas)
    x, y, w, h = COVER
    mask = Image.open(TPL / "cover_mask.png").convert("L")
    canvas.paste(_cover_fit(cover, w, h), (x, y), mask)
    _paste_shot(canvas, shot1, SHOT1)
    _paste_shot(canvas, shot2, SHOT2)
    _draw_badge(canvas, f"-{discount}%", f"{old_price}₴", f"{new_price}₴")
    _paste_logo(canvas)
    return canvas.convert("RGB")
