from src.channels.max.commands import BOT_COMMANDS as MAX_BOT_COMMANDS
from src.channels.telegram.commands import BOT_COMMANDS as TELEGRAM_BOT_COMMANDS


def test_only_public_commands_are_registered_in_max():
    assert [command["name"] for command in MAX_BOT_COMMANDS] == [
        "start",
        "help",
        "statistics",
        "initiative",
        "admin_help",
    ]


def test_only_public_commands_are_registered_in_telegram():
    # Telegram Bot API does not allow a hyphen in command names.
    assert [command["command"] for command in TELEGRAM_BOT_COMMANDS] == [
        "start",
        "help",
        "statistics",
        "initiative",
        "admin_help",
    ]


def test_admin_help_has_the_same_description_in_both_menus():
    expected = "Помощь администратора"
    assert MAX_BOT_COMMANDS[-1]["description"] == expected
    assert TELEGRAM_BOT_COMMANDS[-1]["description"] == expected
