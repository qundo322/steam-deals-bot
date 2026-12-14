"""Текст поста + форматирование (жирный, ссылка, платные эмодзи).

Собираем текст и список сущностей один раз, а потом отдаём их
и в Bot API (превью в личку), и в Telethon (публикация в канал).
"""
import json
import os
import re
import time

import requests

from steam import Deal, ends_text

TICKET, POINT = "🎟", "🔺"


def _u16(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


class Builder:
    def __init__(self):
        self.text = ""
        self.entities = []  # (type, offset, length, extra)

    def add(self, s, kind=None, **extra):
        if kind:
            self.entities.append((kind, _u16(self.text), _u16(s), extra))
        self.text += s
        return self

    def bot_api(self, custom_emoji: bool):
        out = []
        for kind, off, ln, extra in self.entities:
            if kind == "custom_emoji":
                if not custom_emoji or not extra.get("id"):
                    continue
                out.append({"type": "custom_emoji", "offset": off, "length": ln,
                            "custom_emoji_id": str(extra["id"])})
            elif kind == "text_link":
                out.append({"type": "text_link", "offset": off, "length": ln, "url": extra["url"]})
            else:
                out.append({"type": kind, "offset": off, "length": ln})
        return out

    def telethon(self, custom_emoji: bool):
        from telethon.tl import types as t
        out = []
        for kind, off, ln, extra in self.entities:
            if kind == "custom_emoji":
                if custom_emoji and extra.get("id"):
                    out.append(t.MessageEntityCustomEmoji(off, ln, int(extra["id"])))
            elif kind == "text_link":
                out.append(t.MessageEntityTextUrl(off, ln, extra["url"]))
            elif kind == "bold":
                out.append(t.MessageEntityBold(off, ln))
            elif kind == "italic":
                out.append(t.MessageEntityItalic(off, ln))
        return out


HEADLINES = {
    "first": "Перша знижка на ",
    "record": "Рекордна знижка на ",
    "good": "Знижка на ",
}


def _what_is(description: str) -> str:
    """«Це аркадні перегони…» → «аркадні перегони…» для рядка «Що це:»."""
    d = description.strip()
    d = re.sub(r"^(Це|Це —|Це -)\s+", "", d)
    if len(d) > 1 and d[0].isupper() and not d[1].isupper():
        d = d[0].lower() + d[1:]
    return d


def build(deal: Deal, description: str) -> Builder:
    """Пост-картка: заголовок за типом знижки, «Що це», ціна, термін. Без емодзі та хештегів."""
    b = Builder()
    head = HEADLINES.get(deal.kind, HEADLINES["good"])
    b.entities.append(("bold", 0, _u16(head + deal.name), {}))
    b.add(head).add(deal.name, "text_link", url=deal.url)
    if description:
        b.add("\n\nЩо це: ").add(_what_is(description))
    sign = deal.currency_sign
    b.add("\n\nЦіна: ")
    b.add("безкоштовно" if deal.new_price == "0" else f"{deal.new_price}{sign}", "bold")
    b.add(f" замість {deal.old_price}{sign} (−{deal.discount}%)")
    end = ends_text(deal.ends_at)
    if end:
        b.add(f"\n\nДіє до: {end}")
    return b


def first_sentence(text: str, limit=260) -> str:
    text = text.strip()
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    s = m.group(1) if m else text
    return s if len(s) <= limit else s[:limit].rsplit(" ", 1)[0] + "…"


def _prompt(deal: Deal) -> str:
    return (
        "Напиши одне коротке речення (до 200 символів) літературною українською мовою для "
        "телеграм-каналу про знижки на ігри. Тільки українські слова: жодних англійських "
        "термінів на кшталт open-world, roguelike, RPG, indie, co-op — заміни їх українськими "
        "(«з відкритим світом», «рольова гра», «незалежна», «кооперативний»). Латиницею можна "
        "писати лише назву гри та назву студії. Без русизмів, без емодзі, без лапок. "
        "Почни з «Це». Приклад: «Це кооперативний шутер з відкритим світом від Ubisoft про "
        "боротьбу проти диктатора Антона Кастільйо на вигаданому тропічному острові Яра.» "
        "Поверни лише речення.\n\n"
        f"Гра: {deal.name}\nРозробник: {', '.join(deal.developers)}\n"
        f"Жанри: {', '.join(deal.genres)}\nОпис зі Steam: {deal.description}"
    )


_ALLOWED_LATIN = set()


def _clean(text: str) -> str | None:
    """Пропускаем только одно нормальное речення українською."""
    text = text.strip().strip("«»\"").strip()
    if not text or "\n" in text or "*" in text or not (30 <= len(text) <= 300):
        return None
    letters = re.findall(r"[A-Za-zА-Яа-яІіЇїЄєҐґ]", text)
    cyr = re.findall(r"[А-Яа-яІіЇїЄєҐґ]", text)
    if not letters or len(cyr) / len(letters) < 0.6 or re.search(r"[ыэъё]", text.lower()):
        return None
    latin = {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9'’.-]*", text)}
    if latin - _ALLOWED_LATIN:
        return None
    return text if text[-1] in ".!…" else text + "."


_GEMINI = "https://generativelanguage.googleapis.com/v1beta"


def _gemini_models(key: str) -> list[str]:
    """Модели-кандидаты: GEMINI_MODEL или свежие Flash (сначала стабильные и лёгкие — они быстрее)."""
    if os.getenv("GEMINI_MODEL"):
        return [os.environ["GEMINI_MODEL"]]
    r = requests.get(f"{_GEMINI}/models", params={"key": key, "pageSize": 200}, timeout=30)
    r.raise_for_status()
    names = []
    for m in r.json().get("models", []):
        n = m["name"].split("/")[-1]
        if ("generateContent" in m.get("supportedGenerationMethods", []) and "flash" in n
                and not any(x in n for x in ("image", "tts", "live", "audio", "thinking", "exp"))):
            names.append(n)
    def rank(n):
        nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", n)[:1]] or [0]
        return ("preview" not in n, "lite" in n, nums[0], -len(n))
    return sorted(names, key=rank, reverse=True)[:4]


_MODELS_CACHE = {}


def ai_description(deal: Deal) -> str | None:
    """Одно речення українською через безкоштовний Gemini API, запасний варіант — Claude API."""
    prompt = _prompt(deal)
    _ALLOWED_LATIN.clear()
    for src in [deal.name, *deal.developers]:
        _ALLOWED_LATIN.update(w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9'’.-]*", src))
    key = os.getenv("GEMINI_API_KEY")
    if key:
        try:
            if "list" not in _MODELS_CACHE:
                _MODELS_CACHE["list"] = _gemini_models(key)
                print(f"Gemini моделі: {_MODELS_CACHE['list']}")
            models = _MODELS_CACHE["list"]
        except Exception as e:
            print(f"Gemini список моделей не вдалося: {e}")
            models = []
        for model in models:
            for attempt in range(1):
                try:
                    r = requests.post(f"{_GEMINI}/models/{model}:generateContent", params={"key": key},
                                      timeout=25, json={
                                          "contents": [{"parts": [{"text": prompt}]}],
                                          "generationConfig": {"temperature": 0.4, "maxOutputTokens": 800},
                                      })
                    if r.status_code != 200:
                        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
                    parts = r.json()["candidates"][0]["content"]["parts"]
                    text = _clean("".join(x.get("text", "") for x in parts if not x.get("thought")))
                    print(f"Gemini ({model}): {text!r}")
                    if text:
                        return text
                    break
                except Exception as e:
                    print(f"Gemini ({model}) спроба {attempt + 1} не вдалася: {str(e)[:200]}")
                    time.sleep(5)
    akey = os.getenv("ANTHROPIC_API_KEY")
    if akey:
        try:
            r = requests.post("https://api.anthropic.com/v1/messages", timeout=60, headers={
                "x-api-key": akey, "anthropic-version": "2023-06-01", "content-type": "application/json",
            }, data=json.dumps({
                "model": os.getenv("ANTHROPIC_MODEL", "claude-haiku-5-5"),
                "max_tokens": 300,
                "messages": [{"role": "user", "content": prompt}],
            }))
            r.raise_for_status()
            return _clean("".join(c.get("text", "") for c in r.json().get("content", [])))
        except Exception as e:
            print(f"Claude API не вдалося: {e}")
    return None


def pick_description(deal: Deal) -> tuple[str, str | None]:
    """(опис, примітка для адміна або None)."""
    ai = ai_description(deal)
    if ai:
        return ai, None
    if deal.description_lang_ok:
        return first_sentence(deal.description), None
    return "", ("Немає українського опису в Steam. Відповідай на це превʼю "
                "текстом — і я вставлю його як опис.")
