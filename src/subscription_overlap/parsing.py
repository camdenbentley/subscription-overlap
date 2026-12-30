"""Read bank and credit-card CSV exports into normalized transactions."""

from __future__ import annotations

import csv
import hashlib
import io
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional

from .errors import InputError

ZERO = Decimal("0")
CENT = Decimal("0.01")


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def fmt(value: Decimal) -> str:
    return f"{money(value):.2f}"


CURRENCIES = {
    "USD", "EUR", "GBP", "CAD", "AUD", "JPY", "CHF", "NZD", "SEK", "NOK",
    "DKK", "PLN", "INR", "SGD", "HKD", "MXN", "BRL", "ZAR", "CNY", "ILS",
    "CZK", "HUF", "AED", "KRW",
}
SYMBOLS = [
    ("US$", "USD"), ("CA$", "CAD"), ("C$", "CAD"), ("AU$", "AUD"),
    ("A$", "AUD"), ("$", None), ("€", "EUR"), ("£", "GBP"),
    ("¥", None), ("₹", "INR"),
]


def parse_money(value: str, where: str = "amount", decimal_comma: bool = False) -> tuple[Decimal, Optional[str]]:
    original = value
    s = value.strip().replace("\u00a0", " ").replace("\u202f", " ")
    s = s.replace("\u2212", "-").replace("\u2013", "-")

    def fail():
        raise InputError(f"{where}: invalid amount '{original}'")

    if not s:
        fail()
    negative = False
    signs = 0
    currency = None
    markers = []

    def sign(neg: bool):
        nonlocal negative, signs
        signs += 1
        negative = negative or neg

    for _ in range(8):
        before = s
        s = s.strip()
        if s.startswith("(") and s.endswith(")"):
            sign(True)
            s = s[1:-1].strip()
        if s[:1] in ("+", "-"):
            sign(s[0] == "-")
            s = s[1:].strip()
        if len(s) > 1 and s[-1] in ("+", "-"):
            sign(s[-1] == "-")
            s = s[:-1].strip()
        m = re.search(r"\s+(CR|DR)$", s, re.I)
        if m:
            # DR/CR is a direction marker handled by the caller through the
            # returned numeric convention: DR is negative, CR is positive.
            if m.group(1).upper() == "DR":
                sign(True)
            s = s[:m.start()].strip()
        for sym, code in SYMBOLS:
            if s.upper().startswith(sym):
                if currency and code and currency != code:
                    fail()
                if markers:
                    fail()
                markers.append((sym, code))
                currency = code or currency
                s = s[len(sym):].strip()
                break
            if s.upper().endswith(sym):
                if currency and code and currency != code:
                    fail()
                if markers:
                    fail()
                markers.append((sym, code))
                currency = code or currency
                s = s[:-len(sym)].strip()
                break
        m = re.match(r"^([A-Za-z]{3})\s*(.*)$", s)
        if m and m.group(1).upper() in CURRENCIES:
            code = m.group(1).upper()
            if currency and currency != code:
                fail()
            currency = code
            s = m.group(2).strip()
        m = re.match(r"^(.*?)\s*([A-Za-z]{3})$", s)
        if m and m.group(2).upper() in CURRENCIES:
            code = m.group(2).upper()
            if currency and currency != code:
                fail()
            currency = code
            s = m.group(1).strip()
        if s == before:
            break

    if signs > 1:
        fail()
    for sym, code in markers:
        compatible = {
            "$": {"USD", "CAD", "AUD", "NZD", "SGD", "HKD", "MXN"},
            "¥": {"JPY", "CNY"},
            "₹": {"INR"},
        }
        if code is None and currency is not None and currency not in compatible.get(sym, set()):
            fail()
    if decimal_comma:
        # 1.234,56 or 1 234,56 or 1234,56
        if not re.fullmatch(r"(?:\d{1,3}(?:[. '’]\d{3})+|\d+)(?:,\d{1,4})?|,\d{1,4}", s):
            fail()
        s = s.replace(".", "").replace(" ", "").replace("'", "").replace("’", "")
        s = s.replace(",", ".")
    else:
        if not re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d{1,3}(?:[ '’]\d{3})+|\d+)(?:\.\d{1,4})?|\.\d{1,4}", s):
            fail()
        s = s.replace(",", "").replace(" ", "").replace("'", "").replace("’", "")
    try:
        n = Decimal(s)
    except InvalidOperation:
        fail()
    if not n.is_finite() or abs(n) > Decimal("1000000000000"):
        fail()
    n = money(n)
    return (-n if negative and n else n), currency


MONTHS = {
    name: i + 1
    for i, names in enumerate([
        ("jan", "january"), ("feb", "february"), ("mar", "march"),
        ("apr", "april"), ("may",), ("jun", "june"), ("jul", "july"),
        ("aug", "august"), ("sep", "sept", "september"), ("oct", "october"),
        ("nov", "november"), ("dec", "december"),
    ])
    for name in names
}
NUMERIC_DATE = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})(.*)$")


