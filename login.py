"""Одноразовый вход во второй аккаунт Telegram. Запускать на своём компьютере:

    pip install telethon
    python login.py

Скрипт спросит api_id, api_hash (с my.telegram.org), номер телефона, код и облачный пароль,
а в конце напечатает строку сессии. Её нужно вставить в GitHub Secrets как TG_SESSION.
Никому не показывай эту строку: она даёт полный доступ к аккаунту.
"""
from telethon.sessions import StringSession
from telethon.sync import TelegramClient

api_id = int(input("api_id: ").strip())
api_hash = input("api_hash: ").strip()

with TelegramClient(StringSession(), api_id, api_hash) as client:
    me = client.get_me()
    print(f"\nВошли как: {me.first_name} (@{me.username})")
    print("\nTG_SESSION (скопируй целиком одной строкой):\n")
    print(client.session.save())
