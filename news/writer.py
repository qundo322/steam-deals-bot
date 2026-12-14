"""Текст новини українською з легким сарказмом через безкоштовний Gemini API."""
import json
import os
import re
import time

import requests

from post import _GEMINI, _gemini_models

_MODELS = {}


def nbu_rates() -> str:
    """Офіційний курс НБУ для перерахунку сум у гривні."""
    try:
        r = requests.get("https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange?json", timeout=20)
        rates = {x["cc"]: x["rate"] for x in r.json()}
        return ", ".join(f"1 {c} = {rates[c]:.2f} грн" for c in ("USD", "EUR", "GBP", "JPY", "PLN") if c in rates)
    except Exception:
        return ""


PROMPT = """Ти редактор українського телеграм-каналу про ігри та технології. Напиши пост за статтею нижче.

Вимоги до мови: бездоганна літературна українська, жодних русизмів і калькування, жодних англійських
слів, крім власних назв (ігри, компанії, продукти). Тон: розумний, іронічний, з легким сарказмом,
але без образ, грубощів і вигадок. Усі факти — лише зі статті.

Формат:
- заголовок: коротко, до 70 символів, без крапки в кінці;
- 2 короткі абзаци (максимум 3), кожен до 280 символів;
- без емодзі, хештегів, лапок-ялинок довкола всього тексту;
- суми переводь у гривні за курсом: {rates} (пиши, наприклад, «близько 2 500 ₴»);
- час — лише за Києвом.

Якщо стаття не про ігри чи технології, або це реклама, розпродаж, огляд-купон чи дрібниця, постав "skip": true.

Поверни лише JSON:
{{"skip": false,
  "headline": "...",
  "paragraphs": ["...", "..."],
  "game": "точна англійська назва гри, як у Steam, або null",
  "company": "компанія або студія, про яку новина, або null",
  "product": "пристрій чи сервіс, про який новина, або null",
  "topic": "коротка англійська мітка події для пошуку дублів, напр. gta6-delay-2027"}}

Джерело: {source}
Заголовок: {title}
Текст статті:
{text}
"""

_LATIN_OK = re.compile(r"[A-Za-z][A-Za-z0-9'’.&+:-]*")


def _bad_language(post: dict) -> bool:
    text = " ".join([post.get("headline", ""), *post.get("paragraphs", [])])
    if re.search(r"[ыэъё]", text.lower()):
        return True
    allowed = {w.lower() for name in (post.get("game"), post.get("company"), post.get("product")) if name
               for w in _LATIN_OK.findall(name)}
    latin = [w for w in _LATIN_OK.findall(text) if w.lower() not in allowed]
    # Кілька власних назв латиницею — нормально; суцільний англійський текст — ні
    return len(latin) > 8


def write(item, text: str, rates: str) -> dict | None:
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        print("Немає GEMINI_API_KEY")
        return None
    if "list" not in _MODELS:
        try:
            _MODELS["list"] = _gemini_models(key)
        except Exception as e:
            print(f"Gemini моделі: {e}")
            return None
    prompt = PROMPT.format(rates=rates or "актуальним курсом НБУ", source=item.source,
                           title=item.title, text=text or item.summary)
    for model in _MODELS["list"]:
        try:
            r = requests.post(f"{_GEMINI}/models/{model}:generateContent", params={"key": key}, timeout=45,
                              json={"contents": [{"parts": [{"text": prompt}]}],
                                    "generationConfig": {"temperature": 0.7, "maxOutputTokens": 1200,
                                                         "responseMimeType": "application/json"}})
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
            parts = r.json()["candidates"][0]["content"]["parts"]
            raw = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            post = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
            if post.get("skip"):
                return post
            post["paragraphs"] = [p.strip() for p in post.get("paragraphs", []) if p.strip()][:3]
            if not post.get("headline") or not post["paragraphs"] or _bad_language(post):
                print(f"Gemini ({model}): відповідь не пройшла перевірку")
                continue
            print(f"Gemini ({model}): {post['headline']!r}")
            return post
        except Exception as e:
            print(f"Gemini ({model}) не вдалося: {str(e)[:200]}")
            time.sleep(3)
    return None