def year4(y: str) -> int:
    n = int(y)
    return n + 2000 if len(y) == 2 else n


def parse_date(value: str, where: str = "date", day_first: bool = False) -> date:
    s = value.strip()
    try:
        if re.fullmatch(r"\d{10}|\d{13}", s):
            n = int(s)
            if len(s) == 13:
                n /= 1000
            return datetime.fromtimestamp(n, tz=timezone.utc).date()
        if re.fullmatch(r"\d{8}", s):
            return date(int(s[:4]), int(s[4:6]), int(s[6:]))
        m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(.*)$", s)
        if m:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            rest = m.group(4)
        else:
            m = NUMERIC_DATE.match(s)
            if m:
                a, b = int(m.group(1)), int(m.group(2))
                y = year4(m.group(3))
                mo, d = (b, a) if day_first else (a, b)
                rest = m.group(4)
            else:
                m = re.match(r"^([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?[,]?\s+(\d{4})(.*)$", s)
                if m:
                    mo, d, y = MONTHS[m.group(1).lower()], int(m.group(2)), int(m.group(3))
                    rest = m.group(4)
                else:
                    m = re.match(r"^(\d{1,2})(?:st|nd|rd|th)?[ .-]([A-Za-z]+)\.?[ ,.-]+(\d{4})(.*)$", s)
                    if not m:
                        raise ValueError("unrecognized date")
                    d, mo, y = int(m.group(1)), MONTHS[m.group(2).lower()], int(m.group(3))
                    rest = m.group(4)
        if rest:
            if not re.fullmatch(
                r"(?:[T\s]+\d{1,2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?)"
                r"(?:\s*[AaPp]\.?[Mm]\.?)?"
                r"(?:\s*(?:Z|UTC|GMT|[+-]\d{2}(?::?\d{2})?))?",
                rest,
            ):
                raise ValueError("unrecognized time")
        return date(y, mo, d)
    except (ValueError, KeyError, OverflowError, OSError) as exc:
        raise InputError(f"{where}: invalid date '{value}'") from exc


