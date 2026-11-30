"""Kwoty w złotych, przechowywane w groszach."""
import re

from .errors import UserError

MAX_MONEY = 10_000_000  # 100 000 zł w groszach


def parse_money(text: str, limit: int = MAX_MONEY) -> int:
    match = re.fullmatch(r"([0-9]{1,9})(?:[.,]([0-9]{1,2}))?", "".join(text.split()).removesuffix("zł"))
    if not match:
        raise UserError("Wpisz kwotę w złotych, np. 250 albo 250,50.")
    grosze = int(match[1]) * 100 + int((match[2] or "").ljust(2, "0"))
    if grosze > limit:
        raise UserError("Kwota jest za duża.")
    return grosze
