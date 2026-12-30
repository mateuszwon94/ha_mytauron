"""Conservative invoice PDF matching helpers."""

from datetime import date, datetime
import re


DATE_RANGE = re.compile(
    r"(?<!\d)(\d{2}[./-]\d{2}[./-]\d{4})\s*(?:-|–|—|do)\s*"
    r"(\d{2}[./-]\d{2}[./-]\d{4})(?!\d)",
    re.IGNORECASE,
)


def match_usage_points(text: str, numbers: list[str]) -> set[str]:
    matches = set()
    for number in numbers:
        normalized = re.sub(r"[\s./-]", "", number)
        if len(normalized) < 8 or not normalized.isalnum():
            continue
        pattern = r"(?<!\w)" + r"[\s./-]*".join(map(re.escape, normalized)) + r"(?!\w)"
        if re.search(pattern, text, re.IGNORECASE):
            matches.add(number)
    return matches


def billing_period(text: str) -> tuple[date, date] | None:
    ranges = set()
    for match in DATE_RANGE.finditer(text):
        try:
            start, end = (
                datetime.strptime(re.sub(r"[/-]", ".", part), "%d.%m.%Y").date()
                for part in match.groups()
            )
        except ValueError:
            continue
        if start <= end:
            ranges.add((start, end))
    return next(iter(ranges)) if len(ranges) == 1 else None