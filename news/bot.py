"""Бот новин: знаходить важливі ігрові й технологічні новини, пише пост, збирає картинку
та надсилає превʼю адміністраторові. Після схвалення публікує в канал новин.

  python -m news.bot loop   — безперервна робота (~5,5 години)
  python -m news.bot once   — одна перевірка новин
"""
import json
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from post import Builder, _u16  # noqa: E402
from tg import Bot  # noqa: E402

STATE = ROOT / "news_state.json"
KYIV = ZoneInfo("Europe/Kyiv")


def env_int(name, default):
    v = os.getenv(name, "").strip()
    return int(v) if v.isdigit() else default


def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"offset": 0, "links": {}, "topics": {}, "pending": {}}


def save_state(st):
    now = time.time()
    st["links"] = {k: v for k, v in st["links"].items() if now - v < 7 * 86400}
    st["topics"] = {k: v for k, v in st["topics"].items() if now - v < 7 * 86400}
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------- текст і картинка ----------

def build(p) -> Builder:
    """Жирний заголовок, абзаци, посилання на джерело. Підпис до фото — максимум 1024 символи."""
    post = p["post"]
    paras = list(post["paragraphs"])
    while True:
        b = Builder()
        b.add(post["headline"], "bold")
        for para in paras:
            b.add("\n\n").add(para)
        b.add("\n\n").add("Джерело: ").add(p["item"]["source"], "text_link", url=p["item"]["link"])
        if _u16(b.text) <= 1024 or len(paras) <= 1:
            return b
        paras = paras[:-1]


def render(p) -> bytes:
    from news.media import load_logo, load_subject
    from news.visual import compose
    subject, character, cut = load_subject(p["media"], p.get("subject_idx", 0))
    return compose(subject, load_logo(p["media"]), character, cut)


def preview_markup(key):
    return {"inline_keyboard": [
        [{"text": "Опублікувати зараз", "callback_data": f"pub:{key}", "style": "success"},
         {"text": "В чергу", "callback_data": f"queue:{key}", "style": "primary"}],
        [{"text": "О наступній :00", "callback_data": f"at:{key}"},
         {"text": "Через годину", "callback_data": f"in1h:{key}"}],
        [{"text": "Інша картинка", "callback_data": f"pic:{key}"},
         {"text": "Переписати", "callback_data": f"rewrite:{key}"}],
        [{"text": "Пропустити", "callback_data": f"skip:{key}"}],
    ]}


def _when(ts):
    dt = datetime.fromtimestamp(ts, KYIV)
    today = datetime.now(KYIV).date()
    if dt.date() == today:
        return f"{dt:%H:%M}"
    if dt.date() == today + timedelta(days=1):
        return f"завтра {dt:%H:%M}"
    return f"{dt:%d.%m %H:%M}"


def scheduled_markup(key, ts):
    return {"inline_keyboard": [
        [{"text": f"Заплановано на {_when(ts)}", "callback_data": "noop"}],
        [{"text": "Опублікувати зараз", "callback_data": f"pub:{key}"},
         {"text": "Скасувати", "callback_data": f"cancel:{key}", "style": "danger"}],
    ]}


def status_markup(text):
    return {"inline_keyboard": [[{"text": text, "callback_data": "noop"}]]}


def next_slot(st):
    raw = os.getenv("NEWS_SLOTS", "").strip() or "9:00,11:00,13:00,15:00,17:00,19:00,21:00"
    slots = sorted((int(h), int(m or 0)) for h, _, m in (s.strip().partition(":") for s in raw.split(","))
                   if h.isdigit())
    taken = {p["publish_at"] for p in st["pending"].values() if p.get("publish_at")}
    after = max([time.time() + 120, *taken])
    day = datetime.now(KYIV).date()
    for d in range(30):
        for h, m in slots:
            ts = int((datetime(day.year, day.month, day.day, h, m, tzinfo=KYIV) + timedelta(days=d)).timestamp())
            if ts > after and ts not in taken:
                return ts
    return int(after) + 3600


# ---------- пошук новин ----------

def _seen(st, group):
    return any(i.link in st["links"] for i in group["items"])


def make_story(st, group):
    """Пише пост для групи новин. Повертає дані превʼю або None."""
    from news.media import pick
    from news.sources import article_text
    from news.writer import nbu_rates, write
    items = sorted(group["items"], key=lambda i: i.published)
    for it in items:
        st["links"][it.link] = time.time()
    item = items[0]
    text, og = "", ""
    for it in items:  # беремо перший сайт, з якого вдалося дістати текст
        text, og = article_text(it.link)
        if len(text) > 400:
            item = it
            break
    post = write(item, text, nbu_rates())
    if not post or post.get("skip"):
        print(f"Пропускаю: {item.title}")
        return None
    topic = (post.get("topic") or "").lower()
    if topic and topic in st["topics"]:
        print(f"Дубль теми {topic}: {item.title}")
        return None
    if topic:
        st["topics"][topic] = time.time()
    media = pick(post, og or item.image)
    return {"post": post, "item": item.to_dict(), "media": media, "subject_idx": 0}


