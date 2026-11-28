"""Turns leave requests into the numbers the dashboard charts need.

No Flask and no database here: functions receive rows and return plain data.
"""
from datetime import date, timedelta

import rules

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
STATUSES = ("Pending", "Approved", "Rejected")


def days_by_month(requests, year, statuses):
    """Leave days (Sundays excluded) falling in each month of 'year' for the given statuses."""
    totals = [0] * 12
    for request in requests:
        if request["status"] not in statuses:
            continue
        day = date.fromisoformat(request["from_date"])
        end = date.fromisoformat(request["to_date"])
        while day <= end:
            if day.year == year and day.weekday() != rules.SUNDAY:
                totals[day.month - 1] += 1
            day += timedelta(days=1)
    return totals


def make_bars(values):
    """Monthly values -> bar descriptions with a height in percent of the highest bar."""
    peak = max(values) or 1
    bars = []
    for index, value in enumerate(values):
        height = max(round(value / peak * 100), 6) if value else 0
        bars.append({"label": MONTHS[index], "value": value, "height": height})
    return bars


def make_donut(items):
    """items = [(label, value, css_class)] -> segments with dash length and offset (0-100 scale)."""
    total = sum(value for _, value, _ in items)
    segments, offset = [], 0.0
    for label, value, css in items:
        length = round(value / total * 100, 2) if total else 0
        segments.append({"label": label, "value": value, "css": css,
                         "length": length, "offset": round(offset, 2)})
        offset += length
    return segments


def status_counts(requests):
    counts = {status: 0 for status in STATUSES}
    for request in requests:
        counts[request["status"]] += 1
    return counts


def summarize_requests(requests, today=None):
    """Totals shown on the employee dashboard and profile."""
    today = (today or date.today()).isoformat()
    summary = {"total": len(requests), "approved_days": 0, "pending_days": 0, "next_leave": None}
    summary.update({status.lower(): 0 for status in STATUSES})

    upcoming = []
    for request in requests:
        summary[request["status"].lower()] += 1
        if request["status"] == "Approved":
            summary["approved_days"] += request["days"]
            if request["to_date"] >= today:
                upcoming.append(request)
        elif request["status"] == "Pending":
            summary["pending_days"] += request["days"]

    if upcoming:
        summary["next_leave"] = min(upcoming, key=lambda r: r["from_date"])
    return summary


def build_timeline(requests, limit=8):
    """Everything the employee did, newest first: applied, approved, rejected."""
    events = []
    for request in requests:
        period = f"{rules.short_date(request['from_date'])} to {rules.short_date(request['to_date'])}"
        events.append({
            "date": request["applied_on"], "kind": "applied", "order": (request["applied_on"], request["id"], 0),
            "text": f"Applied for {rules.format_days(request['days'])} of leave ({period})",
        })
        if request["status"] != "Pending" and request["decided_on"]:
            events.append({
                "date": request["decided_on"], "kind": request["status"].lower(),
                "order": (request["decided_on"], request["id"], 1),
                "text": f"Leave {request['status'].lower()} for {period}",
            })
    events.sort(key=lambda e: e["order"], reverse=True)
    return events[:limit]


def tenure_text(joined_on, today=None):
    """'2022-08-01' -> '4 years 3 months'"""
    today = today or date.today()
    joined = date.fromisoformat(joined_on)
    months = (today.year - joined.year) * 12 + today.month - joined.month
    if today.day < joined.day:
        months -= 1
    if months < 1:
        return "Less than a month"
    years, months = divmod(months, 12)
    parts = []
    if years:
        parts.append(f"{years} year{'s' if years != 1 else ''}")
    if months:
        parts.append(f"{months} month{'s' if months != 1 else ''}")
    return " ".join(parts)
