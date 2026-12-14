"""История цен Steam через IsThereAnyDeal: первая ли это скидка и рекордная ли она.

Тип скидки:
  first  — у игры раньше никогда не было скидки в Steam
  record — текущая скидка не меньше самой большой за всю историю
  good   — просто хорошая скидка
"""
import os
from datetime import datetime

import requests

API = "https://api.isthereanydeal.com"
STEAM = 61


def _key():
    return os.getenv("ITAD_API_KEY", "").strip()


def _ts(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def _history(game_id: str, country: str):
    r = requests.get(f"{API}/games/history/v2", timeout=30, params={
        "key": _key(), "id": game_id, "country": country, "shops": STEAM,
    })
    r.raise_for_status()
    return r.json() or []


def classify(appid: int, current_cut: int) -> str:
    """Возвращает first / record / good. Без ключа или при ошибке — good."""
    if not _key():
        return "good"
    try:
        r = requests.get(f"{API}/games/lookup/v1", timeout=30,
                         params={"key": _key(), "appid": appid})
        r.raise_for_status()
        data = r.json()
        if not data.get("found"):
            return "good"
        gid = data["game"]["id"]
        hist = _history(gid, "UA") or _history(gid, "US")
        if not hist:
            return "good"
        entries = sorted(((_ts(h["timestamp"]), h["deal"].get("cut", 0)) for h in hist if h.get("deal")),
                         key=lambda x: x[0])
        # Текущая распродажа началась после последней записи с полной ценой
        last_full = max((i for i, (_, cut) in enumerate(entries) if cut == 0), default=None)
        if last_full is None:
            # Полной цены в истории нет: либо история короткая, либо игра всё время со скидкой
            return "good" if len(entries) > 1 else "first"
        previous = [cut for _, cut in entries[:last_full] if cut > 0]
        if not previous:
            return "first"
        if current_cut >= max(previous):
            return "record"
        return "good"
    except Exception as e:
        print(f"ITAD {appid}: {e}")
        return "good"
