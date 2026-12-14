"""Точка входа.

  python main.py tick   — кожні 5 хвилин: кнопки, пошук, відмінні знижки одразу, решта раз на 2 години
  python main.py find   — пошук і негайне надсилання пачки
  python main.py poll   — лише обробка кнопок і відповідей
  python main.py demo   — отрендерить тестовую карточку без сети
"""
import io
import json
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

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


# ---------- пошук і черга ----------

FLUSH_SECONDS = 2 * 3600


def _skip_ids(st):
    now = time.time()
    skip = {k for k, v in st["seen"].items() if now - v.get("t", 0) < REPOST_AFTER_DAYS * 86400}
    skip |= {str(p["deal"]["appid"]) for p in st["pending"].values()}
    return skip


def _send_preview(bot, admin, st, deal):
    from post import pick_description
    from steam import prepare
    from tg import preview_markup
    full = prepare(deal)
    if not full:
        return False
    desc, note = pick_description(full)
    p = {"deal": full.to_dict(), "description": desc, "note": note, "shot_idx": 0, "cover_idx": 0}
    try:
        png = make_card(p)
    except Exception as e:
        print(f"Рендер {full.name} не вдався: {e}")
        return False
    text, ents = caption(p, True)
    msg = bot.send_photo(admin, png, text, ents, preview_markup(full.appid))
    st["pending"][str(msg["message_id"])] = p
    print(f"Превʼю: {full.name} −{full.discount}% [{full.kind}]")
    return True


def scan_and_send(bot, st, force_flush=False):
    from steam import Deal, KIND_PRIORITY, scan
    admin = os.environ["TG_ADMIN_ID"]
    st.setdefault("queue", {})
    st.setdefault("cache", {})
    st.setdefault("last_flush", 0)
    now = time.time()

    deals = scan(env_int("MIN_DISCOUNT", 70), env_int("MIN_DISCOUNT_SPECIAL", 40),
                 env_int("MIN_REVIEW_PERCENT", 80), env_int("MIN_REVIEWS", 5000),
                 _skip_ids(st), st["cache"])

    # Відмінні знижки (перша або рекордна) — одразу
    sent_now = 0
    for d in deals:
        if d.kind in ("first", "record") and sent_now < env_int("MAX_INSTANT", 3):
            st["queue"].pop(str(d.appid), None)
            if _send_preview(bot, admin, st, d):
                sent_now += 1
        elif d.kind == "good" and str(d.appid) not in st["queue"]:
            st["queue"][str(d.appid)] = {"deal": d.to_dict(), "t": int(now)}

    # Прибираємо з черги ігри, що не проходять поточні фільтри популярності
    for k in [k for k, v in st["queue"].items()
              if v["deal"].get("reviews", 0) < env_int("MIN_REVIEWS", 5000)
              or v["deal"].get("review_percent", 0) < env_int("MIN_REVIEW_PERCENT", 80)]:
        del st["queue"][k]

    # Звичайні — накопичуємо й надсилаємо пачкою раз на 2 години
    for k in [k for k, v in st["queue"].items() if now - v["t"] > 86400]:
        del st["queue"][k]
    if force_flush or now - st["last_flush"] >= FLUSH_SECONDS:
        st["last_flush"] = int(now)
        queued = sorted((Deal.from_dict(v["deal"]) for v in st["queue"].values()),
                        key=lambda d: (KIND_PRIORITY.get(d.kind, 0), d.score), reverse=True)
        sent = 0
        for d in queued:
            if sent >= env_int("MAX_PREVIEWS", 3):
                break
            st["queue"].pop(str(d.appid), None)
            if _send_preview(bot, admin, st, d):
                sent += 1
        print(f"Пачка: надіслано {sent}, у черзі лишилось {len(st['queue'])}")
    print(f"Одразу надіслано: {sent_now}, у черзі: {len(st['queue'])}")


def cmd_tick():
    """Кожні 5 хвилин: кнопки, пошук знижок, публікації за розкладом."""
    from tg import Bot
    st = load_state()
    bot = Bot(os.environ["TG_BOT_TOKEN"])
    handle_updates(bot, st)
    save_state(st)
    if os.getenv("TG_ADMIN_ID", "").strip():
        if st.get("commands_set") != 2:
            try:
                bot.call("setMyCommands", commands=[
                    {"command": "deals", "description": "Надіслати актуальні знижки зараз"},
                    {"command": "queue", "description": "Показати чергу публікацій"}])
                st["commands_set"] = 2
            except Exception as e:
                print(f"setMyCommands: {e}")
        try:
            scan_and_send(bot, st, force_flush=st.pop("force_flush", False))
        except Exception as e:
            print(f"Пошук не вдався: {e}")
        save_state(st)
        handle_updates(bot, st)  # натискання, що прийшли під час пошуку
        publish_due(bot, st)
    save_state(st)


