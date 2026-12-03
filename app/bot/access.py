"""Access control for the Telegram bot.

The bot is an internal tool: only staff listed in TELEGRAM_ALLOWED_IDS
(plus admins from TELEGRAM_ADMIN_IDS) may use it. Everyone else can only
call /my_id, so they can send their ID to an admin.

The middleware also enforces a file size limit before any handler downloads
a document, so a stranger or a careless user cannot exhaust server memory.
"""
from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from app.bot import config

logger = logging.getLogger(__name__)

PUBLIC_COMMANDS = {"/my_id"}

ACCESS_DENIED_TEXT = (
    "⛔ У вас нет доступа к этому боту.\n"
    "Ваш Telegram ID: <code>{user_id}</code>\n"
    "Передайте его администратору, чтобы вас добавили."
)


def _command_of(message: Message) -> str | None:
    text = (message.text or "").strip()
    if not text.startswith("/"):
        return None
    # "/my_id@SomeBot args" -> "/my_id"
    return text.split()[0].split("@")[0].lower()


class AccessMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        user_id = user.id if user else None

        if isinstance(event, Message):
            if not config.is_allowed_user(user_id):
                if _command_of(event) in PUBLIC_COMMANDS:
                    return await handler(event, data)
                logger.warning("Blocked message from non-staff user %s", user_id)
                await event.answer(
                    ACCESS_DENIED_TEXT.format(user_id=user_id), parse_mode="HTML"
                )
                return None

            media = (
                event.document
                or event.voice
                or event.audio
                or event.video
                or event.video_note
            )
            if media and media.file_size:
                limit = config.max_file_bytes_for(user_id)
                if media.file_size > limit:
                    await event.answer(
                        f"❌ Файл слишком большой. Максимум — {limit // (1024 * 1024)} МБ."
                    )
                    return None

        elif isinstance(event, CallbackQuery):
            if not config.is_allowed_user(user_id):
                logger.warning("Blocked callback from non-staff user %s", user_id)
                await event.answer("Нет доступа", show_alert=True)
                return None

        return await handler(event, data)


def setup_access_control(dp) -> None:
    middleware = AccessMiddleware()
    dp.message.outer_middleware(middleware)
    dp.callback_query.outer_middleware(middleware)
    if not config.TELEGRAM_ALLOWED_IDS:
        logger.warning(
            "TELEGRAM_ALLOWED_IDS and TELEGRAM_ADMIN_IDS are empty: "
            "the bot will refuse everyone except /my_id."
        )