def send_preview(bot, st, p):
    admin = os.environ["TG_ADMIN_ID"]
    png = render(p)
    b = build(p)
    key = str(int(time.time() * 1000) % 10 ** 9)
    msg = bot.send_photo(admin, png, b.text, b.bot_api(False), preview_markup(key))
    p["key"] = key
    st["pending"][str(msg["message_id"])] = p
    print(f"Превʼю: {p['post']['headline']}")


def check_news(bot, st, force=False):
    from news.sources import cluster, fetch
    groups = [g for g in cluster(fetch()) if not _seen(st, g)]
    need = 1 if force else env_int("NEWS_MIN_SOURCES", 2)
    sent = 0
    for g in groups:
        if sent >= (1 if force else env_int("NEWS_PER_CHECK", 1)):
            break
        if g["sources"] < need:
            continue
        p = make_story(st, g)
        if p:
            try:
                send_preview(bot, st, p)
                sent += 1
            except Exception as e:
                print(f"Превʼю не вдалося: {e}")
        save_state(st)
    print(f"Груп новин: {len(groups)}, надіслано превʼю: {sent}")
    return sent


# ---------- кнопки ----------

def _find(st, key):
    for mid, p in st["pending"].items():
        if p.get("key") == key:
            return mid, p
    return None, None


def publish(bot, st, mid, chat):
    p = st["pending"][mid]
    png = render(p)
    b = build(p)
    bot.send_photo(os.environ["NEWS_CHANNEL"].strip(), png, b.text, b.bot_api(False), None)
    del st["pending"][mid]
    bot.edit_markup(chat, mid, status_markup(f"Опубліковано о {datetime.now(KYIV):%H:%M}"))
    save_state(st)


def on_button(bot, st, admin, q):
    if str(q["from"]["id"]) != admin or ":" not in q.get("data", ""):
        bot.answer(q["id"])
        return
    action, key = q["data"].split(":", 1)
    mid, p = _find(st, key)
    chat = q["message"]["chat"]["id"]
    if not p:
        bot.answer(q["id"], "Це превʼю вже оброблене")
        return
    if action == "skip":
        del st["pending"][mid]
        bot.edit_markup(chat, mid, status_markup("Пропущено"))
        bot.answer(q["id"])
    elif action == "pub":
        publish(bot, st, mid, chat)
        bot.answer(q["id"], "Опубліковано")
    elif action in ("queue", "at", "in1h"):
        now = datetime.now(KYIV)
        if action == "queue":
            ts = next_slot(st)
        elif action == "at":
            ts = int((now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)).timestamp())
        else:
            ts = int((now + timedelta(hours=1)).timestamp())
        p["publish_at"] = ts
        bot.edit_markup(chat, mid, scheduled_markup(key, ts))
        bot.answer(q["id"], f"Заплановано на {_when(ts)}")
    elif action == "cancel":
        p.pop("publish_at", None)
        bot.edit_markup(chat, mid, preview_markup(key))
        bot.answer(q["id"], "Скасовано")
    elif action == "pic":
        bot.answer(q["id"], "Шукаю іншу картинку…")
        p["subject_idx"] = p.get("subject_idx", 0) + 1
        b = build(p)
        bot.edit_photo(chat, mid, render(p), b.text, b.bot_api(False), preview_markup(key))
    elif action == "rewrite":
        bot.answer(q["id"], "Переписую…")
        from news.sources import Item, article_text
        from news.writer import nbu_rates, write
        item = Item.from_dict(p["item"])
        text, _ = article_text(item.link)
        post = write(item, text, nbu_rates())
        if post and not post.get("skip"):
            p["post"].update(headline=post["headline"], paragraphs=post["paragraphs"])
            b = build(p)
            bot.edit_caption(chat, mid, b.text, b.bot_api(False), preview_markup(key))
        else:
            bot.send(chat, "Не вдалося переписати, спробуй ще раз.")