def header_key(value: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", value.casefold().replace("\ufeff", "")))


ALIASES = {
    "date": [
        "transaction date", "trans date", "date", "date utc", "created date utc",
        "created utc", "created date", "created", "purchase date", "started date",
        "date started", "invoice date", "paid at", "transaction created",
        "effective date", "booking date", "posted date", "posting date",
        "post date", "clearing date", "date posted", "timestamp", "value date",
    ],
    "description": [
        "description", "merchant", "merchant name", "payee", "counterparty",
        "counterparty name", "transaction description", "original description",
        "bank description", "name", "vendor", "supplier", "merchant data name",
        "statement descriptor", "narrative", "appears on your statement as",
        "product", "memo", "details", "note",
    ],
    "amount": [
        "amount", "amount usd", "transaction amount", "billing amount",
        "amount paid", "amount charged", "charged amount", "net amount",
        "amount local", "total amount", "total", "amount due", "value",
        "converted amount",
    ],
    "debit": [
        "debit", "debits", "debit amount", "withdrawal", "withdrawals",
        "withdrawal amount", "withdrawals amount", "money out", "paid out",
        "outflow", "outflows", "charges", "expense", "expenses",
    ],
    "credit": [
        "credit", "credits", "credit amount", "deposit", "deposits",
        "deposit amount", "deposits amount", "money in", "paid in",
        "inflow", "inflows",
    ],
    "currency": ["currency", "currency code", "billing currency", "transaction currency", "original currency"],
    "status": ["status", "transaction status", "state"],
    "type": ["type", "transaction type", "debit credit", "dr cr", "direction", "credit debit indicator"],
    "id": ["transaction id", "transaction identifier", "id", "reference id"],
}

SKIP_STATUS = {
    "pending", "failed", "failure", "cancelled", "canceled", "declined",
    "void", "voided", "reversed", "draft", "open", "uncollectible",
    "rejected", "expired", "processing", "requires payment method",
    "requires action", "requires confirmation", "incomplete",
}
DEBIT_TYPES = {"debit", "dr", "d", "withdrawal", "purchase", "sale", "expense", "out", "outgoing", "charge", "debit card"}
CREDIT_TYPES = {"credit", "cr", "c", "deposit", "refund", "return", "payment", "in", "incoming"}


@dataclass
class ReaderOptions:
    date_col: Optional[str] = None
    desc_col: Optional[str] = None
    amount_col: Optional[str] = None
    debit_col: Optional[str] = None
    credit_col: Optional[str] = None
    sign: str = "auto"
    date_order: str = "auto"
    currency: str = "USD"
    decimal_comma: bool = False
    amount_unit: str = "major"
    strict: bool = False
    dedupe_imports: bool = False


@dataclass(frozen=True)
class Transaction:
    date: date
    description: str
    amount: Decimal  # positive = expense, negative = incoming/refund
    currency: str
    source: str
    line: int
    alternatives: tuple[str, ...] = ()
    transaction_id: str = ""


@dataclass
class Loaded:
    transactions: list[Transaction] = field(default_factory=list)
    mappings: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    skipped: Counter = field(default_factory=Counter)


def find_column(headers: list[str], name: str) -> Optional[int]:
    for i, h in enumerate(headers):
        if h.strip() == name.strip():
            return i
    key = header_key(name)
    for i, h in enumerate(headers):
        if key and header_key(h) == key:
            return i
    return None


def map_headers(headers: list[str], opt: ReaderOptions, where: str, required: bool = True) -> Optional[dict[str, Optional[int]]]:
    explicit = {
        "date": opt.date_col,
        "description": opt.desc_col,
        "amount": opt.amount_col,
        "debit": opt.debit_col,
        "credit": opt.credit_col,
    }
    mapping: dict[str, Optional[int]] = {}
    for fld, aliases in ALIASES.items():
        idx = None
        if explicit.get(fld) is not None:
            idx = find_column(headers, explicit[fld])
        else:
            for alias in aliases:
                for i, h in enumerate(headers):
                    if header_key(h) == alias:
                        idx = i
                        break
                if idx is not None:
                    break
        mapping[fld] = idx

    split_explicit = opt.debit_col is not None or opt.credit_col is not None
    if opt.amount_col is not None and not split_explicit:
        mapping["debit"] = None
        mapping["credit"] = None
    elif split_explicit or mapping["debit"] is not None:
        if split_explicit:
            mapping["amount"] = None
        elif mapping["credit"] is not None:
            mapping["amount"] = None
        else:
            # A lone column named "Debit" is not necessarily a split export.
            if mapping["amount"] is not None:
                mapping["debit"] = None
    else:
        if mapping["amount"] is not None or mapping["credit"] is None:
            mapping["credit"] = None

    ok = mapping["date"] is not None and mapping["description"] is not None and (
        mapping["amount"] is not None or mapping["debit"] is not None or
        (split_explicit and mapping["credit"] is not None)
    )
    for fld, val in explicit.items():
        if val is not None and mapping[fld] is None:
            ok = False
    if not ok:
        if not required:
            return None
        missing = []
        for fld, val in explicit.items():
            if val is not None and mapping[fld] is None:
                missing.append(f"{fld} column '{val}'")
        for fld in ("date", "description"):
            if mapping[fld] is None and explicit[fld] is None:
                missing.append(fld)
        if mapping["amount"] is None and mapping["debit"] is None:
            missing.append("amount (or debit/credit)")
        raise InputError(
            f"{where}: cannot find " + ", ".join(missing or ["required columns"]) +
            "; headers: " + ", ".join(headers) +
            ". Use --date-col, --desc-col and --amount-col, or --debit-col/--credit-col."
        )
    roles = [mapping[f] for f in ("date", "description", "amount", "debit", "credit") if mapping[f] is not None]
    if len(set(roles)) != len(roles):
        if not required:
            return None
        raise InputError(f"{where}: date, description and amount must use different columns")
    return mapping


def identify_format(headers: list[str]) -> str:
    h = {header_key(x) for x in headers}
    if {"transaction date", "clearing date"} <= h and any(x.startswith("amount") for x in h):
        return "Apple Card"
    if "appears on your statement as" in h or ("extended details" in h and "description" in h and "amount" in h):
        return "Amex"
    if {"card no", "debit", "credit"} <= h:
        return "Capital One"
    if ({"transaction date", "post date", "description", "amount"} <= h or
        {"details", "posting date", "description", "amount"} <= h):
        return "Chase"
    if "date utc" in h and ({"bank description"} & h or {"status"} & h) and "amount" in h:
        return "Mercury"
    if ("created date utc" in h or "created utc" in h or "created" in h) and (
        h & {"customer id", "amount refunded", "customer email", "amount paid", "card id"}
    ):
        return "Stripe"
    if ({"id", "amount due", "amount paid"} <= h or {"id", "customer", "amount paid"} <= h
            or {"id", "customer email", "amount paid"} <= h):
        return "Stripe"
    return "generic"


def read_input(path: str, warnings: list[str]) -> str:
    from .catalog import decode
    try:
        if path == "-":
            raw = sys.stdin.buffer.read()
        else:
            with open(path, "rb") as f:
                raw = f.read()
    except OSError as exc:
        raise InputError(f"{path}: {exc.strerror or exc}") from exc
    return decode(raw, path, warnings)


def choose_rows(text: str, opt: ReaderOptions, where: str):
    best = None
    best_header_score = -1
    for delimiter in (",", ";", "\t", "|"):
        try:
            rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
        except csv.Error as exc:
            if delimiter == ",":
                last_error = str(exc)
            continue
        for i, row in enumerate(rows[:50]):
            if len(row) < 2:
                continue
            m = map_headers(row, opt, where, required=False)
            if m is not None:
                # Prefer the delimiter that recognizes the most headers.
                known = {a for aliases in ALIASES.values() for a in aliases}
                score = sum(header_key(c) in known for c in row)
                if score > best_header_score:
                    best_header_score = score
                    best = (rows, i, m, delimiter)
                break
    if best is not None:
        return best
    # Produce a useful error using the most plausible header.
    try:
        rows = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error as exc:
        raise InputError(f"{where}: invalid CSV: {exc}") from exc
    first = next((r for r in rows if any(c.strip() for c in r)), None)
    if first is None:
        raise InputError(f"{where}: empty CSV file")
    map_headers(first, opt, where, required=True)
    raise InputError(f"{where}: could not read CSV headers")


def detect_day_first(values: list[str], opt: ReaderOptions, where: str, warnings: list[str]) -> bool:
    if opt.date_order == "dmy":
        return True
    if opt.date_order == "mdy":
        return False
    dmy = mdy = False
    for v in values:
        m = NUMERIC_DATE.match(v.strip())
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a > 12 and b <= 12:
                dmy = True
            if b > 12 and a <= 12:
                mdy = True
    if dmy and mdy:
        raise InputError(f"{where}: mixed day-first and month-first dates; set --date-order dmy or mdy")
    return dmy


def load_file(path: str, opt: ReaderOptions) -> Loaded:
    out = Loaded()
    where = "<stdin>" if path == "-" else path
    text = read_input(path, out.warnings)
    rows, header_index, m, delimiter = choose_rows(text, opt, where)
    headers = rows[header_index]
    profile = identify_format(headers)
    split = m["amount"] is None

    # csv.reader on a list of physical lines would lose quoted multiline rows;
    # use the record's logical position and re-read to get ending line numbers.
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    line_numbers = []
    for _ in reader:
        line_numbers.append(reader.line_num)

    records = []
    for i in range(header_index + 1, len(rows)):
        row = rows[i]
        if any(c.strip() for c in row):
            records.append((line_numbers[i], row))

    def cell(row: list[str], fld: str) -> str:
        idx = m.get(fld)
        if idx is None or idx >= len(row):
            return ""
        return row[idx].strip()

    day_first = detect_day_first([cell(r, "date") for _, r in records], opt, where, out.warnings)

    amount_header = headers[m["amount"]] if m["amount"] is not None else ""
    header_currency = None
    for token in header_key(amount_header).upper().split():
        if token in CURRENCIES:
            header_currency = token

    # Alternative descriptions help when one column is generic.
    alt_indices = []
    if opt.desc_col is None:
        for alias in ("merchant", "merchant name", "description", "bank description",
                      "original description", "appears on your statement as", "extended details"):
            for i, h in enumerate(headers):
                if header_key(h) == alias and i != m["description"] and i not in alt_indices:
                    alt_indices.append(i)

    parsed = []
    invalid = 0
    for line, row in records:
        loc = f"{where}:{line}"
        try:
            if [header_key(c) for c in row] == [header_key(c) for c in headers]:
                continue
            if len(row) > len(headers) and any(c.strip() for c in row[len(headers):]):
                raise InputError(f"{loc}: more fields than the header")
            status = header_key(cell(row, "status"))
            if status in SKIP_STATUS:
                out.skipped["pending_or_failed"] += 1
                continue
            d = parse_date(cell(row, "date"), loc, day_first)
            desc = cell(row, "description")
            alts = tuple(row[i].strip() for i in alt_indices if i < len(row) and row[i].strip())
            if not desc and alts:
                desc, alts = alts[0], alts[1:]
            if not desc:
                raise InputError(f"{loc}: missing description")
            currencies = []

            def amount(raw: str) -> Decimal:
                nonlocal currencies
                n, c = parse_money(raw, loc, opt.decimal_comma)
                if c:
                    currencies.append(c)
                return n

            if split:
                dr, cr = cell(row, "debit"), cell(row, "credit")
                debit = amount(dr) if dr and dr not in ("-", "--") else ZERO
                credit = amount(cr) if cr and cr not in ("-", "--") else ZERO
                if debit and credit:
                    raise InputError(f"{loc}: both debit and credit contain amounts")
                if not dr and not cr:
                    raise InputError(f"{loc}: missing debit and credit amounts")
                value = abs(debit) - abs(credit)
            else:
                value = amount(cell(row, "amount"))

            if opt.amount_unit == "cents":
                value = money(value / 100)

            col_cur = cell(row, "currency").upper()
            if col_cur:
                if not re.fullmatch(r"[A-Z]{3}", col_cur):
                    raise InputError(f"{loc}: invalid currency '{col_cur}'")
                currencies.append(col_cur)
            if header_currency:
                currencies.append(header_currency)
            if len(set(currencies)) > 1:
                raise InputError(f"{loc}: conflicting currencies: {', '.join(sorted(set(currencies)))}")
            cur = currencies[0] if currencies else opt.currency
            parsed.append({
                "date": d, "desc": desc, "value": value, "currency": cur,
                "line": line, "alts": alts, "type": cell(row, "type"),
                "id": cell(row, "id"),
            })
        except InputError as exc:
            if opt.strict:
                raise
            invalid += 1
            out.skipped["invalid"] += 1
            out.warnings.append(f"{exc}; skipped")

    if records and not parsed and invalid:
        raise InputError(f"{where}: no valid transactions could be read" + (
            "; " + out.warnings[-1] if out.warnings else ""
        ))

    reason = "user option"
    convention = opt.sign
    if split:
        convention = "split"
        reason = "separate debit and credit columns"
    elif convention == "auto":
        if profile in ("Amex", "Apple Card", "Stripe"):
            convention, reason = "positive", profile + " column layout"
        elif profile in ("Chase", "Mercury"):
            convention, reason = "negative", profile + " column layout"
        else:
            neg = sum(p["value"] < 0 for p in parsed)
            pos = sum(p["value"] > 0 for p in parsed)
            typed = [header_key(p["type"]) for p in parsed if p["type"]]
            if neg == 0 and typed and all(t in DEBIT_TYPES | CREDIT_TYPES for t in typed):
                convention, reason = "typed", "transaction type column"
            elif neg > 0 and neg >= pos:
                convention, reason = "negative", "mostly negative amounts"
            elif pos > 0 and pos > neg:
                if neg > 0:
                    # Mixed signs with more positive values can still be a bank
                    # account. If negative values are a substantial share, do
                    # not assume the bank convention solely by count.
                    convention, reason = "positive", "mostly positive amounts"
                else:
                    convention, reason = "positive", "no negative amounts"
                out.warnings.append(
                    f"{where}: assuming positive amounts are expenses; use --sign negative if this is wrong"
                )
            else:
                convention, reason = "negative", "default for zero amounts"

    for p in parsed:
        value = p["value"]
        kind = header_key(p["type"])
        if convention == "split":
            expense = value
        elif convention == "negative":
            expense = -value
        elif convention == "positive":
            expense = value
            # Exports that store refunds as positive amounts with a refund type.
            if value > 0 and kind in {"refund", "return", "credit", "payment"}:
                expense = -value
        else:
            if kind in CREDIT_TYPES:
                expense = -abs(value)
            elif kind in DEBIT_TYPES:
                expense = abs(value)
            else:
                expense = abs(value)
        if not expense:
            expense = ZERO
        out.transactions.append(Transaction(
            p["date"], p["desc"], expense, p["currency"], where, p["line"],
            p["alts"], p["id"],
        ))

    out.mappings.append({
        "file": where,
        "format": profile,
        "delimiter": {"\t": "tab"}.get(delimiter, delimiter),
        "columns": {k: headers[v].strip() for k, v in m.items() if v is not None},
        "expenses": convention,
        "sign_reason": reason,
        "date_order": "dmy" if day_first else "mdy",
        "transactions": len(out.transactions),
    })
    return out


def load_files(paths: list[str], opt: Optional[ReaderOptions] = None) -> Loaded:
    opt = opt or ReaderOptions()
    if opt.amount_col is not None and (opt.debit_col is not None or opt.credit_col is not None):
        raise InputError("use either --amount-col or --debit-col/--credit-col, not both")
    if paths.count("-") > 1:
        raise InputError("standard input can only be read once")
    combined = Loaded()
    hashes: dict[str, str] = {}
    previous: list[tuple[str, list[Transaction]]] = []
    for path in paths:
        loaded = load_file(path, opt)
        combined.warnings.extend(loaded.warnings)
        combined.skipped.update(loaded.skipped)
        content_key = None
        if path != "-":
            with open(path, "rb") as f:
                content_key = hashlib.sha256(f.read()).hexdigest()
        if content_key and content_key in hashes:
            combined.warnings.append(f"{path}: identical to {hashes[content_key]}; file skipped")
            combined.skipped["duplicate_import"] += len(loaded.transactions)
            continue
        if content_key:
            hashes[content_key] = path

        kept = []
        # Match each earlier imported row at most once, preserving repeated
        # charges that occur within a single file.
        available: dict[tuple, list[int]] = defaultdict(list)
        if opt.dedupe_imports:
            # Use a per-file maximum: two earlier files should not double the
            # number of removable occurrences.
            signatures = []
            for _, txs in previous:
                groups: dict[tuple, list[Transaction]] = defaultdict(list)
                for t in txs:
                    groups[import_signature(t)].append(t)
                signatures.append(groups)
            for sigset in signatures:
                for key, txs in sigset.items():
                    if len(txs) > len(available[key]):
                        available[key] = list(range(len(txs)))

        seen_ids = {}
        for _, txs in previous:
            for t in txs:
                if t.transaction_id:
                    seen_ids[(t.transaction_id, t.date, t.description, t.amount, t.currency)] = True

        for t in loaded.transactions:
            id_key = (t.transaction_id, t.date, t.description, t.amount, t.currency)
            if t.transaction_id and id_key in seen_ids:
                combined.skipped["duplicate_import"] += 1
                continue
            if opt.dedupe_imports:
                sig = import_signature(t)
                if available.get(sig):
                    available[sig].pop()
                    combined.skipped["duplicate_import"] += 1
                    continue
            kept.append(t)
        combined.transactions.extend(kept)
        combined.mappings.extend(loaded.mappings)
        previous.append((path, loaded.transactions))
    combined.transactions.sort(key=lambda t: (t.date, t.source, t.line))
    return combined


def import_signature(t: Transaction) -> tuple:
    return (t.date, " ".join(t.description.casefold().split()), t.amount, t.currency)
