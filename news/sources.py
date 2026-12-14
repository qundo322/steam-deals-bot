"""Новини з RSS ігрових і технологічних сайтів (англійською та українською)."""
import calendar
import os
import re
import time
from dataclasses import asdict, dataclass

import feedparser
import requests
from bs4 import BeautifulSoup

FEEDS = {
    # Ігри, англійською
    "PC Gamer": "https://www.pcgamer.com/rss/",
    "Eurogamer": "https://www.eurogamer.net/feed",
    "Rock Paper Shotgun": "https://www.rockpapershotgun.com/feed/news",
    "GameSpot": "https://www.gamespot.com/feeds/news/",
    "IGN": "https://feeds.feedburner.com/ign/games-all",
    "VGC": "https://www.videogameschronicle.com/feed/",
    # Технології, англійською
    "The Verge": "https://www.theverge.com/rss/index.xml",
    "Engadget": "https://www.engadget.com/rss.xml",
    # Українською
    "ITC.ua": "https://itc.ua/feed/",
    "Mezha": "https://mezha.media/feed/",
    "PlayUA": "https://playua.net/feed/",
    "Gameplay.ua": "https://gameplay.ua/feed/",
}

UA = {"User-Agent": "Mozilla/5.0 (news-bot)"}
STOP = set("the a an of to in on for and or with is are was be by from at as its it this that "
           "new how why what will can has have after over into about their your you".split())


@dataclass
class Item:
    source: str
    title: str
    link: str
    summary: str
    published: float
    image: str = ""

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


def feeds():
    extra = os.getenv("NEWS_FEEDS", "").strip()
    if not extra:
        return FEEDS
    out = {}
    for part in extra.split(","):
        name, _, url = part.partition("=")
        if url:
            out[name.strip()] = url.strip()
    return out or FEEDS


def _image(entry) -> str:
    for key in ("media_content", "media_thumbnail"):
        for m in entry.get(key, []) or []:
            if m.get("url"):
                return m["url"]
    for l in entry.get("links", []):
        if l.get("type", "").startswith("image/"):
            return l.get("href", "")
    return ""


def fetch(max_age_hours=12):
    now = time.time()
    items = []
    for name, url in feeds().items():
        try:
            r = requests.get(url, headers=UA, timeout=20)
            parsed = feedparser.parse(r.content)
        except Exception as e:
            print(f"RSS {name}: {e}")
            continue
        for e in parsed.entries[:40]:
            t = e.get("published_parsed") or e.get("updated_parsed")
            ts = calendar.timegm(t) if t else now
            if now - ts > max_age_hours * 3600:
                continue
            summary = BeautifulSoup(e.get("summary", ""), "html.parser").get_text(" ", strip=True)
            items.append(Item(name, e.get("title", "").strip(), e.get("link", ""), summary[:600], ts, _image(e)))
    return items


def words(text: str) -> set:
    return {w for w in re.findall(r"[a-zа-яіїєґ0-9]{3,}", text.lower()) if w not in STOP}


def cluster(items):
    """Групує повідомлення різних сайтів про ту саму подію (за схожістю заголовків)."""
    groups = []
    for it in sorted(items, key=lambda i: i.published):
        w = words(it.title)
        for g in groups:
            gw = g["words"]
            if w and gw and len(w & gw) / min(len(w), len(gw)) >= 0.5:
                g["items"].append(it)
                g["words"] |= w
                break
        else:
            groups.append({"items": [it], "words": set(w)})
    for g in groups:
        g["sources"] = len({i.source for i in g["items"]})
        g["latest"] = max(i.published for i in g["items"])
    # Важливіше те, про що пишуть кілька сайтів; далі — свіжіше
    groups.sort(key=lambda g: (g["sources"], g["latest"]), reverse=True)
    return groups


def article_text(url: str, limit=6000) -> tuple[str, str]:
    """(текст статті, og:image)."""
    try:
        r = requests.get(url, headers=UA, timeout=25)
        soup = BeautifulSoup(r.text, "html.parser")
    except Exception as e:
        print(f"Стаття {url}: {e}")
        return "", ""
    og = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "twitter:image"})
    image = og.get("content", "") if og else ""
    body = soup.find("article") or soup
    paras = [p.get_text(" ", strip=True) for p in body.find_all("p")]
    text = "\n".join(p for p in paras if len(p) > 60)
    return text[:limit], image