def _sync(st, last):
    """Зберігає state.json у репозиторії, якщо він змінився."""
    import subprocess
    save_state(st)
    cur = STATE.read_text(encoding="utf-8")
    if cur == last or not os.getenv("GITHUB_ACTIONS"):
        return cur
    cmds = [["git", "add", "state.json"], ["git", "commit", "-qm", "state"],
            ["git", "pull", "--rebase", "-q"], ["git", "push", "-q"]]
    for c in cmds:
        r = subprocess.run(c, cwd=ROOT, capture_output=True, text=True)
        if r.returncode != 0 and c[1] != "commit":
            print(f"git {c[1]}: {r.stderr.strip()[:200]}")
            break
    return cur


def cmd_loop():
    """Безперервна робота ~5,5 години: кнопки миттєво, пошук кожні 5 хвилин, розклад точно вчасно."""
    from tg import Bot
    st = load_state()
    bot = Bot(os.environ["TG_BOT_TOKEN"])
    deadline = time.time() + env_int("LOOP_MINUTES", 330) * 60
    last_scan, last = 0, None
    if st.get("commands_set") != 2:
        try:
            bot.call("setMyCommands", commands=[
                {"command": "deals", "description": "Надіслати актуальні знижки зараз"},
                {"command": "queue", "description": "Показати чергу публікацій"}])
            st["commands_set"] = 2
        except Exception as e:
            print(f"setMyCommands: {e}")
    print("Бот слухає Telegram")
    while time.time() < deadline:
        try:
            handle_updates(bot, st, wait=20)
        except Exception as e:
            print(f"getUpdates: {e}")
            time.sleep(5)
        if st.get("force_flush") or time.time() - last_scan >= 300:
            try:
                scan_and_send(bot, st, force_flush=st.pop("force_flush", False))
            except Exception as e:
                print(f"Пошук не вдався: {e}")
            last_scan = time.time()
        publish_due(bot, st, window=0)
        last = _sync(st, last)
    _sync(st, last)


def cmd_find():
    """Ручний запуск: пошук і негайне надсилання пачки."""
    from tg import Bot
    st = load_state()
    bot = Bot(os.environ["TG_BOT_TOKEN"])
    scan_and_send(bot, st, force_flush=True)
    save_state(st)


# ---------- poll ----------

def _pending_by_appid(st, appid):
    for mid, p in st["pending"].items():
        if str(p["deal"]["appid"]) == str(appid):
            return mid, p
    return None, None


def cmd_poll():
    from tg import Bot
    st = load_state()
    handle_updates(Bot(os.environ["TG_BOT_TOKEN"]), st)
    save_state(st)


def handle_updates(bot, st, wait=0):
    from tg import preview_markup, publish, status_markup
    admin = os.getenv("TG_ADMIN_ID", "").strip()

    updates = bot.updates(st.get("offset", 0), wait)
    if updates:
        print(f"Нових подій: {len(updates)}")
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
    if text.startswith("/queue"):
        planned = sorted((p["publish_at"], p["deal"]["name"]) for p in st["pending"].values()
                         if p.get("publish_at"))
        bot.send(chat, "Заплановані пости:\n" + "\n".join(f"{_when(t)} — {n}" for t, n in planned)
                 if planned else "Черга публікацій порожня.")
        return
    if text.startswith("/deals"):
        st["force_flush"] = True
        bot.send(chat, f"Шукаю актуальні знижки, надішлю за хвилину. "
                       f"Вже знайдено й чекають надсилання: {len(st.get('queue', {}))}.")
        return
    if text.startswith("/start"):
        bot.send(chat, "Бот працює. Превʼю знижок приходитимуть сюди.\n"
                       "/deals — надіслати актуальні знижки зараз\n"
                       "/queue — показати чергу публікацій")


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
        bot.edit_markup(chat, mid, status_markup("Пропущено"))
        bot.answer(q["id"])
    elif action in ("shot", "cover"):
        p["shot_idx" if action == "shot" else "cover_idx"] += 1
        png = make_card(p)
        cap, ents = caption(p, True)
        markup = preview_markup(appid) if not p.get("publish_at") else \
            _scheduled(appid, p["publish_at"])
        bot.edit_photo(chat, mid, png, cap, ents, markup)
        bot.answer(q["id"])
    elif action in ("at", "in1h"):
        now = datetime.now(KYIV)
        when = (now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
                if action == "at" else now + timedelta(hours=1))
        p["publish_at"] = int(when.timestamp())
        bot.edit_markup(chat, mid, _scheduled(appid, p["publish_at"]))
        bot.answer(q["id"], f"Заплановано на {when:%H:%M}")
    elif action == "queue":
        p["publish_at"] = next_slot(st)
        bot.edit_markup(chat, mid, _scheduled(appid, p["publish_at"]))
        bot.answer(q["id"], f"У черзі: {_when(p['publish_at'])}")
    elif action == "cancel":
        p.pop("publish_at", None)
        bot.edit_markup(chat, mid, preview_markup(appid))
        bot.answer(q["id"], "Скасовано")
    elif action == "pub":
        do_publish(bot, st, mid, chat)
        bot.answer(q["id"], "Опубліковано")


