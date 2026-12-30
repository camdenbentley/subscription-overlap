"""Command-line interface for subscription-overlap."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Optional

from . import __version__
from .catalog import Catalog, words
from .detect import CADENCES, Options, analyze, load_usage
from .errors import InputError
from .parsing import ReaderOptions, load_files, parse_date
from .render import CSV_SECTIONS, FORMATS, clean, render, table


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="subscription-overlap",
        description="Find recurring subscriptions and overlapping services in bank and credit-card CSV exports, offline.",
    )
    p.add_argument("files", nargs="*", metavar="CSV", help="one or more CSV exports; use - for standard input")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    inp = p.add_argument_group("input")
    inp.add_argument("--date-col", metavar="COLUMN", help="name of the date column")
    inp.add_argument("--desc-col", metavar="COLUMN", help="name of the merchant description column")
    inp.add_argument("--amount-col", metavar="COLUMN", help="name of the signed amount column")
    inp.add_argument("--debit-col", metavar="COLUMN", help="name of the debit (expense) column")
    inp.add_argument("--credit-col", metavar="COLUMN", help="name of the credit (refund or income) column")
    inp.add_argument("--sign", choices=("auto", "negative", "positive"), default="auto",
                     help="sign used for expenses in amount columns (default: auto, per file)")
    inp.add_argument("--date-order", choices=("auto", "mdy", "dmy"), default="auto",
                     help="order of numeric dates; auto uses month-first unless a file proves otherwise (default: auto)")
    inp.add_argument("--currency", default="USD", metavar="CODE", help="currency when the export does not specify one (default: USD)")
    inp.add_argument("--decimal-comma", action="store_true", help="parse amounts written like 1.234,56")
    inp.add_argument("--amount-unit", choices=("major", "cents"), default="major",
                     help="use cents for amount values in minor currency units (default: major)")
    inp.add_argument("--dedupe-imports", action="store_true",
                     help="remove matching transactions repeated across overlapping export files")
    inp.add_argument("--strict", action="store_true", help="fail on the first invalid transaction instead of skipping it")
    inp.add_argument("--inspect", action="store_true", help="show detected columns and amount conventions as JSON and exit")

    cat = p.add_argument_group("catalog")
    cat.add_argument("--catalog", action="append", default=[], metavar="JSON",
                     help="add or override merchants from a JSON catalog; repeatable")
    cat.add_argument("--dump-catalog", action="store_true", help="print the merged catalog as editable JSON and exit")
    cat.add_argument("--list-catalog", nargs="?", const="", metavar="QUERY",
                     help="list catalog merchants, optionally filtered by a search term")

    det = p.add_argument_group("detection")
    det.add_argument("--as-of", metavar="DATE",
                     help="analyze through this date (YYYY-MM-DD); default: latest transaction date in the input")
    det.add_argument("--min-charges", type=int, metavar="N",
                     help="minimum charges per subscription (default: 2 for known merchants and annual plans, otherwise 3)")
    det.add_argument("--amount-tolerance", default="0.35", metavar="FRACTION",
                     help="allowed relative difference between consecutive charges, from 0 to 0.9 (default: 0.35)")
    det.add_argument("--grace-days", type=int, metavar="N",
                     help="days after an expected charge before marking a subscription possibly cancelled (default: depends on cadence)")
    det.add_argument("--cadences", default="weekly,monthly,quarterly,annual", metavar="LIST",
                     help="comma-separated cadences: weekly, biweekly, monthly, quarterly, semiannual, annual (default: weekly,monthly,quarterly,annual)")
    det.add_argument("--known-only", action="store_true", help="only analyze merchants found in the catalog")
    det.add_argument("--ignore", action="append", default=[], metavar="TEXT",
                     help="exclude merchants or descriptions containing this text; repeatable")
    det.add_argument("--category", action="append", default=[], metavar="CATEGORY",
                     help="only include this category; repeatable")
    det.add_argument("--active-only", action="store_true", help="hide possibly cancelled subscriptions and their flags")
    det.add_argument("--include-usage-based", action="store_true",
                     help="also analyze usage-based advertising and cloud infrastructure charges")
    det.add_argument("--include-transfers", action="store_true",
                     help="also analyze transfers and credit-card payments")

    rec = p.add_argument_group("recommendations")
    rec.add_argument("--keep", choices=("auto", "cheapest", "most-used", "longest"), default="auto",
                     help="overlap recommendation: auto uses usage data if supplied, otherwise lowest cost (default: auto)")
    rec.add_argument("--usage", metavar="CSV", help="CSV with merchant,uses columns describing actual usage")
    rec.add_argument("--prefer", action="append", default=[], metavar="MERCHANT",
                     help="prefer keeping this merchant when it overlaps others; repeatable, first match wins")

    out = p.add_argument_group("output")
    out.add_argument("-f", "--format", choices=FORMATS, default="text", help="report format (default: text)")
    out.add_argument("--calendar-days", type=int, default=None, metavar="N",
                     help="days of renewals to include with --format ics, starting at --as-of (default: 365)")
    out.add_argument("--reminder-days", type=int, default=None, metavar="N",
                     help="calendar reminder in days before each renewal; -1 disables reminders (default: 3)")
    out.add_argument("--csv-section", choices=CSV_SECTIONS, default="subscriptions",
                     help="section to export with --format csv (default: subscriptions)")
    out.add_argument("--sort", choices=("annual", "name", "next"), default="annual",
                     help="sort subscriptions by annual cost, name, or next expected charge (default: annual)")
    out.add_argument("--limit", type=int, default=-1, metavar="N",
                     help="maximum entries per section in text and Markdown; -1 shows all")
    out.add_argument("--summary", action="store_true", help="show only totals in text and Markdown")
    out.add_argument("-o", "--output", metavar="FILE", help="write the report to a file instead of stdout")
    out.add_argument("--force", action="store_true", help="overwrite an existing output file")
    out.add_argument("-q", "--quiet", action="store_true", help="suppress warnings on stderr")
    out.add_argument("--fail-on", choices=("never", "overlap", "flag", "any"), default="never",
                     help="exit with code 1 if overlaps, billing issues, or either are found (default: never)")
    return p


def same_file(a: Path, b: Path) -> bool:
    try:
        if a.exists() and b.exists():
            return os.path.samefile(a, b)
    except OSError:
        pass
    return a.resolve() == b.resolve()


def check_output(path: str, inputs: list[str], force: bool) -> None:
    target = Path(path)
    for source in inputs:
        if source != "-" and same_file(target, Path(source)):
            raise InputError("output file must not overwrite an input file")
    if target.is_dir():
        raise InputError(f"{path}: output path is a directory")
    if target.exists() and not force:
        raise InputError(f"{path}: already exists; use --force to overwrite")
    if not target.parent.is_dir():
        raise InputError(f"{path}: output directory does not exist")


def write_output(path: str, content: str, force: bool) -> None:
    target = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=".subscription-overlap-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        if force:
            os.replace(tmp, target)
        else:
            try:
                os.link(tmp, target)
            except FileExistsError as exc:
                raise InputError(f"{path}: already exists; use --force to overwrite") from exc
            except OSError:
                with open(target, "x", encoding="utf-8", newline="") as f:
                    f.write(content)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def run(args: argparse.Namespace) -> int:
    if not re.fullmatch(r"[A-Za-z]{3}", args.currency):
        raise InputError("--currency must be a three-letter currency code")
    try:
        tolerance = Decimal(args.amount_tolerance)
    except InvalidOperation as exc:
        raise InputError("--amount-tolerance must be a number from 0 to 0.9") from exc
    if not tolerance.is_finite() or not Decimal("0") <= tolerance <= Decimal("0.9"):
        raise InputError("--amount-tolerance must be a number from 0 to 0.9")
    if args.min_charges is not None and args.min_charges < 2:
        raise InputError("--min-charges must be at least 2")
    if args.grace_days is not None and not 0 <= args.grace_days <= 3650:
        raise InputError("--grace-days must be between 0 and 3650")
    if args.limit < -1:
        raise InputError("--limit must be -1 or greater")
    cadences = tuple(dict.fromkeys(c.strip().lower() for c in args.cadences.split(",") if c.strip()))
    if not cadences or any(c not in CADENCES for c in cadences):
        raise InputError("--cadences must be chosen from " + ", ".join(CADENCES))
    if any(not x.strip() for x in args.ignore + args.prefer + args.category):
        raise InputError("--ignore, --prefer and --category values must not be empty")
    if args.keep == "most-used" and not args.usage:
        raise InputError("--keep most-used requires --usage CSV")

    for name in ("calendar_days", "reminder_days"):
        if getattr(args, name) is not None and args.format != "ics":
            raise InputError("--" + name.replace("_", "-") + " requires --format ics")

    inputs = list(args.files) + list(args.catalog) + ([args.usage] if args.usage else [])
    if args.output:
        check_output(args.output, inputs, args.force)

    catalog = Catalog(args.catalog)
    content = ""
    report = None

    if args.dump_catalog:
        content = json.dumps(catalog.to_dict(), indent=2, ensure_ascii=False) + "\n"
    elif args.list_catalog is not None:
        query = words(args.list_catalog)
        rows = []
        for m in sorted(catalog.entries.values(), key=lambda x: x.name.casefold()):
            hay = words(" ".join([m.name] + m.categories + m.aliases))
            if not query or query in hay:
                rows.append([clean(m.name), clean(", ".join(m.categories)), clean(", ".join(m.aliases))])
        content = table(["Merchant", "Categories", "Aliases"], rows) + "\n"
    else:
        if not args.files:
            raise InputError("provide at least one CSV file; see --help")
        reader = ReaderOptions(
            date_col=args.date_col, desc_col=args.desc_col, amount_col=args.amount_col,
            debit_col=args.debit_col, credit_col=args.credit_col, sign=args.sign,
            date_order=args.date_order, currency=args.currency.upper(),
            decimal_comma=args.decimal_comma, amount_unit=args.amount_unit,
            strict=args.strict, dedupe_imports=args.dedupe_imports,
        )
        loaded = load_files(args.files, reader)
        if not args.quiet:
            for warning in loaded.warnings:
                print("warning: " + clean(warning), file=sys.stderr)
        if args.inspect:
            content = json.dumps(loaded.mappings, indent=2, ensure_ascii=False) + "\n"
        else:
            as_of = None
            if args.as_of:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.as_of):
                    raise InputError("--as-of must be YYYY-MM-DD")
                as_of = parse_date(args.as_of, "--as-of")
            usage = load_usage(args.usage, catalog) if args.usage else {}
            # Keep an empty usage file distinguishable from no usage file.
            if args.usage and not usage:
                raise InputError(f"{args.usage}: usage CSV contains no entries")
            opt = Options(
                as_of=as_of, min_charges=args.min_charges, amount_tolerance=tolerance,
                grace_days=args.grace_days, cadences=cadences, known_only=args.known_only,
                include_usage_based=args.include_usage_based,
                include_transfers=args.include_transfers, ignore=args.ignore,
                categories=args.category, active_only=args.active_only,
                keep=args.keep, prefer=args.prefer, usage=usage, sort=args.sort,
            )
            report = analyze(loaded, catalog, opt)
            if not args.quiet:
                for warning in report["warnings"][len(loaded.warnings):]:
                    print("warning: " + clean(warning), file=sys.stderr)
            content = render(
                report, args.format,
                limit=None if args.limit < 0 else args.limit,
                summary_only=args.summary, csv_section=args.csv_section,
                calendar_days=args.calendar_days if args.calendar_days is not None else 365,
                reminder_days=args.reminder_days if args.reminder_days is not None else 3,
            )

    if args.output:
        write_output(args.output, content, args.force)
    else:
        sys.stdout.write(content)

    if report is not None:
        overlap = bool(report["overlaps"])
        flagged = any(
            f["type"] in ("duplicate_charge", "duplicate_subscription", "price_increase", "trial_conversion")
            and not f.get("refunded", False)
            for f in report["flags"]
        )
        if ((args.fail_on == "overlap" and overlap) or
                (args.fail_on == "flag" and flagged) or
                (args.fail_on == "any" and (overlap or flagged))):
            return 1
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return run(args)
    except (InputError, OSError, csv.Error) as exc:
        print(f"subscription-overlap: error: {clean(exc)}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        try:
            sys.stdout = open(os.devnull, "w")
        except OSError:
            pass
        return 0


if __name__ == "__main__":
    sys.exit(main())
