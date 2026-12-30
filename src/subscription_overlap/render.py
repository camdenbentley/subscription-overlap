"""Render subscription reports as text, Markdown, JSON, or CSV."""

from __future__ import annotations

import csv
import io
import json
import unicodedata
from decimal import Decimal
from typing import Optional

FORMATS = ("text", "markdown", "md", "json", "csv", "ics")
CSV_SECTIONS = ("subscriptions", "overlaps", "flags")


def clean(value: object) -> str:
    if value is None:
        return ""
    s = str(value)
    return "".join(" " if unicodedata.category(c).startswith("C") else c for c in s)


def cash(value: str, currency: str) -> str:
    n = Decimal(value)
    if currency == "USD":
        return ("-$" if n < 0 else "$") + f"{abs(n):,.2f}"
    return f"{currency} {n:,.2f}"


def status_label(s: str) -> str:
    return "possibly cancelled" if s == "possibly_cancelled" else s


def table(headers: list[str], rows: list[list[object]], markdown: bool = False) -> str:
    data = [[clean(c) for c in row] for row in rows]
    if markdown:
        def esc(s: str) -> str:
            return s.replace("\\", "\\\\").replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")
        lines = [
            "| " + " | ".join(esc(h) for h in headers) + " |",
            "| " + " | ".join("---" for _ in headers) + " |",
            *["| " + " | ".join(esc(c) for c in row) + " |" for row in data],
        ]
        return "\n".join(lines)
    widths = [len(h) for h in headers]
    for row in data:
        for i, c in enumerate(row):
            widths[i] = max(widths[i], len(c))

    def line(row):
        return "  ".join(c.ljust(widths[i]) for i, c in enumerate(row)).rstrip()

    return "\n".join([line(headers), line(["-" * w for w in widths]), *[line(r) for r in data]])


def spreadsheet_safe(value: object) -> object:
    if isinstance(value, str):
        stripped = value.lstrip()
        if stripped.startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
            return "'" + value
    return "" if value is None else value


SUB_CSV = [
    "id", "merchant", "categories", "currency", "cadence", "status", "confidence",
    "tentative", "charge_count", "first_charge", "last_charge", "next_expected",
    "last_amount", "monthly_cost", "annual_cost", "total_spent", "usage",
]


def render_csv(report: dict, section: str = "subscriptions") -> str:
    out = io.StringIO(newline="")
    w = csv.writer(out, lineterminator="\n")
    if section == "subscriptions":
        headers = SUB_CSV
    elif section == "overlaps":
        headers = [
            "category", "currency", "subscriptions", "merchants", "combined_annual_cost",
            "keep", "keep_merchant", "reason", "review", "review_merchants",
            "potential_annual_savings",
        ]
    elif section == "flags":
        headers = ["type", "merchant", "currency", "date", "subscription", "refunded", "message"]
    else:
        raise ValueError(f"unknown CSV section: {section}")
    w.writerow(headers)
    for row in report[section]:
        values = []
        for h in headers:
            v = row.get(h, "")
            if isinstance(v, list):
                v = "; ".join(str(x) for x in v)
            if isinstance(v, bool):
                v = "true" if v else "false"
            values.append(spreadsheet_safe(v))
        w.writerow(values)
    return out.getvalue()


