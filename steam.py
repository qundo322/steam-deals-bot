"""Поиск скидок в Steam (регион UA) и сбор материалов для поста."""
import io
import math
import re
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from PIL import Image

STORE = "https://store.steampowered.com"
CDN = "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps"
KYIV = ZoneInfo("Europe/Kyiv")

S = requests.Session()
S.headers["User-Agent"] = "Mozilla/5.0 (steam-deals-bot)"
S.cookies.update({"birthtime": "0", "lastagecheckage": "1-0-1990",
                  "wants_mature_content": "1", "Steam_Language": "english"})

MONTHS_UA = ["січня", "лютого", "березня", "квітня", "травня", "червня", "липня",
             "серпня", "вересня", "жовтня", "листопада", "грудня"]
MONTHS_EN = ["january", "february", "march", "april", "may", "june", "july",
             "august", "september", "october", "november", "december"]


@dataclass
class Deal:
    appid: int
    name: str
    discount: int = 0
    review_percent: int = 0
    reviews: int = 0
    old_price: str = ""
    new_price: str = ""
    currency_sign: str = "₴"
    description: str = ""
    description_lang_ok: bool = False
    developers: list = field(default_factory=list)
    genres: list = field(default_factory=list)
    screenshots: list = field(default_factory=list)
    covers: list = field(default_factory=list)  # варианты обложки, см. cover_image()
    ends_at: int | None = None  # unix-время конца скидки
    kind: str = "good"  # first / record / good — см. itad.py
    coop: list | None = None  # види кооперативу; None — невідомо

    @property
    def url(self):
        return f"{STORE}/app/{self.appid}/"

    @property
    def score(self):
        return self.discount + 10 * math.log10(max(self.reviews, 1)) + self.review_percent / 10

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in d.items() if k in known})


def _get(url, **kw):
    for attempt in range(3):
        r = S.get(url, timeout=30, **kw)
        if r.status_code == 429:
            time.sleep(30 * (attempt + 1))
            continue
        r.raise_for_status()
        return r
    r.raise_for_status()
    return r


def search_specials(pages=5):
    """Список игр со скидкой, отсортированный по отзывам (сначала популярные)."""
    found = []
    for page in range(pages):
        r = _get(f"{STORE}/search/results/", params={
            "query": "", "start": page * 100, "count": 100, "specials": 1, "infinite": 1,
            "cc": "ua", "l": "english", "category1": 998, "sort_by": "Reviews_DESC",
        })
        html = r.json().get("results_html", "")
        soup = BeautifulSoup(html, "html.parser")
        rows = soup.select("a.search_result_row")
        if not rows:
            break
        for row in rows:
            appid = row.get("data-ds-appid", "")
            if not appid.isdigit():  # бандлы и пакеты пропускаем
                continue
            name_el = row.select_one(".title")
            disc_el = row.select_one("[data-discount]")
            discount = int(disc_el["data-discount"]) if disc_el and disc_el["data-discount"].isdigit() else 0
            if not discount:
                m = re.search(r"-(\d+)%", row.get_text(" "))
                discount = int(m.group(1)) if m else 0
            pct, count = 0, 0
            rev = row.select_one(".search_review_summary")
            if rev:
                tip = rev.get("data-tooltip-html", "")
                m = re.search(r"(\d+)% of the ([\d,]+) user reviews", tip)
                if m:
                    pct, count = int(m.group(1)), int(m.group(2).replace(",", ""))
            found.append(Deal(appid=int(appid), name=name_el.get_text(strip=True) if name_el else appid,
                              discount=discount, review_percent=pct, reviews=count))
        time.sleep(1)
    return found


def _money(cents: int) -> str:
    return f"{cents // 100}" if cents % 100 == 0 else f"{cents / 100:.2f}".replace(".", ",")


def _cyrillic_uk(text: str) -> bool:
    letters = re.findall(r"[A-Za-zА-Яа-яЁёІіЇїЄєҐґ]", text)
    if not letters:
        return False
    cyr = sum(1 for c in letters if re.match(r"[А-Яа-яЁёІіЇїЄєҐґ]", c))
    return cyr / len(letters) > 0.6 and bool(re.search(r"[іїєґІЇЄҐ]", text))


def enrich(deal: Deal) -> Deal | None:
    """Подробности игры: цены в UAH, описание, скриншоты, обложки, конец скидки."""
    r = _get(f"{STORE}/api/appdetails", params={"appids": deal.appid, "cc": "ua", "l": "ukrainian"})
    data = (r.json().get(str(deal.appid)) or {})
    if not data.get("success"):
        return None
    d = data["data"]
    if d.get("type") != "game":
        return None
    po = d.get("price_overview") or {}
    if not po:
        return None
    deal.name = d.get("name", deal.name)
    deal.discount = po.get("discount_percent", deal.discount)
    deal.old_price, deal.new_price = _money(po["initial"]), _money(po["final"])
    deal.currency_sign = {"UAH": "₴", "USD": "$", "EUR": "€"}.get(po.get("currency"), "₴")
    desc = BeautifulSoup(d.get("short_description", ""), "html.parser").get_text(" ", strip=True)
    deal.description = desc
    deal.description_lang_ok = _cyrillic_uk(desc)
    deal.developers = d.get("developers", [])
    deal.genres = [g["description"] for g in d.get("genres", [])]
    cats = {c.get("id") for c in d.get("categories", [])}
    deal.coop = [name for cid, name in ((38, "онлайн"), (39, "на одному екрані"), (48, "по локальній мережі"))
                 if cid in cats]
    if not deal.coop and 9 in cats:
        deal.coop = ["є"]
    deal.screenshots = [s["path_full"] for s in d.get("screenshots", [])]
    deal.covers = ["hero_logo", f"{CDN}/{deal.appid}/capsule_616x353.jpg", d.get("header_image", "")]
    html = store_page(deal.appid)
    if uses_ai(html):
        print(f"Пропускаю {deal.name}: гра використовує ШІ-контент")
        return None
    deal.ends_at = sale_end(deal.appid, html)
    return deal


