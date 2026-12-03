from __future__ import annotations

import io
import zipfile
from typing import Optional

import openpyxl

from app.services.request_check.schemas import RequestLine

_SKU_ALIASES = {"sku", "артикул", "код", "товарный код"}
_QTY_ALIASES = {"qty", "quantity", "количество", "кол-во", "заказ", "нужно"}


# A request is a list of SKUs, so these limits are far above real files and
# stop a small crafted .xlsx from expanding to gigabytes in memory.
MAX_ROWS = 5000
MAX_COLS = 50
MAX_UNCOMPRESSED_XML_BYTES = 50 * 1024 * 1024


class ExcelRequestTooLarge(ValueError):
    """The uploaded request file is too large to check."""


def _check_uncompressed_size(file_bytes: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            total = sum(
                info.file_size
                for info in zf.infolist()
                if info.filename.startswith("xl/worksheets/")
                or info.filename == "xl/sharedStrings.xml"
            )
    except zipfile.BadZipFile as exc:
        raise ValueError("Файл не похож на .xlsx") from exc
    if total > MAX_UNCOMPRESSED_XML_BYTES:
        raise ExcelRequestTooLarge("Файл заявки слишком большой")


def parse_excel_request(file_bytes: bytes) -> list[RequestLine]:
    _check_uncompressed_size(file_bytes)
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    try:
        ws = wb.worksheets[0]
        # Ignore the <dimension> the file declares: openpyxl would pad every
        # row to that width.
        ws.reset_dimensions()
        rows = []
        for row in ws.iter_rows(max_col=MAX_COLS, values_only=True):
            if len(rows) >= MAX_ROWS + 1:  # +1 for a header row
                raise ExcelRequestTooLarge(
                    f"В заявке больше {MAX_ROWS} строк"
                )
            rows.append(row)
    finally:
        wb.close()
    if not rows:
        return []

    # пробуем найти заголовки в первой строке
    sku_col, qty_col = _find_columns(rows[0])

    # если заголовков нет — считаем что первая колонка это SKU, без qty
    if sku_col is None:
        data_rows = rows
        qty_col = None
        sku_col = 0
    else:
        data_rows = rows[1:]

    result = []
    for row in data_rows:
        if not row or all(v is None for v in row):
            continue

        raw_sku = _get_cell(row, sku_col)
        if not raw_sku:
            continue

        sku = str(raw_sku).upper().strip()
        if not sku:
            continue

        qty = 1
        if qty_col is not None:
            qty = _parse_qty(_get_cell(row, qty_col))

        result.append(RequestLine(raw=str(raw_sku), sku=sku, requested_qty=qty))

    return result


def _find_columns(header_row) -> tuple[Optional[int], Optional[int]]:
    sku_col = None
    qty_col = None
    for idx, cell in enumerate(header_row):
        if cell is None:
            continue
        val = str(cell).lower().strip()
        if val in _SKU_ALIASES and sku_col is None:
            sku_col = idx
        if val in _QTY_ALIASES and qty_col is None:
            qty_col = idx
    return sku_col, qty_col


def _get_cell(row, idx: int):
    if idx < len(row):
        return row[idx]
    return None


def _parse_qty(value) -> int:
    if value is None:
        return 1
    try:
        qty = int(float(str(value)))
        return max(1, qty)
    except (ValueError, TypeError):
        return 1
