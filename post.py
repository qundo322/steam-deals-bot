"""Текст поста + форматирование (жирный, ссылка, платные эмодзи).

Собираем текст и список сущностей один раз, а потом отдаём их
и в Bot API (превью в личку), и в Telethon (публикация в канал).
"""
import json
import os
import re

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


def build(deal: Deal, description: str) -> Builder:
    b = Builder()
    b.add(TICKET, "custom_emoji", id=os.getenv("EMOJI_TICKET_ID"))
    b.add(" ").add("Знижка дня —", "bold").add(" ").add(deal.name, "text_link", url=deal.url)
    if description:
        b.add("\n\n").add(description)
    b.add("\n\n")
    b.add(POINT, "custom_emoji", id=os.getenv("EMOJI_POINT_ID"))
    price = f"{deal.new_price}{deal.currency_sign}" if deal.new_price != "0" else "безкоштовно"
    b.add("Всього за " if deal.new_price != "0" else "Забирай ").add(price, "bold")
    end = ends_text(deal.ends_at)
    if end:
        b.add(f" до {end}")
    return b


def first_sentence(text: str, limit=260) -> str:
    text = text.strip()
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    s = m.group(1) if m else text
    return s if len(s) <= limit else s[:limit].rsplit(" ", 1)[0] + "…"


def _prompt(deal: Deal) -> str:
    return (
        "Напиши одне коротке речення (до 200 символів) літературною українською мовою, "
        "без русизмів, без емодзі, для телеграм-каналу про знижки на ігри. "
        "Формат як у прикладі: «Це кооперативний open-world шутер від Ubisoft про боротьбу "
        "проти диктатора Антона Кастільйо на вигаданому тропічному острові Яра.» "
        "Поверни лише речення.\n\n"
        f"Гра: {deal.name}\nРозробник: {', '.join(deal.developers)}\n"
        f"Жанри: {', '.join(deal.genres)}\nОпис зі Steam: {deal.description}"
    )


def _clean(text: str) -> str | None:
    text = text.strip().strip("«»\"").strip()
    return text if 20 <= len(text) <= 400 else None


def ai_description(deal: Deal) -> str | None:
    """Одно речення українською: спочатку безкоштовні GitHub Models, потім Claude API (якщо є ключ)."""
    prompt = _prompt(deal)
    gh = os.getenv("GITHUB_TOKEN")
    if gh:
        try:
            r = requests.post("https://models.github.ai/inference/chat/completions", timeout=60,
                              headers={"Authorization": f"Bearer {gh}", "Content-Type": "application/json",
                                       "Accept": "application/vnd.github+json",
                                       "X-GitHub-Api-Version": "2022-11-28"},
                              data=json.dumps({
                                  "model": os.getenv("GH_MODEL", "openai/gpt-4o-mini"),
                                  "messages": [{"role": "user", "content": prompt}],
                                  "max_tokens": 300, "temperature": 0.4,
                              }))
            try:
                body = r.json()
            except ValueError:
                raise RuntimeError(f"HTTP {r.status_code}, {r.headers.get('content-type')}: {r.text[:300]!r}")
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}: {str(body)[:300]}")
            text = _clean(body["choices"][0]["message"]["content"])
            print(f"GitHub Models: {text!r}")
            if text:
                return text
        except Exception as e:
            print(f"GitHub Models не вдалося: {e}")
    key = os.getenv("ANTHROPIC_API_KEY")
    if key:
        try:
            r = requests.post("https://api.anthropic.com/v1/messages", timeout=60, headers={
                "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json",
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
