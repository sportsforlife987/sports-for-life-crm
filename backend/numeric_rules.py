"""Explicit numeric rules for Lead Number and measures."""
import re
from decimal import Decimal, InvalidOperation

INTEGER_COLUMNS = {'lead number', 'lead phone follow uptask count', 'phone call count', 'counter'}
AMOUNT_COLUMNS = {'total amount paid'}

def numeric_cell(header, value):
    """Return (numeric XML literal, display format), or None for a text field.

    Excel guarantees 15 significant decimal digits. Reject values outside that
    limit rather than silently rounding; never infer types from identifier values.
    """
    name = header.strip().casefold()
    # Lead Number must always be a safe integer, never a text fallback.
    if name == 'lead number':
        text = value.strip()
        if not re.fullmatch(r'[0-9]+', text):
            return None
        canonical = text.lstrip('0') or '0'
        if len(canonical) > 15:
            return None
        return canonical, '0'
    if name not in INTEGER_COLUMNS | AMOUNT_COLUMNS:
        return None
    text = value.strip()
    if not re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?', text):
        raise ValueError(f'Expected a numeric value, received {value!r}.')
    try:
        number = Decimal(text)
    except InvalidOperation as error:
        raise ValueError(f'Invalid numeric value: {value!r}.') from error
    if not number.is_finite():
        raise ValueError('Numbers must be finite.')
    if name in INTEGER_COLUMNS and number != number.to_integral_value():
        raise ValueError(f'Count must be a whole number, received {value!r}.')
    # Work directly on the decimal tuple: normalize() uses context precision.
    digits = list(number.as_tuple().digits)
    exponent = number.as_tuple().exponent
    while len(digits) > 1 and digits[-1] == 0:
        digits.pop()
        exponent += 1
    if len(digits) > 15 or (number and not -307 <= number.adjusted() <= 307):
        raise ValueError('Value exceeds safe Excel numeric precision/range; no output was saved.')
    if name in INTEGER_COLUMNS:
        return format(number, '.0f'), '0'
    places = max(0, -exponent) if number else 0
    if places > 15:
        raise ValueError('Amount requires more than 15 decimal places; no output was saved.')
    return format(number, 'f'), '#,##0.' + '0' * max(2, places)
