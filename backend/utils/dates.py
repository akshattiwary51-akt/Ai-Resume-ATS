"""Employment date-range parsing (deterministic, no inference beyond the text)."""
import re
from datetime import date
from typing import List, Optional, Tuple

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
          r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?")
_POINT = rf"(?:{_MONTH}\s*'?\s*\d{{4}}|\d{{1,2}}/\d{{4}}|(?:19|20)\d{{2}})"
DATE_RANGE_RE = re.compile(
    rf"(?<![\w/])({_POINT})\s*(?:-|–|—|\bto\b)\s*({_POINT}|present|current|now|till date)(?![\w/])",
    re.IGNORECASE)


def _parse_point(value: str, today: date) -> Optional[Tuple[int, bool]]:
    """Return (month index, month_was_given)."""
    v = value.strip().lower()
    if v in ("present", "current", "now", "till date"):
        return today.year * 12 + today.month - 1, True
    year = re.search(r"(?:19|20)\d{2}", v)
    if not year:
        return None
    y = int(year.group())
    if v[:3] in _MONTHS:
        return y * 12 + _MONTHS[v[:3]] - 1, True
    numeric = re.match(r"(\d{1,2})/", v)
    if numeric:
        month = int(numeric.group(1))
        return (y * 12 + month - 1, True) if 1 <= month <= 12 else None
    return y * 12, False


def range_to_interval(start: str, end: str, today: Optional[date] = None) -> Optional[Tuple[int, int]]:
    """Half-open [start, end) month interval, or None if invalid."""
    today = today or date.today()
    a, b = _parse_point(start, today), _parse_point(end, today)
    if a is None or b is None:
        return None
    first, last = a[0], b[0]
    if b[1]:
        last += 1          # "Jan 2023 - Mar 2023" covers three months
    now = today.year * 12 + today.month
    last = min(last, now)
    return (first, last) if last > first else None


def total_months(text: str, today: Optional[date] = None) -> Optional[int]:
    """Months covered by all date ranges in *text*, overlaps counted once."""
    intervals: List[Tuple[int, int]] = []
    for match in DATE_RANGE_RE.finditer(text or ""):
        interval = range_to_interval(match.group(1), match.group(2), today)
        if interval:
            intervals.append(interval)
    if not intervals:
        return None
    intervals.sort()
    total, (cur_start, cur_end) = 0, intervals[0]
    for start, end in intervals[1:]:
        if start <= cur_end:
            cur_end = max(cur_end, end)
        else:
            total += cur_end - cur_start
            cur_start, cur_end = start, end
    return total + cur_end - cur_start
