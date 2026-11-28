"""Business rules for leave requests.

Everything here is pure Python (no database, no Flask) so it is easy to test.
"""
from datetime import date, timedelta

SUNDAY = 6                # date.weekday() value for Sunday
MAX_REASON_LENGTH = 200
MAX_LEAVE_SPAN_DAYS = 365


def parse_date(text):
    """Convert 'YYYY-MM-DD' text to a date. Return None if it is not a valid date."""
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def count_leave_days(start, end):
    """Count the days from start to end (both included), skipping Sundays."""
    total = 0
    current = start
    while current <= end:
        if current.weekday() != SUNDAY:
            total += 1
        current += timedelta(days=1)
    return total


def format_days(number):
    """Return '1 day' or '3 days' for use in messages."""
    return f"{number} day" if number == 1 else f"{number} days"


def validate_leave_request(from_text, to_text, reason, today=None):
    """Check a leave application against the date rules.

    Returns (errors, start, end, days). 'errors' is a list of messages; when it
    is empty the request is valid and 'days' is the number of leave days.
    """
    today = today or date.today()
    errors = []

    start = parse_date(from_text)
    end = parse_date(to_text)

    if start is None:
        errors.append("Enter a valid from date.")
    if end is None:
        errors.append("Enter a valid to date.")

    if not reason:
        errors.append("Enter a reason for the leave.")
    elif len(reason) > MAX_REASON_LENGTH:
        errors.append(f"Reason must be {MAX_REASON_LENGTH} characters or fewer.")

    if start and start < today:
        errors.append("From date cannot be in the past.")
    if start and end and end < start:
        errors.append("To date cannot be before the from date.")

    days = 0
    if start and end and not errors:
        if (end - start).days >= MAX_LEAVE_SPAN_DAYS:
            errors.append(f"Leave cannot span more than {MAX_LEAVE_SPAN_DAYS} days.")
        else:
            days = count_leave_days(start, end)
            if days == 0:
                errors.append("The selected dates only contain Sundays, which are not counted as leave.")

    return errors, start, end, days


def pretty_date(iso_text):
    """'2026-12-03' -> 'Thu, 03 Dec 2026'"""
    return date.fromisoformat(iso_text).strftime("%a, %d %b %Y")


def short_date(iso_text):
    """'2026-12-03' -> '03 Dec'"""
    return date.fromisoformat(iso_text).strftime("%d %b")
