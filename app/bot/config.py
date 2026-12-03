from __future__ import annotations

import os
from dotenv import load_dotenv

load_dotenv()


def _parse_ids(raw: str | None) -> set[int]:
    return {
        int(value.strip())
        for value in (raw or "").split(",")
        if value.strip().isdigit()
    }


API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000/api/v1")
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_API_BASE_URL = os.getenv("TELEGRAM_API_BASE_URL", "").rstrip("/")

# Hard limit for admins (local Bot API server allows up to 2000 MB).
TELEGRAM_MAX_DOWNLOAD_MB = int(os.getenv("TELEGRAM_MAX_DOWNLOAD_MB", "20"))
# Limit for regular staff, so nobody can exhaust server memory with a huge file.
TELEGRAM_USER_MAX_FILE_MB = int(os.getenv("TELEGRAM_USER_MAX_FILE_MB", "20"))

TELEGRAM_ADMIN_IDS = _parse_ids(os.getenv("TELEGRAM_ADMIN_IDS"))
# Staff allowed to use the bot. Admins are always allowed.
TELEGRAM_ALLOWED_IDS = _parse_ids(os.getenv("TELEGRAM_ALLOWED_IDS")) | TELEGRAM_ADMIN_IDS

if not BOT_TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")


def is_admin_user(user_id: int | None) -> bool:
    return user_id is not None and user_id in TELEGRAM_ADMIN_IDS


def is_allowed_user(user_id: int | None) -> bool:
    return user_id is not None and user_id in TELEGRAM_ALLOWED_IDS


def max_file_bytes_for(user_id: int | None) -> int:
    mb = TELEGRAM_MAX_DOWNLOAD_MB if is_admin_user(user_id) else min(
        TELEGRAM_USER_MAX_FILE_MB, TELEGRAM_MAX_DOWNLOAD_MB
    )
    return mb * 1024 * 1024
