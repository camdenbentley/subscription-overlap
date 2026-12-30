"""Export expected subscription renewals as an iCalendar file (RFC 5545)."""
from __future__ import annotations

import calendar
import hashlib
import json
from collections import Counter
from datetime import date, timedelta

from .detect import CADENCES, advance
from .errors import InputError


def escape(value: object) -> str:
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    return "".join(c for c in text if ord(c) >= 32 and ord(c) != 127)


def fold(line: str) -> str:
    """Fold at 75 UTF-8 octets without splitting a character."""
    parts = []
    current = ""
    size = 0
    for char in line:
        n = len(char.encode("utf-8", errors="replace"))
        if size + n > 75:
            parts.append(current)
            current = " " + char
            size = 1 + n
        else:
            current += char
            size += n
    parts.append(current)
    return "\r\n".join(parts)


def _anchor(sub: dict, last: date) -> int:
    """Estimate the billing day of the month, preserving month-end billing."""
    dates = [date.fromisoformat(c["date"]) for c in sub.get("charges", [])]
    if not dates:
        return last.day
    counts = Counter(d.day for d in dates)
    if len(dates) >= 2 and all(d.day == calendar.monthrange(d.year, d.month)[1] for d in dates):
        return 31
    return max(counts, key=lambda d: (counts[d], d == dates[-1].day))


def render_calendar(report: dict, days: int = 365, reminder_days: int = 3) -> str:
    """Create all-day events for active subscriptions, starting on the as-of date."""
    if not 1 <= days <= 3650:
        raise InputError("--calendar-days must be between 1 and 3650")
    if not -1 <= reminder_days <= 365:
        raise InputError("--reminder-days must be between 0 and 365, or -1 to disable reminders")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//subscription-overlap//Renewal reminders//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Subscription renewals",
    ]
    if report.get("as_of"):
        start = date.fromisoformat(report["as_of"])
        end_ordinal = start.toordinal() + days
        events = []
        groups: Counter = Counter()
        subs = sorted(report["subscriptions"],
                      key=lambda s: (s["merchant"].casefold(), s["currency"], s["cadence"],
                                     s["first_charge"], s["last_amount"]))
        for sub in subs:
            identity = json.dumps([sub["merchant"].casefold(), sub["currency"], sub["cadence"]],
                                  ensure_ascii=False)
            occurrence = groups[identity]
            groups[identity] += 1
            if sub["status"] != "active":
                continue
            cadence = CADENCES[sub["cadence"]]
            last = date.fromisoformat(sub["last_charge"])
            anchor = _anchor(sub, last) if cadence.months else None
            title = f'{sub["merchant"]} renewal ({sub["currency"]} {sub["last_amount"]})'
            description = [
                f'Expected {sub["cadence"]} charge: {sub["currency"]} {sub["last_amount"]}.',
                f'Last recorded charge: {sub["last_charge"]}.',
                "Date estimated from previous transactions; check with the provider.",
            ]
            for f in report["flags"]:
                if f.get("subscription") == sub["id"] and not f.get("refunded", False):
                    description.append(f["message"])
            for overlap in report["overlaps"]:
                if sub["id"] in overlap["review"]:
                    description.append(
                        f'Overlaps with other services in {overlap["category"]}: '
                        + ", ".join(overlap["merchants"]) + ". Consider reviewing before renewal.")
            cycle = 1
            while True:
                day = advance(last, cadence, cycle, anchor)
                if day.toordinal() >= end_ordinal:
                    break
                if day >= start:
                    uid = hashlib.sha256(
                        f"{identity}|{occurrence}|{day.isoformat()}".encode("utf-8")).hexdigest()[:32]
                    events.append((day, sub["merchant"].casefold(), uid, sub, title, "\n".join(description)))
                cycle += 1
        stamp = start.strftime("%Y%m%d") + "T000000Z"
        for day, _, uid, sub, title, description in sorted(events, key=lambda e: e[:3]):
            lines += [
                "BEGIN:VEVENT",
                f"UID:{uid}@subscription-overlap",
                f"DTSTAMP:{stamp}",
                f"DTSTART;VALUE=DATE:{day.isoformat().replace('-', '')}",
            ]
            if day < date.max:
                next_day = (day + timedelta(days=1)).isoformat().replace("-", "")
                lines.append(f"DTEND;VALUE=DATE:{next_day}")
            lines += [
                "SUMMARY:" + escape(title),
                "DESCRIPTION:" + escape(description),
                "CATEGORIES:" + ",".join(escape(c) for c in sub["categories"]),
                "STATUS:" + ("TENTATIVE" if sub.get("tentative") or sub.get("confidence") == "low" else "CONFIRMED"),
                "TRANSP:TRANSPARENT",
            ]
            if reminder_days >= 0:
                # Remind at 09:00 local time; all-day events start at midnight.
                hours = reminder_days * 24 - 9
                trigger = f"-PT{hours}H" if hours > 0 else f"PT{-hours}H"
                lines += [
                    "BEGIN:VALARM",
                    "ACTION:DISPLAY",
                    "TRIGGER;RELATED=START:" + trigger,
                    "DESCRIPTION:" + escape(title),
                    "END:VALARM",
                ]
            lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(line) for line in lines) + "\r\n"
