"""Strict release claims shared by local direction and filing comparisons."""
from decimal import Decimal
import re


YEAR_OVER_YEAR = r"(?:year over year|year-over-year|yoy)"
QUARTER_OVER_QUARTER = r"(?:quarter over quarter|quarter-over-quarter|qoq|sequentially)"
RATE_SUBJECTS = {"Revenues": "revenue", "NetIncomeLoss": "net income"}
_AMOUNT = re.compile(
    r"(quarterly )?(revenue|net income|net loss)( for the quarter)? (?:was|totaled) (?:USD |US\$ ?)"
    r"((?:[1-9][0-9]{0,2}(?:,[0-9]{3}){1,4}|0|[1-9][0-9]{0,14})(?:\.[0-9]{1,6})?)"
    r"(?: (thousand|million|billion))?\.?", re.I | re.ASCII)


def _reported_amount(basis, text):
    """Require an unqualified statement about the quarter in explicitly identified US dollars."""
    match = _AMOUNT.fullmatch(" ".join(text.split()))
    if not match or bool(match[1]) == bool(match[3]):
        return None
    subject = match[2].lower()
    if basis != ("Revenues" if subject == "revenue" else "NetIncomeLoss"):
        return None
    number = Decimal(match[4].replace(",", ""))
    scale = {"": 0, "thousand": 3, "million": 6, "billion": 9}[(match[5] or "").lower()]
    amount = number.scaleb(scale)
    if amount > Decimal("1e20") or (subject == "net loss" and not amount):
        return None
    # Preserve trailing zeros. A figure in tenths of millions has a half-step of USD 50,000.
    half_step = Decimal("0.5").scaleb(scale + number.as_tuple().exponent)
    return (-amount if subject == "net loss" else amount), half_step


_MOVEMENT = r"(revenue|net income) (grew|rose|increased|fell|declined|decreased|dropped) "
_UP = ("grew", "rose", "increased")
_DIRECTION = re.compile(_MOVEMENT + YEAR_OVER_YEAR + r"\.?", re.I | re.ASCII)
_RATE = {window: re.compile(
    _MOVEMENT +
    r"(?:by )?([0-9]{1,9}(?:\.[0-9]{1,4})?)% " + window + r"\.?", re.I | re.ASCII)
    for window in (YEAR_OVER_YEAR, QUARTER_OVER_QUARTER)}


def reported_yoy_direction(basis, text):
    """Only an explicit direction without a number. Denials allow an unchanged result."""
    match = _DIRECTION.fullmatch(" ".join(text.split()))
    if match and match[1].lower() == RATE_SUBJECTS.get(basis):
        return "Up" if match[2].lower() in _UP else "Down"
    return None


def _reported_rate(basis, text, *, window=YEAR_OVER_YEAR):
    """A single past-tense statement with an explicit comparison period, never an inferred segment or basis."""
    subject = RATE_SUBJECTS.get(basis)
    match = _RATE[window].fullmatch(" ".join(text.split()))
    if not match or match[1].lower() != subject:
        return None
    rate = Decimal(match[3])
    if not rate:
        return None
    return rate if match[2].lower() in _UP else -rate


_PAIRED = {window: re.compile(
    r"(.+), (up|down) ([0-9]{1,9}(?:\.[0-9]{1,4})?)% " + window + r"\.?", re.I | re.ASCII)
    for window in (YEAR_OVER_YEAR, QUARTER_OVER_QUARTER)}


def paired_amount_rate(basis, text, *, window=YEAR_OVER_YEAR):
    """Require one positive quarterly amount and a rate for the requested window in the same sentence."""
    pair = _PAIRED[window].fullmatch(" ".join(text.split()))
    if not pair or pair[1].endswith("."):
        return None
    amount = _reported_amount(basis, pair[1])
    rate = Decimal(pair[3])
    if not amount or amount[0] <= 0 or not rate:
        return None
    return amount, rate if pair[2].lower() == "up" else -rate


def amount_check(actual, amount, half_step):
    difference = abs(actual - amount)
    if actual * amount < 0:
        return "Opposite sign"
    if not difference:
        return "Exact"
    if difference == half_step:
        return "Check rounding"
    return "Matches rounding" if difference < half_step else "Different amount"


def rate_half_step(rate):
    return Decimal("0.5").scaleb(rate.as_tuple().exponent)


def rate_check(actual, rate):
    tolerance = rate_half_step(rate)
    if actual * rate < 0:
        return "Opposite direction"
    difference = abs(actual - rate)
    if difference == tolerance:
        return "Check rounding"
    return "Matches rounding" if difference < tolerance else "Different rate"
