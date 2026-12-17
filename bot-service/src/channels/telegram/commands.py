from __future__ import annotations

# Меню команд бота в Telegram. Имя команды Telegram принимает только из [a-z0-9_],
# поэтому вызов администратора здесь `admin_help`. Диспетчер sender-service также
# понимает старый псевдоним `/admin-help`. Это полный
# список команд, регистрируемых в публичном меню.
BOT_COMMANDS: list[dict[str, str]] = [
    {"command": "start", "description": "Регистрация в системе"},
    {"command": "help", "description": "Памятка по работе с ботом"},
    {"command": "statistics", "description": "Моя успеваемость и бонусы"},
    {"command": "initiative", "description": "Мои бонусы за инициативность"},
    {"command": "admin_help", "description": "Помощь администратора"},
]
