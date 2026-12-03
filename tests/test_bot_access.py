"""Bot access control: only staff can use the bot, files are size-limited."""
from __future__ import annotations

import asyncio
import importlib
import sys
from unittest.mock import AsyncMock

import pytest

STAFF_ID = 111
ADMIN_ID = 222
STRANGER_ID = 999


@pytest.fixture()
def access(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:TEST")
    monkeypatch.setenv("TELEGRAM_ALLOWED_IDS", str(STAFF_ID))
    monkeypatch.setenv("TELEGRAM_ADMIN_IDS", str(ADMIN_ID))
    monkeypatch.setenv("TELEGRAM_USER_MAX_FILE_MB", "20")
    monkeypatch.setenv("TELEGRAM_MAX_DOWNLOAD_MB", "2000")
    for name in ("app.bot.config", "app.bot.access"):
        sys.modules.pop(name, None)
    module = importlib.import_module("app.bot.access")
    yield module
    for name in ("app.bot.config", "app.bot.access"):
        sys.modules.pop(name, None)


def _message(access, user_id: int, text: str | None = None, file_size: int | None = None):
    from aiogram.types import Chat, Document, Message, User
    import datetime as dt

    document = (
        Document(file_id="f", file_unique_id="u", file_name="a.xlsx", file_size=file_size)
        if file_size is not None
        else None
    )
    message = Message(
        message_id=1,
        date=dt.datetime.now(),
        chat=Chat(id=user_id, type="private"),
        from_user=User(id=user_id, is_bot=False, first_name="t"),
        text=text,
        document=document,
    )
    answer = AsyncMock()
    object.__setattr__(message, "answer", answer)
    return message, answer


def _run(access, event):
    handler = AsyncMock(return_value="handled")
    result = asyncio.run(access.AccessMiddleware()(handler, event, {}))
    return result, handler


def test_stranger_is_blocked(access):
    message, answer = _message(access, STRANGER_ID, text="/start")
    result, handler = _run(access, message)

    handler.assert_not_called()
    assert str(STRANGER_ID) in answer.call_args.args[0]
    assert result is None


def test_stranger_can_ask_for_own_id(access):
    message, _ = _message(access, STRANGER_ID, text="/my_id")
    result, handler = _run(access, message)

    handler.assert_called_once()
    assert result == "handled"


@pytest.mark.parametrize("user_id", [STAFF_ID, ADMIN_ID])
def test_staff_and_admins_pass(access, user_id):
    message, _ = _message(access, user_id, text="🔎 Поиск товара")
    _, handler = _run(access, message)

    handler.assert_called_once()


def test_big_file_from_staff_is_rejected_before_download(access):
    message, answer = _message(access, STAFF_ID, file_size=500 * 1024 * 1024)
    _, handler = _run(access, message)

    handler.assert_not_called()
    assert "20 МБ" in answer.call_args.args[0]


def test_admin_has_higher_file_limit(access):
    message, _ = _message(access, ADMIN_ID, file_size=500 * 1024 * 1024)
    _, handler = _run(access, message)

    handler.assert_called_once()


def test_stranger_callback_is_blocked(access):
    from aiogram.types import CallbackQuery, User

    callback = CallbackQuery(
        id="1",
        from_user=User(id=STRANGER_ID, is_bot=False, first_name="t"),
        chat_instance="c",
        data="sale_confirm:1",
    )
    answer = AsyncMock()
    object.__setattr__(callback, "answer", answer)
    _, handler = _run(access, callback)

    handler.assert_not_called()
    answer.assert_called_once()


def test_big_voice_from_staff_is_rejected_before_download(access):
    from aiogram.types import Chat, Message, User, Voice
    import datetime as dt

    message = Message(
        message_id=1,
        date=dt.datetime.now(),
        chat=Chat(id=STAFF_ID, type="private"),
        from_user=User(id=STAFF_ID, is_bot=False, first_name="t"),
        voice=Voice(
            file_id="v", file_unique_id="vu", duration=5, file_size=500 * 1024 * 1024
        ),
    )
    answer = AsyncMock()
    object.__setattr__(message, "answer", answer)

    _, handler = _run(access, message)

    handler.assert_not_called()
    assert "20 МБ" in answer.call_args.args[0]
