"""Точка входа.

  python main.py find   — найти скидки и прислать превью в личку
  python main.py poll   — обработать нажатия кнопок и ответы на превью
  python main.py demo   — отрендерить тестовую карточку без сети
"""
import io
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent
STATE = ROOT / "state.json"
REPOST_AFTER_DAYS = 60


def env_int(name, default):
    v = os.getenv(name, "").strip()
    return int(v) if v.isdigit() else default


def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"offset": 0, "seen": {}, "pending": {}}


def save_state(st):
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def preview_emoji():
    return os.getenv("USE_CUSTOM_EMOJI_IN_PREVIEW", "0") == "1"


def channel_emoji():
    return os.getenv("USE_CUSTOM_EMOJI", "0") == "1"


# ---------- сборка карточки ----------

def make_card(p) -> bytes:
    from render import render
    from steam import Deal, cover_image, fetch_image
    deal = Deal.from_dict(p["deal"])
    shots = deal.screenshots
    i = (p.get("shot_idx", 0) * 2) % max(len(shots) - 1, 1)
    s1, s2 = shots[i], shots[(i + 1) % len(shots)]
    img = render(cover_image(deal, p.get("cover_idx", 0)), fetch_image(s1), fetch_image(s2),
                 deal.discount, deal.old_price, deal.new_price)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def caption(p, for_preview: bool):
    from post import build
    from steam import Deal
    b = build(Deal.from_dict(p["deal"]), p.get("description", ""))
    if for_preview:
        text, ents = b.text, b.bot_api(preview_emoji())
        if p.get("note"):
            text += "\n\n— — —\n⚠️ " + p["note"]
        return text, ents
    return b.text, b.telethon(channel_emoji())


# ---------- find ----------

def cmd_find():
    from post import pick_description
    from steam import find_deals
    from tg import Bot, preview_markup

    st = load_state()
    now = time.time()
    skip = {k for k, v in st["seen"].items() if now - v.get("t", 0) < REPOST_AFTER_DAYS * 86400}
    skip |= {str(p["deal"]["appid"]) for p in st["pending"].values()}

    deals = find_deals(env_int("MIN_DISCOUNT", 70), env_int("MIN_REVIEW_PERCENT", 80),
                       env_int("MIN_REVIEWS", 1000), skip, env_int("MAX_PREVIEWS", 3),
                       env_int("MIN_DISCOUNT_SPECIAL", 40))
    print(f"Найдено подходящих: {len(deals)}")
    bot = Bot(os.environ["TG_BOT_TOKEN"])
    admin = os.environ["TG_ADMIN_ID"]
    for deal in deals:
        desc, note = pick_description(deal)
        p = {"deal": deal.to_dict(), "description": desc, "note": note, "shot_idx": 0, "cover_idx": 0}
        try:
            png = make_card(p)
        except Exception as e:
            print(f"Рендер {deal.name} не удался: {e}")
            continue
        text, ents = caption(p, True)
        msg = bot.send_photo(admin, png, text, ents, preview_markup(deal.appid))
        st["pending"][str(msg["message_id"])] = p
        print(f"Превью: {deal.name} −{deal.discount}% [{deal.kind}]")
    save_state(st)


# ---------- poll ----------

def _pending_by_appid(st, appid):
    for mid, p in st["pending"].items():
        if str(p["deal"]["appid"]) == str(appid):
            return mid, p
    return None, None


def cmd_poll():
    from tg import Bot, preview_markup, publish, status_markup

    st = load_state()
    bot = Bot(os.environ["TG_BOT_TOKEN"])
    admin = os.getenv("TG_ADMIN_ID", "").strip()

    me = bot.call("getMe")
    updates = bot.updates(st.get("offset", 0))
    print(f"Бот: @{me.get('username')} (id {me.get('id')}), новых событий: {len(updates)}")
    for upd in updates:
        st["offset"] = upd["update_id"] + 1
        try:
            if "message" in upd:
                _on_message(bot, st, admin, upd["message"])
            elif "callback_query" in upd:
                _on_button(bot, st, admin, upd["callback_query"], preview_markup, publish, status_markup)
        except Exception as e:
            print(f"Ошибка обработки {upd.get('update_id')}: {e}")
            if admin:
                try:
                    bot.send(admin, f"Помилка: {e}")
                except Exception:
                    pass
        save_state(st)  # после каждого шага, чтобы не повторить публикацию
    save_state(st)