AI_MARKERS = ("AI Generated Content Disclosure", "AI-generated content", "uses AI generated content")


def store_page(appid: int) -> str:
    try:
        return _get(f"{STORE}/app/{appid}/", params={"cc": "ua", "l": "english"}).text
    except requests.RequestException:
        return ""


def uses_ai(html: str) -> bool:
    """Steam показує розділ «AI Generated Content Disclosure», якщо розробник заявив про ШІ-контент."""
    return any(m.lower() in html.lower() for m in AI_MARKERS)


def sale_end(appid: int, html: str | None = None) -> int | None:
    html = store_page(appid) if html is None else html
    if not html:
        return None
    m = re.search(r"InitDailyDealTimer\(\s*\$\w+,\s*(\d{9,})", html)
    if m:
        return int(m.group(1))
    m = re.search(r"Offer ends\s+(\d{1,2})\s+([A-Za-z]+)", html) or \
        re.search(r"Offer ends\s+([A-Za-z]+)\s+(\d{1,2})", html)
    if not m:
        return None
    a, b = m.groups()
    day, month = (a, b) if a.isdigit() else (b, a)
    if month.lower() not in MONTHS_EN:
        return None
    now = datetime.now(KYIV)
    dt = datetime(now.year, MONTHS_EN.index(month.lower()) + 1, int(day), 20, 0, tzinfo=KYIV)
    if dt < now.replace(hour=0, minute=0):
        dt = dt.replace(year=now.year + 1)
    return int(dt.timestamp())


def ends_text(ts: int | None) -> str:
    if not ts:
        return ""
    dt = datetime.fromtimestamp(ts, KYIV)
    return f"{dt.day} {MONTHS_UA[dt.month - 1]}"


def fetch_image(url: str) -> Image.Image:
    r = _get(url)
    img = Image.open(io.BytesIO(r.content))
    img.load()
    return img


def cover_image(deal: Deal, idx: int) -> Image.Image:
    """Обложка по индексу варианта; если вариант недоступен — следующий."""
    n = len(deal.covers)
    for k in range(n):
        variant = deal.covers[(idx + k) % n]
        try:
            if variant == "hero_logo":
                return _hero_with_logo(deal.appid)
            if variant:
                return fetch_image(variant)
        except Exception:
            continue
    raise RuntimeError(f"Нет обложки для {deal.appid}")


def _hero_with_logo(appid: int) -> Image.Image:
    """Широкий арт из библиотеки Steam + логотип игры сверху по центру."""
    from PIL import ImageOps
    hero = fetch_image(f"{CDN}/{appid}/library_hero.jpg").convert("RGB")
    logo = fetch_image(f"{CDN}/{appid}/logo.png").convert("RGBA")
    W, H = 2040, 1126  # 2× от области обложки 1020×563
    canvas = ImageOps.fit(hero, (W, H), Image.LANCZOS).convert("RGBA")
    scale = min(W * 0.55 / logo.width, H * 0.32 / logo.height)
    logo = logo.resize((int(logo.width * scale), int(logo.height * scale)), Image.LANCZOS)
    canvas.alpha_composite(logo, ((W - logo.width) // 2, int(H * 0.08)))
    return canvas.convert("RGB")


KIND_PRIORITY = {"first": 2, "record": 1, "good": 0}


def scan(min_discount, min_special, min_review, min_reviews, skip_ids, cache, max_new=25):
    """Швидкий прохід по знижках без деталей гри. Тип знижки кешується на добу,
    щоб не питати IsThereAnyDeal кожні 5 хвилин про ті самі ігри."""
    from itad import classify
    now = time.time()
    low = min(min_discount, min_special)
    found = [d for d in search_specials()
             if d.discount >= low and d.review_percent >= min_review
             and d.reviews >= min_reviews and str(d.appid) not in skip_ids]
    found.sort(key=lambda d: d.score, reverse=True)
    result, asked = [], 0
    for d in found[:60]:
        c = cache.get(str(d.appid))
        if c and c.get("discount") == d.discount and now - c.get("t", 0) < 86400:
            d.kind = c["kind"]
        else:
            if asked >= max_new:
                continue
            d.kind = classify(d.appid, d.discount)
            cache[str(d.appid)] = {"t": int(now), "kind": d.kind, "discount": d.discount}
            asked += 1
            time.sleep(0.3)
        need = min_special if d.kind in ("first", "record") else min_discount
        if d.discount >= need:
            result.append(d)
    for k in [k for k, v in cache.items() if now - v.get("t", 0) > 3 * 86400]:
        del cache[k]
    return result


def prepare(d: Deal) -> Deal | None:
    """Повні дані гри для посту; None, якщо знижка вже неактуальна або бракує скріншотів."""
    kind = d.kind
    try:
        full = enrich(d)
    except requests.RequestException as e:
        print(f"appdetails {d.appid}: {e}")
        return None
    time.sleep(1)
    if not full or not full.discount or len(full.screenshots) < 2:
        return None
    full.kind = kind
    return full
