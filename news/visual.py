"""Картинка для новини: фон користувача, головний обʼєкт по центру, логотип справа зверху."""
import io
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter, ImageOps

ASSETS = Path(__file__).parent / "assets"
W, H = 1600, 1016  # фон 2160×1371, зменшений із тим самим співвідношенням сторін

_session = None


def _rembg():
    global _session
    if _session is None:
        from rembg import new_session
        _session = new_session("isnet-general-use")
    return _session


def cutout(img: Image.Image) -> Image.Image | None:
    """Вирізає головний обʼєкт (персонаж, продукт). None, якщо нічого путнього не знайшлося."""
    import cv2
    from rembg import remove
    src = img.convert("RGB")
    src.thumbnail((1400, 1400), Image.LANCZOS)
    out = remove(src, session=_rembg())
    a = np.asarray(out.getchannel("A"))
    # Напівпрозорі шматки роблять персонажа «примарним» — бінаризуємо й згладжуємо край
    solid = (a > 60).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(solid)
    if n <= 1:
        return None
    areas = stats[1:, cv2.CC_STAT_AREA]
    keep = np.zeros_like(solid)
    biggest = areas.max()
    for i, area in enumerate(areas, start=1):
        if area >= biggest * 0.15:  # головний обʼєкт і великі шматки поруч
            keep[lab == i] = 1
    if keep.sum() < 0.03 * solid.size:
        return None
    # Заповнюємо дірки всередині обʼєкта
    ff = keep.copy() * 255
    if ff[0, 0] == 0:
        h, w = ff.shape
        fm = np.zeros((h + 2, w + 2), np.uint8)
        cv2.floodFill(ff, fm, (0, 0), 255)
        keep = np.maximum(keep * 255, 255 - ff)
    else:
        keep = keep * 255
    mask = cv2.GaussianBlur(keep.astype(np.uint8), (0, 0), 1.2)
    rgba = src.convert("RGBA")
    rgba.putalpha(Image.fromarray(mask.astype("uint8")))
    box = rgba.getbbox()
    return rgba.crop(box) if box else None


def _is_dark(logo: Image.Image) -> bool:
    arr = np.asarray(logo.convert("RGBA")).astype(float)
    alpha = arr[..., 3] > 40
    if not alpha.any():
        return False
    lum = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2])[alpha]
    return lum.mean() < 90


def _white(logo: Image.Image) -> Image.Image:
    white = Image.new("RGBA", logo.size, (255, 255, 255, 0))
    white.putalpha(logo.getchannel("A"))
    return white


def _shadow(subject: Image.Image, blur=28, opacity=0.55) -> Image.Image:
    pad = blur * 3
    sh = Image.new("RGBA", (subject.width + pad * 2, subject.height + pad * 2), (0, 0, 0, 0))
    a = subject.getchannel("A").point(lambda v: int(v * opacity))
    black = Image.new("RGBA", subject.size, (0, 0, 0, 255))
    black.putalpha(a)
    sh.alpha_composite(black, (pad, pad))
    return sh.filter(ImageFilter.GaussianBlur(blur)), pad


def _card(img: Image.Image) -> Image.Image:
    """Якщо вирізати не вдалося — показуємо картинку закругленою карткою з рамкою."""
    from PIL import ImageDraw
    img = img.convert("RGB")
    w, h = int(W * 0.66), int(H * 0.66)
    img = ImageOps.fit(img, (w, h), Image.LANCZOS).convert("RGBA")
    s = 4
    m = Image.new("L", (w * s, h * s), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w * s - 1, h * s - 1), 40 * s, fill=255)
    img.putalpha(m.resize((w, h), Image.LANCZOS))
    b = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
    ImageDraw.Draw(b).rounded_rectangle((0, 0, w * s - 1, h * s - 1), 40 * s,
                                        outline=(255, 255, 255, 38), width=2 * s)
    img.alpha_composite(b.resize((w, h), Image.LANCZOS))
    return img


def compose(subject: Image.Image | None, logo: Image.Image | None, character: bool,
            cut: bool = True) -> bytes:
    bg = Image.open(ASSETS / "background.png").convert("RGBA")
    canvas = ImageOps.fit(bg, (W, H), Image.LANCZOS)

    if subject is not None and not cut:
        card = _card(subject)
        x, y = (W - card.width) // 2, (H - card.height) // 2
        sh, pad = _shadow(card, blur=30, opacity=0.6)
        canvas.alpha_composite(sh, (x - pad, y - pad + 16))
        canvas.alpha_composite(card, (x, y))
        subject = None

    if subject is not None:
        subject = subject.convert("RGBA")
        if character:
            # Персонаж: великий, стоїть від нижнього краю
            s = min(H * 0.92 / subject.height, W * 0.62 / subject.width)
        else:
            # Продукт: по центру, з повітрям навколо
            s = min(H * 0.66 / subject.height, W * 0.58 / subject.width)
        subject = subject.resize((max(1, int(subject.width * s)), max(1, int(subject.height * s))),
                                 Image.LANCZOS)
        x = (W - subject.width) // 2
        y = H - subject.height if character else (H - subject.height) // 2
        sh, pad = _shadow(subject)
        canvas.alpha_composite(sh, (x - pad + 10, y - pad + 18))
        canvas.alpha_composite(subject, (x, y))

    if logo is not None:
        logo = logo.convert("RGBA")
        box = logo.getbbox()
        if box:
            logo = logo.crop(box)
        if _is_dark(logo):
            logo = _white(logo)
        s = min(W * 0.2 / logo.width, H * 0.13 / logo.height)
        logo = logo.resize((max(1, int(logo.width * s)), max(1, int(logo.height * s))), Image.LANCZOS)
        m = int(W * 0.045)
        sh, pad = _shadow(logo, blur=12, opacity=0.6)
        canvas.alpha_composite(sh, (W - m - logo.width - pad, m - pad + 4))
        canvas.alpha_composite(logo, (W - m - logo.width, m))

    buf = io.BytesIO()
    canvas.convert("RGB").save(buf, "JPEG", quality=92)
    return buf.getvalue()
