"""Пошук зображень для новини: персонаж/продукт по центру та логотип гри або компанії."""
import io
import re

import requests
from PIL import Image

from steam import CDN, STORE

UA = {"User-Agent": "Mozilla/5.0 (news-bot; contact via github)"}


def _img(url: str) -> Image.Image | None:
    if not url:
        return None
    try:
        r = requests.get(url, headers=UA, timeout=30)
        r.raise_for_status()
        im = Image.open(io.BytesIO(r.content))
        im.load()
        return im
    except Exception:
        return None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def steam_app(name: str) -> int | None:
    if not name:
        return None
    try:
        r = requests.get(f"{STORE}/api/storesearch/", params={"term": name, "cc": "ua", "l": "english"},
                         headers=UA, timeout=20)
        items = r.json().get("items", [])
    except Exception:
        return None
    want = _norm(name)
    for it in items:
        if _norm(it.get("name", "")) == want:
            return it["id"]
    for it in items:
        n = _norm(it.get("name", ""))
        if want and (n.startswith(want) or want.startswith(n)):
            return it["id"]
    return None


def company_logo(name: str) -> Image.Image | None:
    """Логотип компанії з Вікіданих (властивість P154), відмальований Commons у PNG."""
    if not name:
        return None
    try:
        r = requests.get("https://www.wikidata.org/w/api.php", headers=UA, timeout=20, params={
            "action": "wbsearchentities", "search": name, "language": "en", "type": "item",
            "limit": 5, "format": "json"})
        ids = [x["id"] for x in r.json().get("search", [])]
        if not ids:
            return None
        r = requests.get("https://www.wikidata.org/w/api.php", headers=UA, timeout=20, params={
            "action": "wbgetentities", "ids": "|".join(ids), "props": "claims", "format": "json"})
        ents = r.json().get("entities", {})
        for i in ids:
            claims = ents.get(i, {}).get("claims", {})
            if "P154" in claims:
                file = claims["P154"][0]["mainsnak"]["datavalue"]["value"]
                url = f"https://commons.wikimedia.org/wiki/Special:FilePath/{file.replace(' ', '_')}?width=900"
                return _img(url)
    except Exception as e:
        print(f"Логотип {name}: {e}")
    return None


def pick(post: dict, og_image: str) -> dict:
    """Варіанти центрального зображення та логотип. Повертає URL-и, щоб превʼю можна було перемикати."""
    game = (post.get("game") or "").strip()
    appid = steam_app(game) if game else None
    subjects = []  # (url, is_character)
    if appid:
        subjects += [(f"{CDN}/{appid}/library_hero.jpg", True),
                     (f"{CDN}/{appid}/library_600x900_2x.jpg", True),
                     (f"{CDN}/{appid}/library_600x900.jpg", True)]
    if og_image:
        subjects.append((og_image, not bool(post.get("product")) and bool(appid)))
    return {"appid": appid, "subjects": subjects,
            "game_logo": f"{CDN}/{appid}/logo.png" if appid else "",
            "company": post.get("company") or ""}


def load_logo(media: dict) -> Image.Image | None:
    logo = _img(media.get("game_logo", ""))
    if logo is None and media.get("company"):
        logo = company_logo(media["company"])
    return logo


def load_subject(media: dict, idx: int):
    """(зображення, чи це персонаж, чи вдалося вирізати). Пробує варіанти, починаючи з idx."""
    from news.visual import cutout
    subs = media.get("subjects", [])
    for k in range(len(subs)):
        url, character = subs[(idx + k) % len(subs)]
        im = _img(url)
        if im is None:
            continue
        cut = cutout(im)
        if cut is not None:
            return cut, character, True
        return im, character, False
    return None, False, False
