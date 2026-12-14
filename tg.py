"""Bot API (превью и кнопки) и Telethon (публикация в канал от второго аккаунта)."""
import asyncio
import io
import json
import os

import requests

API = "https://api.telegram.org/bot{token}/{method}"


class Bot:
    def __init__(self, token: str):
        self.token = token

    def call(self, method, files=None, **params):
        data = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
                for k, v in params.items() if v is not None}
        r = requests.post(API.format(token=self.token, method=method), data=data, files=files, timeout=60)
        res = r.json()
        if not res.get("ok"):
            raise RuntimeError(f"{method}: {res.get('description')}")
        return res["result"]

    def send_photo(self, chat_id, png: bytes, caption, entities, markup):
        return self.call("sendPhoto", files={"photo": ("post.png", png, "image/png")},
                         chat_id=chat_id, caption=caption, caption_entities=entities,
                         reply_markup=markup)

    def edit_photo(self, chat_id, message_id, png: bytes, caption, entities, markup):
        media = {"type": "photo", "media": "attach://photo", "caption": caption,
                 "caption_entities": entities}
        return self.call("editMessageMedia", files={"photo": ("post.png", png, "image/png")},
                         chat_id=chat_id, message_id=message_id, media=media, reply_markup=markup)

    def edit_caption(self, chat_id, message_id, caption, entities, markup):
        return self.call("editMessageCaption", chat_id=chat_id, message_id=message_id,
                         caption=caption, caption_entities=entities, reply_markup=markup)

    def edit_markup(self, chat_id, message_id, markup):
        return self.call("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id,
                         reply_markup=markup)

    def answer(self, callback_id, text=None):
        try:
            self.call("answerCallbackQuery", callback_query_id=callback_id, text=text)
        except RuntimeError:
            pass  # кнопка старше 15 минут — Telegram уже не принимает ответ, это нормально

    def send(self, chat_id, text, reply_to=None):
        return self.call("sendMessage", chat_id=chat_id, text=text,
                         reply_parameters={"message_id": reply_to} if reply_to else None)

    def updates(self, offset, wait=0):
        """wait > 0 — довге опитування: Telegram тримає запит, доки не прийде подія."""
        data = {"offset": offset, "timeout": wait,
                "allowed_updates": json.dumps(["message", "callback_query"])}
        r = requests.post(API.format(token=self.token, method="getUpdates"), data=data, timeout=wait + 30)
        res = r.json()
        if not res.get("ok"):
            raise RuntimeError(f"getUpdates: {res.get('description')}")
        return res["result"]


def preview_markup(appid):
    return {"inline_keyboard": [
        [{"text": "Опублікувати зараз", "callback_data": f"pub:{appid}", "style": "success"},
         {"text": "В чергу", "callback_data": f"queue:{appid}", "style": "primary"}],
        [{"text": "О наступній :00", "callback_data": f"at:{appid}"},
         {"text": "Через годину", "callback_data": f"in1h:{appid}"}],
        [{"text": "Інші скріншоти", "callback_data": f"shot:{appid}"},
         {"text": "Інша обкладинка", "callback_data": f"cover:{appid}"}],
        [{"text": "Пропустити", "callback_data": f"skip:{appid}"}],
    ]}


def scheduled_markup(appid, when_text):
    return {"inline_keyboard": [
        [{"text": f"Заплановано на {when_text}", "callback_data": "noop"}],
        [{"text": "Опублікувати зараз", "callback_data": f"pub:{appid}"},
         {"text": "Скасувати", "callback_data": f"cancel:{appid}", "style": "danger"}],
    ]}


def status_markup(text):
    return {"inline_keyboard": [[{"text": text, "callback_data": "noop"}]]}


def publish(png: bytes, text: str, entities) -> int:
    """Публикует фото с подписью в канал от имени аккаунта из TG_SESSION."""
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    async def run():
        client = TelegramClient(StringSession(os.environ["TG_SESSION"]),
                                int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"])
        await client.connect()
        if not await client.is_user_authorized():
            raise RuntimeError("TG_SESSION недействительна — запусти login.py заново")
        channel = os.environ["TG_CHANNEL"].strip()
        await client.get_dialogs()  # чтобы найти приватный канал по ID
        target = int(channel) if channel.lstrip("-").isdigit() else channel
        f = io.BytesIO(png)
        f.name = "post.png"
        msg = await client.send_file(target, f, caption=text, formatting_entities=entities,
                                     force_document=False)
        await client.disconnect()
        return msg.id

    return asyncio.run(run())
