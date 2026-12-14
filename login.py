"""Одноразовий вхід у другий акаунт Telegram для публікації постів.

Скрипт запитує api_id та api_hash з my.telegram.org, номер телефону, код і хмарний пароль,
а наприкінці виводить рядок сесії для секрету TG_SESSION.
Нікому не показуй цей рядок: він дає повний доступ до акаунта.
"""
from telethon.sessions import StringSession
from telethon.sync import TelegramClient

api_id = int(input("api_id: ").strip())
api_hash = input("api_hash: ").strip()

with TelegramClient(StringSession(), api_id, api_hash) as client:
    me = client.get_me()
    print(f"\nВхід виконано: {me.first_name} (@{me.username})")
    print("\nTG_SESSION (скопіюй повністю одним рядком):\n")
    print(client.session.save())