KYIV = ZoneInfo("Europe/Kyiv")


def _when(ts):
    dt = datetime.fromtimestamp(ts, KYIV)
    today = datetime.now(KYIV).date()
    if dt.date() == today:
        return f"{dt:%H:%M}"
    if dt.date() == today + timedelta(days=1):
        return f"завтра {dt:%H:%M}"
    return f"{dt:%d.%m %H:%M}"


def _scheduled(appid, ts):
    from tg import scheduled_markup
    return scheduled_markup(appid, _when(ts))


def post_slots():
    """Слоти черги публікацій за Києвом, змінна POST_SLOTS, напр. «10:00,12:00,14:00»."""
    raw = os.getenv("POST_SLOTS", "").strip() or "10:00,12:00,14:00,16:00,18:00,20:00"
    slots = []
    for s in raw.split(","):
        h, _, mnt = s.strip().partition(":")
        if h.isdigit():
            slots.append((int(h), int(mnt or 0)))
    return sorted(slots)


def next_slot(st) -> int:
    """Найближчий вільний слот черги після останнього вже запланованого поста."""
    taken = {p["publish_at"] for p in st["pending"].values() if p.get("publish_at")}
    after = max([time.time() + 120, *taken])
    day = datetime.now(KYIV).date()
    for d in range(60):
        for h, mnt in post_slots():
            dt = datetime(day.year, day.month, day.day, h, mnt, tzinfo=KYIV) + timedelta(days=d)
            ts = int(dt.timestamp())
            if ts > after and ts not in taken:
                return ts
    return int(after) + 3600


def do_publish(bot, st, mid, chat):
    from tg import publish, status_markup
    p = st["pending"][mid]
    appid = str(p["deal"]["appid"])
    png = make_card(p)
    if os.getenv("TG_SESSION"):
        text, ents = caption(p, False)
        publish(png, text, ents)
    else:  # публікує сам бот
        from post import build
        from steam import Deal
        deal = Deal.from_dict(p["deal"])
        b = build(deal, p.get("description", ""))
        style = {"record": "danger", "first": "success"}.get(deal.kind, "primary")
        buy = {"inline_keyboard": [[{"text": "Відкрити в Steam", "url": deal.url, "style": style}]]}
        bot.send_photo(os.environ["TG_CHANNEL"].strip(), png, b.text, b.bot_api(False), buy)
    st["seen"][appid] = {"t": time.time(), "status": "published"}
    del st["pending"][mid]
    bot.edit_markup(chat, mid, status_markup(f"Опубліковано о {datetime.now(KYIV):%H:%M}"))
    save_state(st)


def publish_due(bot, st, window=330):
    """Публікує заплановані пости. Ті, що настають у найближчі ~5 хвилин, чекає й викладає точно вчасно."""
    admin = os.getenv("TG_ADMIN_ID", "").strip()
    due = sorted((p["publish_at"], mid) for mid, p in st["pending"].items()
                 if p.get("publish_at") and p["publish_at"] <= time.time() + window)
    for at, mid in due:
        wait = at - time.time()
        if wait > 0:
            time.sleep(wait)
        try:
            do_publish(bot, st, mid, admin)
            print(f"Заплановану публікацію виконано: {mid}")
        except Exception as e:
            print(f"Заплановану публікацію {mid} не вдалося: {e}")
            bot.send(admin, f"Не вдалося опублікувати за розкладом: {e}")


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
    {"loop": cmd_loop, "tick": cmd_tick, "find": cmd_find, "poll": cmd_poll, "demo": cmd_demo}[sys.argv[1] if len(sys.argv) > 1 else "demo"]()
