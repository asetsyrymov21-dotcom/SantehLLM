from __future__ import annotations

import asyncio
import html
import io
import logging

import httpx
from aiogram import Router, types, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext

from app.bot.states import StockImportStates
from app.bot.api_client import APIClient
from app.bot.config import TELEGRAM_MAX_DOWNLOAD_MB, is_admin_user
from app.bot.keyboards import IMPORT_STOCK_BUTTON
from app.bot.stock_report import format_price_list_report, format_stock_import_report
from app.services.stock_import.onec_price_list import looks_like_onec_price_list
from app.bot.handlers.menu_actions import (
    STOCK_IMPORT_INSTRUCTION,
    handle_menu_action,
)

router = Router()
logger = logging.getLogger(__name__)

MAX_TELEGRAM_DOWNLOAD_BYTES = TELEGRAM_MAX_DOWNLOAD_MB * 1024 * 1024
SUPPORTED_STOCK_EXTENSIONS = (".xlsx", ".csv", ".txt")


def _format_report(data: dict) -> str:
    return format_stock_import_report(data)


ADMIN_ONLY_TEXT = "Загрузку остатков выполняет администратор."


def _sender_is_admin(message: types.Message) -> bool:
    return is_admin_user(message.from_user.id if message.from_user else None)


@router.message(F.text == IMPORT_STOCK_BUTTON)
async def enter_stock_import_mode(message: types.Message, state: FSMContext):
    if not _sender_is_admin(message):
        await message.answer(ADMIN_ONLY_TEXT)
        return
    await state.set_state(StockImportStates.awaiting_stock_file)
    await message.answer(STOCK_IMPORT_INSTRUCTION, parse_mode="HTML")


@router.message(StockImportStates.awaiting_stock_file, F.document)
async def handle_stock_file(message: types.Message, state: FSMContext):
    # Re-check here too: FSM state alone is not an authorization check.
    if not _sender_is_admin(message):
        await state.clear()
        await message.answer(ADMIN_ONLY_TEXT)
        return

    doc = message.document

    filename = doc.file_name or ""

    if not filename.lower().endswith(SUPPORTED_STOCK_EXTENSIONS):
        await message.answer(
            "❌ Нужен файл с остатками.\n\n"
            "Проверьте, что это Excel-файл с колонками "
            "<b>Артикул</b> и <b>Количество</b>.",
            parse_mode="HTML",
        )
        return

    if doc.file_size and doc.file_size > MAX_TELEGRAM_DOWNLOAD_BYTES:
        await message.answer(
            "❌ Файл слишком большой для загрузки через Telegram-бота.\n\n"
            "Попробуйте отправить файл ещё раз или передайте его администратору "
            "для серверной загрузки.",
            parse_mode="HTML",
        )
        return

    await message.answer(
        "⏳ Читаю файл, запускаю импорт...\n\n"
        "Если файл большой, это может занять несколько минут."
    )

    # Скачиваем файл в память
    file_io = io.BytesIO()
    try:
        await message.bot.download(doc, destination=file_io)
    except TelegramBadRequest as e:
        if "file is too big" in str(e).lower():
            await message.answer(
                "❌ Файл слишком большой для загрузки через Telegram-бота.\n\n"
                "Попробуйте отправить файл ещё раз или передайте его администратору "
                "для серверной загрузки.",
                parse_mode="HTML",
            )
            return
        raise
    file_bytes = file_io.getvalue()

    # Pick the importer by the file's format: a 1C price list brings products,
    # prices and stock; anything else goes to the article + quantity import.
    is_price_list = filename.lower().endswith(".xlsx") and await asyncio.to_thread(
        looks_like_onec_price_list, file_bytes
    )

    api = APIClient()
    try:
        if is_price_list:
            result = await api.import_price_list(file_bytes, filename)
        else:
            result = await api.import_stock(file_bytes, filename)
    except httpx.HTTPStatusError as e:
        detail = str(e)
        try:
            payload = e.response.json()
            detail = payload.get("detail") or detail
        except Exception:
            pass
        await message.answer(
            f"❌ Ошибка при импорте:\n<code>{html.escape(detail)}</code>",
            parse_mode="HTML",
        )
        return
    except httpx.TimeoutException:
        await message.answer(
            "⏱ Импорт занимает слишком много времени.\n\n"
            "Файл мог быть большим или API всё ещё обрабатывает данные. "
            "Проверьте остатки чуть позже или отправьте файл ещё раз, если отчёт не появится.",
            parse_mode="HTML",
        )
        return
    except Exception:
        logger.exception("Stock import failed")
        await message.answer(
            "❌ Ошибка при импорте. Подробности записаны в лог сервера."
        )
        return
    finally:
        await api.close()

    report_text = (
        format_price_list_report(result) if is_price_list else _format_report(result)
    )
    await message.answer(report_text, parse_mode="HTML")

    # Остаёмся в том же состоянии — можно загрузить ещё один файл
    await state.set_state(StockImportStates.awaiting_stock_file)


@router.message(StockImportStates.awaiting_stock_file, F.text)
async def stock_import_text_fallback(message: types.Message, state: FSMContext):
    if await handle_menu_action(message, state):
        return
    await message.answer(
        "📎 Пожалуйста, отправьте файл <b>.xlsx</b> с остатками",
        parse_mode="HTML",
    )
