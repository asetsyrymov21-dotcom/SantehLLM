"""Helpers for writing untrusted text into openpyxl worksheets.

openpyxl turns any string that starts with "=" into a formula, so a SKU or
product name such as ``=HYPERLINK(...)`` taken from a customer request or a
supplier catalog would become a live formula in the generated report.
``set_text`` writes the value and forces such strings to stay plain text.
"""
from __future__ import annotations

from typing import Any


def set_text(cell, value: Any):
    """Assign ``value`` to ``cell``; a string is always stored as text, never a formula."""
    cell.value = value
    if isinstance(value, str) and cell.data_type == "f":
        cell.data_type = "s"
    return cell
