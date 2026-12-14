"""Пробні обкладинки для перевірки якості (запускається вручну на GitHub)."""
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from news.media import UA, load_logo, load_subject, pick  # noqa: E402
from news.visual import compose  # noqa: E402

OUT = Path("samples")
OUT.mkdir(exist_ok=True)

GAMES = [("Cyberpunk 2077", "CD Projekt"), ("ELDEN RING", "FromSoftware"), ("Hades II", "Supergiant Games"),
         ("Baldur's Gate 3", "Larian Studios"), ("Red Dead Redemption 2", "Rockstar Games")]
TECH = [("Nvidia", "GeForce_RTX_50_series"), ("Apple", "IPhone_16_Pro"), ("Valve", "Steam_Deck")]


def wiki_image(title):
    try:
        r = requests.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{title}", headers=UA, timeout=20)
        return (r.json().get("originalimage") or {}).get("source", "")
    except Exception:
        return ""


for name, company in GAMES:
    media = pick({"game": name, "company": company}, "")
    print(name, media.get("appid"), len(media["subjects"]))
    logo = load_logo(media)
    for idx in range(2):
        subject, character, cut = load_subject(media, idx)
        (OUT / f"{name.replace(' ', '_').replace(chr(39), '')}_{idx}.jpg").write_bytes(
            compose(subject, logo, character, cut))
        print("  variant", idx, "cut" if cut else "card", subject.size if subject else None)

for company, page in TECH:
    img = wiki_image(page)
    media = pick({"company": company, "product": page}, img)
    subject, character, cut = load_subject(media, 0)
    (OUT / f"tech_{company}.jpg").write_bytes(compose(subject, load_logo(media), character, cut))
    print(company, bool(img), "cut" if cut else "card")