def _on_message(bot, st, admin, m):
    chat = str(m["chat"]["id"])
    text = m.get("text") or m.get("caption") or ""
    if not admin:
        bot.send(chat, f"Твій chat id: {chat}\nДодай його в секрет TG_ADMIN_ID.")
        return
    if chat != admin:
        return
    # ID платных эмодзи из пересланного поста
    ids = [e["custom_emoji_id"] for e in (m.get("entities") or m.get("caption_entities") or [])
           if e["type"] == "custom_emoji"]
    if ids:
        bot.send(chat, "ID емодзі по порядку:\n" + "\n".join(ids), reply_to=m["message_id"])
        return
    reply = m.get("reply_to_message")
    if reply and str(reply["message_id"]) in st["pending"] and text:
        p = st["pending"][str(reply["message_id"])]
        p["description"], p["note"] = text.strip(), None
        from tg import preview_markup
        cap, ents = caption(p, True)
        bot.edit_caption(chat, reply["message_id"], cap, ents, preview_markup(p["deal"]["appid"]))
        return
    if text.startswith("/start"):
        bot.send(chat, "Бот працює. Превʼю знижок приходитимуть сюди.")


def _on_button(bot, st, admin, q, preview_markup, publish, status_markup):
    if str(q["from"]["id"]) != admin:
        bot.answer(q["id"])
        return
    data = q.get("data", "")
    if data == "noop" or ":" not in data:
        bot.answer(q["id"])
        return
    action, _ = data.split(":", 1)
    mid = str(q["message"]["message_id"])
    p = st["pending"].get(mid)
    if not p:
        bot.answer(q["id"], "Це превʼю вже оброблене")
        return
    chat = q["message"]["chat"]["id"]
    appid = str(p["deal"]["appid"])

    if action == "skip":
        st["seen"][appid] = {"t": time.time(), "status": "skipped"}
        del st["pending"][mid]
        bot.edit_markup(chat, mid, status_markup("⏭ Пропущено"))
        bot.answer(q["id"])
    elif action in ("shot", "cover"):
        p["shot_idx" if action == "shot" else "cover_idx"] += 1
        png = make_card(p)
        cap, ents = caption(p, True)
        bot.edit_photo(chat, mid, png, cap, ents, preview_markup(appid))
        bot.answer(q["id"])
    elif action == "pub":
        png = make_card(p)
        if os.getenv("TG_SESSION"):
            text, ents = caption(p, False)
            publish(png, text, ents)
        else:  # второго аккаунта нет — публикует сам бот (обычные эмодзи)
            from post import build
            from steam import Deal
            deal = Deal.from_dict(p["deal"])
            b = build(deal, p.get("description", ""))
            label = ("Забрати безкоштовно" if deal.new_price == "0"
                     else f"Купити за {deal.new_price}{deal.currency_sign}")
            buy = {"inline_keyboard": [[{"text": label, "url": deal.url}]]}
            bot.send_photo(os.environ["TG_CHANNEL"].strip(), png, b.text, b.bot_api(False), buy)
        st["seen"][appid] = {"t": time.time(), "status": "published"}
        del st["pending"][mid]
        bot.edit_markup(chat, mid, status_markup("✅ Опубліковано"))
        bot.answer(q["id"], "Опубліковано")


# ---------- demo ----------

def cmd_demo():
    from PIL import Image
    from post import build
    from render import render
    from steam import Deal
    t = ROOT / "test"
    img = render(Image.open(t / "cover.jpg"), Image.open(t / "shot1.jpg"), Image.open(t / "shot2.jpg"),
                 90, "915", "91")
    img.save(t / "demo.png")
    d = Deal(appid=1, name="FlatOut 2", new_price="42", old_price="419", discount=90, kind="good",
             ends_at=int(time.mktime((2026, 10, 1, 20, 0, 0, 0, 0, -1))))
    for kind in ("good", "record", "first"):
        d.kind = kind
        b = build(d, "Це аркадні перегони від Bugbear Entertainment про шалені змагання з "
                     "руйнуванням автівок на треках та поза ними.")
        print(b.text, "\n", b.bot_api(True), "\n")


if __name__ == "__main__":
    {"find": cmd_find, "poll": cmd_poll, "demo": cmd_demo}[sys.argv[1] if len(sys.argv) > 1 else "demo"]()