def render(report: dict, format: str = "text", limit: Optional[int] = None,
           summary_only: bool = False, csv_section: str = "subscriptions",
           calendar_days: int = 365, reminder_days: int = 3) -> str:
    if format == "ics":
        from .calendar_export import render_calendar
        return render_calendar(report, days=calendar_days, reminder_days=reminder_days)
    if format == "json":
        return json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if format == "csv":
        return render_csv(report, csv_section)
    md = format in ("markdown", "md")
    lines: list[str] = []

    def heading(title: str):
        lines.append("## " + title if md else title.upper())
        lines.append("")

    def text(s: object) -> str:
        v = clean(s)
        if md:
            return v.replace("<", "&lt;").replace(">", "&gt;").replace("|", "\\|")
        return v

    summary = report["summary"]
    if md:
        lines.extend(["# Subscription overlap report", ""])
        lines.append(
            f"As of **{report['as_of']}**: {summary['active_subscriptions']} active "
            f"{'subscription' if summary['active_subscriptions'] == 1 else 'subscriptions'}, "
            f"{summary['possibly_cancelled']} possibly cancelled, "
            f"{summary['overlapping_categories']} overlapping "
            f"{'category' if summary['overlapping_categories'] == 1 else 'categories'}."
        )
    else:
        lines.append(
            f"Subscriptions as of {report['as_of']}: {summary['active_subscriptions']} active, "
            f"{summary['possibly_cancelled']} possibly cancelled, "
            f"{summary['overlapping_categories']} overlapping "
            f"{'category' if summary['overlapping_categories'] == 1 else 'categories'}."
        )
    lines.append("")
    for cur, totals in summary["currencies"].items():
        prefix = "- " if md else ""
        lines.append(
            f"{prefix}{cur}: active cost {cash(totals['active_annual_cost'], cur)}/year "
            f"({cash(totals['active_monthly_cost'], cur)}/month); "
            f"potential overlap savings {cash(totals['potential_overlap_savings'], cur)}/year; "
            f"unrefunded duplicate charges {cash(totals['unrefunded_duplicate_charges'], cur)}."
        )
    if summary["currencies"]:
        lines.append("")
    if summary_only:
        return "\n".join(lines).rstrip() + "\n"

    def selected(items):
        return items if limit is None else items[:limit]

    def remainder(items):
        if limit is not None and len(items) > limit:
            lines.extend(["", f"{len(items) - limit} more not shown."])
        lines.append("")

    heading("Subscriptions")
    subs = report["subscriptions"]
    if subs:
        rows = []
        for s in selected(subs):
            cadence = s["cadence"] + ("?" if s["tentative"] else "")
            rows.append([
                s["id"], s["merchant"], cadence, cash(s["last_amount"], s["currency"]),
                cash(s["annual_cost"], s["currency"]), s["last_charge"],
                s["next_expected"], status_label(s["status"]),
            ])
        lines.append(table(
            ["ID", "Merchant", "Cadence", "Last amount", "Annual cost", "Last charge", "Next expected", "Status"],
            rows, md,
        ))
        remainder(subs)
        if any(s["tentative"] for s in selected(subs)):
            lines.extend(["? = cadence assumed after a single paid charge following a trial.", ""])
    else:
        lines.extend(["No recurring subscriptions detected.", ""])

    heading("Overlapping subscriptions")
    overlaps = report["overlaps"]
    if overlaps:
        for o in selected(overlaps):
            cur = o["currency"]
            title = f"**{text(o['category'])}**" if md else text(o["category"])
            lines.append(
                f"- {title}: {', '.join(text(x) for x in o['merchants'])} — "
                f"{cash(o['combined_annual_cost'], cur)}/year combined."
            )
            lines.append(
                f"    Keep {text(o['keep_merchant'])} ({text(o['reason'])}); "
                f"review {', '.join(text(x) for x in o['review_merchants'])}. "
                f"Potential savings: {cash(o['potential_annual_savings'], cur)}/year."
            )
            if o.get("note"):
                lines.append(f"    Note: {text(o['note'])}")
        remainder(overlaps)
    else:
        lines.extend(["No overlapping active subscriptions detected.", ""])

    heading("Billing flags")
    flags = report["flags"]
    if flags:
        for f in selected(flags):
            lines.append(f"- [{f['type'].replace('_', ' ')}] {text(f['message'])}")
        remainder(flags)
    else:
        lines.extend(["No billing flags.", ""])

    unknown = summary["uncategorized_active"]
    if unknown:
        lines.extend([
            "Uncategorized active merchants: " + ", ".join(text(x) for x in unknown) +
            ". Add them with --catalog to check their overlap.",
            "",
        ])
    return "\n".join(lines).rstrip() + "\n"
