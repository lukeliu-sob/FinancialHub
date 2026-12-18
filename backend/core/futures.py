"""Deterministic quarterly roll calendar for equity index futures (REQ-FH-027).

CME equity index futures (e.g. Nasdaq-100, root NQ) trade in a March, June, September,
December cycle, expire on the third Friday of the contract month, and roll to the next
contract 8 calendar days before expiry. This module describes that calendar only; the
continuous price series from the Market Provider may switch contracts on another day.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

QUARTERLY_MONTH_CODES: dict[int, str] = {3: "H", 6: "M", 9: "U", 12: "Z"}
ROLL_DAYS_BEFORE_EXPIRY = 8


def third_friday(year: int, month: int) -> date:
    """Third Friday of a month: the first Friday on or after the 15th."""
    fifteenth = date(year, month, 15)
    return fifteenth + timedelta(days=(4 - fifteenth.weekday()) % 7)


def roll_date(year: int, month: int) -> date:
    """Roll Date of a quarterly contract: 8 calendar days before its third-Friday expiry."""
    return third_friday(year, month) - timedelta(days=ROLL_DAYS_BEFORE_EXPIRY)


@dataclass(frozen=True)
class FrontContract:
    root: str
    code: str
    contract_month: date
    expiry: date
    roll_date: date


def front_quarterly_contract(root: str, as_of: date) -> FrontContract:
    """The nearest quarterly contract whose Roll Date is after `as_of`."""
    root = root.strip().upper()
    for year in (as_of.year, as_of.year + 1):
        for month, letter in QUARTERLY_MONTH_CODES.items():
            rd = roll_date(year, month)
            if rd > as_of:
                return FrontContract(
                    root=root,
                    code=f"{root}{letter}{year % 100:02d}",
                    contract_month=date(year, month, 1),
                    expiry=third_friday(year, month),
                    roll_date=rd,
                )
    raise AssertionError("unreachable: a December roll date always follows any date in the same year")