def on_message(bot, st, admin, m):
    chat = str(m["chat"]["id"])
    text = (m.get("text") or "").strip()
    if not admin:
        bot.send(chat, f"Твій chat id: {chat}")
        return
    if chat != admin:
        return
    reply = m.get("reply_to_message")
    if reply and str(reply["message_id"]) in st["pending"] and text:
        # Відповідь на превʼю: перший рядок — заголовок, решта — текст
        p = st["pending"][str(reply["message_id"])]
        lines = [l.strip() for l in text.split("\n")]
        head = lines[0]
        body = [x.strip() for x in "\n".join(lines[1:]).split("\n\n") if x.strip()]
        p["post"]["headline"] = head
        if body:
            p["post"]["paragraphs"] = body
        b = build(p)
        markup = scheduled_markup(p["key"], p["publish_at"]) if p.get("publish_at") else preview_markup(p["key"])
        bot.edit_caption(chat, reply["message_id"], b.text, b.bot_api(False), markup)
        return
    if text.startswith("/news"):
        st["force"] = True
        bot.send(chat, "Шукаю найсвіжішу важливу новину…")
    elif text.startswith("/queue"):
        planned = sorted((p["publish_at"], p["post"]["headline"]) for p in st["pending"].values()
                         if p.get("publish_at"))
        bot.send(chat, "\n".join(f"{_when(t)} — {h}" for t, h in planned) if planned else "Черга публікацій порожня.")
    elif text.startswith("/start"):
        bot.send(chat, "Бот новин працює.\n/news — знайти новину зараз\n/queue — черга публікацій")


def handle_updates(bot, st, wait=0):
    admin = os.getenv("TG_ADMIN_ID", "").strip()
    for upd in bot.updates(st.get("offset", 0), wait):
        st["offset"] = upd["update_id"] + 1
        try:
            if "message" in upd:
                on_message(bot, st, admin, upd["message"])
            elif "callback_query" in upd:
                on_button(bot, st, admin, upd["callback_query"])
        except Exception as e:
            print(f"Помилка обробки: {e}")
            if admin:
                try:
                    bot.send(admin, f"Помилка: {e}")
                except Exception:
                    pass
        save_state(st)


def publish_due(bot, st):
    admin = os.getenv("TG_ADMIN_ID", "").strip()
    for mid, p in list(st["pending"].items()):
        if p.get("publish_at") and p["publish_at"] <= time.time():
            try:
                publish(bot, st, mid, admin)
            except Exception as e:
                print(f"Публікація за розкладом не вдалася: {e}")
                p["publish_at"] = int(time.time()) + 600
                bot.send(admin, f"Не вдалося опублікувати за розкладом, спробую через 10 хвилин: {e}")


def _sync(st, last):
    import subprocess
    save_state(st)
    cur = STATE.read_text(encoding="utf-8")
    if cur == last or not os.getenv("GITHUB_ACTIONS"):
        return cur
    for c in (["git", "add", STATE.name], ["git", "commit", "-qm", "news state"],
              ["git", "pull", "--rebase", "-q"], ["git", "push", "-q"]):
        r = subprocess.run(c, cwd=ROOT, capture_output=True, text=True)
        if r.returncode != 0 and c[1] != "commit":
            print(f"git {c[1]}: {r.stderr.strip()[:200]}")
            break
    return cur


def in_quiet_hours():
    h = datetime.now(KYIV).hour
    return h < env_int("NEWS_FROM_HOUR", 8) or h >= env_int("NEWS_TO_HOUR", 23)


def loop():
    st = load_state()
    bot = Bot(os.environ["NEWS_BOT_TOKEN"])
    try:
        bot.call("setMyCommands", commands=[
            {"command": "news", "description": "Знайти новину зараз"},
            {"command": "queue", "description": "Черга публікацій"}])
    except Exception as e:
        print(f"setMyCommands: {e}")
    deadline = time.time() + env_int("LOOP_MINUTES", 330) * 60
    last_check, last = 0, None
    print("Бот новин слухає Telegram")
    while time.time() < deadline:
        try:
            handle_updates(bot, st, wait=20)
        except Exception as e:
            print(f"getUpdates: {e}")
            time.sleep(5)
        force = st.pop("force", False)
        interval = env_int("NEWS_CHECK_MINUTES", 30) * 60
        if os.getenv("TG_ADMIN_ID") and (force or (time.time() - last_check >= interval and not in_quiet_hours())):
            try:
                check_news(bot, st, force=force)
            except Exception as e:
                print(f"Перевірка новин не вдалася: {e}")
            last_check = time.time()
        publish_due(bot, st)
        last = _sync(st, last)
    _sync(st, last)


def once():
    st = load_state()
    bot = Bot(os.environ["NEWS_BOT_TOKEN"])
    handle_updates(bot, st)
    if os.getenv("TG_ADMIN_ID"):
        check_news(bot, st, force=True)
    save_state(st)


if __name__ == "__main__":
    {"loop": loop, "once": once}[sys.argv[1] if len(sys.argv) > 1 else "once"]()
