"""Detect recurring charges, billing changes, and overlapping services."""

from __future__ import annotations

import calendar
import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from .catalog import Catalog, Merchant, merchant_key, read_text
from .errors import InputError
from .parsing import Loaded, Transaction, ZERO, fmt, money


@dataclass(frozen=True)
class Cadence:
    name: str
    tolerance: int
    per_year: int
    grace: int
    days: int = 0
    months: int = 0


CADENCES = {
    c.name: c for c in (
        Cadence("weekly", 2, 52, 3, days=7),
        Cadence("biweekly", 3, 26, 4, days=14),
        Cadence("monthly", 4, 12, 7, months=1),
        Cadence("quarterly", 7, 4, 10, months=3),
        Cadence("semiannual", 10, 2, 14, months=6),
        Cadence("annual", 15, 1, 20, months=12),
    )
}


def advance(d: date, cadence: Cadence, count: int = 1, anchor: Optional[int] = None) -> date:
    if cadence.days:
        return d + timedelta(days=cadence.days * count)
    total = d.year * 12 + d.month - 1 + cadence.months * count
    year, month = divmod(total, 12)
    month += 1
    if year > 9999:
        raise InputError("transaction date is too far in the future")
    day = anchor or d.day
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


TRANSFERS = re.compile(
    r"\b(?:autopay|auto pay|automatic payment|payment thank you|"
    r"payment thanks|online transfer|internal transfer|transfer to|transfer from|"
    r"account transfer|credit card payment|crd autopay|mobile payment thank you|"
    r"atm withdrawal|direct deposit|online payment to chase|"
    r"capital one mobile pymt|american express ach pmt)\b",
    re.I,
)


@dataclass
class Options:
    as_of: Optional[date] = None
    min_charges: Optional[int] = None
    amount_tolerance: Decimal = Decimal("0.35")
    grace_days: Optional[int] = None
    cadences: tuple[str, ...] = ("weekly", "monthly", "quarterly", "annual")
    known_only: bool = False
    include_usage_based: bool = False
    include_transfers: bool = False
    ignore: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    active_only: bool = False
    keep: str = "auto"
    prefer: list[str] = field(default_factory=list)
    usage: dict[str, Decimal] = field(default_factory=dict)
    sort: str = "annual"


@dataclass
class Cluster:
    items: list[Transaction]

    @property
    def main(self) -> Transaction:
        return self.items[0]

    @property
    def date(self) -> date:
        return self.items[0].date


@dataclass
class Chain:
    cadence: Cadence
    clusters: list[Cluster] = field(default_factory=list)
    missed: int = 0
    deviation: float = 0.0


def compatible(a: Decimal, b: Decimal, tolerance: Decimal) -> bool:
    if a == b:
        return True
    if a <= 0 or b <= 0:
        return False
    diff = abs(a - b)
    return diff <= max(a, b) * tolerance or (tolerance > 0 and diff <= Decimal("0.10"))


def interval(chain: Chain, c: Cluster, cadence: Cadence, opt: Options):
    prev = chain.clusters[-1]
    if not compatible(prev.main.amount, c.main.amount, opt.amount_tolerance):
        return None
    delta = (c.date - prev.date).days
    if delta <= 0:
        return None
    # Use the first billing day to remain stable across short months.
    anchor = chain.clusters[0].date.day
    max_steps = 1 if cadence.name in ("annual", "semiannual") else 2
    best = None
    for k in range(1, max_steps + 1):
        candidates = [advance(prev.date, cadence, k)]
        if cadence.months:
            candidates.append(advance(prev.date, cadence, k, anchor))
            # Late-month billing that started in a shorter month.
            later_anchor = max(x.date.day for x in chain.clusters)
            candidates.append(advance(prev.date, cadence, k, later_anchor))
        diff = min(abs((c.date - e).days) for e in candidates)
        if diff <= cadence.tolerance:
            amount_diff = float(abs(c.main.amount - prev.main.amount) / max(c.main.amount, prev.main.amount))
            score = (k - 1) * 8 + diff / (cadence.tolerance + 1) + amount_diff * 4
            if best is None or score < best[0]:
                best = (score, k, diff)
    return best


def matches_ignore(patterns: list[str], merchant: Merchant, t: Optional[Transaction] = None) -> bool:
    hay = [merchant.name.casefold()]
    if t is not None:
        hay.append(t.description.casefold())
        hay.extend(a.casefold() for a in t.alternatives)
    return any(p.casefold() in h for p in patterns for h in hay)


def make_clusters(txs: list[Transaction], opt: Options) -> list[Cluster]:
    clusters: list[Cluster] = []
    for t in sorted(txs, key=lambda x: (x.date, x.source, x.line)):
        chosen = None
        for cl in reversed(clusters):
            if (t.date - cl.date).days > 3:
                break
            if compatible(cl.main.amount, t.amount, min(opt.amount_tolerance, Decimal("0.10"))):
                chosen = cl
                break
        if chosen is None:
            clusters.append(Cluster([t]))
        else:
            chosen.items.append(t)
    return clusters


def build_chains(clusters: list[Cluster], cadence: Cadence, opt: Options) -> list[Chain]:
    chains: list[Chain] = []
    open_chains: list[Chain] = []
    # Longest possible gap before a chain can no longer accept another charge.
    nominal = cadence.days or cadence.months * 31
    max_gap = nominal * (1 if cadence.name in ("annual", "semiannual") else 2) + cadence.tolerance + 3
    for c in clusters:
        open_chains = [ch for ch in open_chains if (c.date - ch.clusters[-1].date).days <= max_gap]
        best = None
        best_chain = None
        for ch in open_chains:
            fit = interval(ch, c, cadence, opt)
            if fit is None:
                continue
            score = fit[0]
            # Prefer extending an already established series over pairing with
            # an isolated charge, unless the other match is substantially better.
            if len(ch.clusters) == 1:
                score += 0.35
            if best is None or score < best:
                best = score
                best_chain = ch
                best_fit = fit
        if best_chain is None:
            ch = Chain(cadence, [c])
            chains.append(ch)
            open_chains.append(ch)
        else:
            best_chain.clusters.append(c)
            if best_fit[1] == 2:
                best_chain.missed += 1
            best_chain.deviation += best_fit[2] / (cadence.tolerance + 1)
    return chains


def valid_chain(ch: Chain, merchant: Merchant, opt: Options) -> bool:
    n = len(ch.clusters)
    if opt.min_charges is not None:
        minimum = opt.min_charges
    elif merchant.known or ch.cadence.name == "annual":
        minimum = 2
    else:
        minimum = 3
    if n < minimum or n < 2:
        return False
    direct = (n - 1) - ch.missed
    if direct < 1:
        return False
    if ch.missed > max(1, direct):
        return False
    return True


def find_chains(clusters: list[Cluster], merchant: Merchant, opt: Options) -> tuple[list[Chain], list[Cluster]]:
    remaining = sorted(clusters, key=lambda c: c.date)
    found: list[Chain] = []
    while len(remaining) >= 2:
        candidates = []
        for ci, name in enumerate(opt.cadences):
            cadence = CADENCES[name]
            for ch in build_chains(remaining, cadence, opt):
                if valid_chain(ch, merchant, opt):
                    candidates.append(ch)
        if not candidates:
            break
        candidates.sort(key=lambda ch: (
            -(len(ch.clusters) - 0.5 * ch.missed),
            ch.missed,
            ch.deviation,
            CADENCES_ORDER.index(ch.cadence.name),
            ch.clusters[0].date,
        ))
        best = candidates[0]
        found.append(best)
        used = {id(c) for c in best.clusters}
        remaining = [c for c in remaining if id(c) not in used]
    return found, remaining


CADENCES_ORDER = list(CADENCES)


def merchant_lookup_key(name: str, catalog: Catalog) -> str:
    return merchant_key(catalog.resolve(name))


def load_usage(path: str, catalog: Catalog) -> dict[str, Decimal]:
    text = read_text(path)
    result: dict[str, Decimal] = defaultdict(lambda: ZERO)
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""))
        if not reader.fieldnames:
            raise InputError(f"{path}: usage CSV is empty")
        fields = {f.strip().casefold(): f for f in reader.fieldnames if f}
        mcol = next((fields[x] for x in ("merchant", "name", "service") if x in fields), None)
        ucol = next((fields[x] for x in ("uses", "usage", "count", "sessions") if x in fields), None)
        if not mcol or not ucol:
            raise InputError(f"{path}: usage CSV needs columns merchant,uses")
        for row in reader:
            if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
                continue
            name = (row.get(mcol) or "").strip()
            raw = (row.get(ucol) or "").strip().replace(",", "")
            try:
                n = Decimal(raw)
                if not name or not n.is_finite() or n < 0:
                    raise ValueError()
            except Exception as exc:
                raise InputError(f"{path}:{reader.line_num}: invalid usage row") from exc
            result[merchant_lookup_key(name, catalog)] += n
    except csv.Error as exc:
        raise InputError(f"{path}: invalid CSV: {exc}") from exc
    return dict(result)


def tx_dict(t: Transaction) -> dict:
    return {
        "date": t.date.isoformat(),
        "amount": fmt(t.amount),
        "description": t.description,
        "source": t.source,
        "line": t.line,
    }


def separate_trials(txs: list[Transaction], opt: Options, merchant: Merchant):
    """Separate verification/trial charges from ordinary paid charges."""
    trial_candidates = [t for t in txs if t.amount == 0]
    small = [t for t in txs if ZERO < t.amount <= Decimal("1")]
    paid = [t for t in txs if t.amount > Decimal("1")]

    # A genuinely cheap recurring plan must remain a subscription.
    small_recurring = bool(small) and bool(find_chains(make_clusters(small, opt), merchant, opt)[0])
    if small_recurring:
        paid.extend(small)
    else:
        for t in small:
            # Only treat a small charge as a trial when a larger charge follows.
            following = [p for p in paid if 0 <= (p.date - t.date).days <= 60]
            if following:
                trial_candidates.append(t)
            elif t.amount > 0:
                paid.append(t)
    paid.sort(key=lambda t: (t.date, t.source, t.line))
    trial_candidates.sort(key=lambda t: (t.date, t.source, t.line))

    conversions = []
    used = set()
    for i, p in enumerate(paid):
        previous = paid[i - 1].date if i else None
        preceding = []
        for j, tr in enumerate(trial_candidates):
            if j in used:
                continue
            gap = (p.date - tr.date).days
            if 0 <= gap <= 60 and (previous is None or tr.date > previous):
                preceding.append((j, tr))
        if not preceding:
            continue
        # Avoid calling a verification charge during an existing subscription
        # a conversion. A later restart after 90 days can still be a new trial.
        if previous is not None and (preceding[0][1].date - previous).days < 90:
            continue
        for j, _ in preceding:
            used.add(j)
        conversions.append({
            "trial": preceding[0][1],
            "paid": p,
        })
    return paid, conversions, len(trial_candidates)


def analyze(loaded: Loaded, catalog: Optional[Catalog] = None, opt: Optional[Options] = None) -> dict:
    catalog = catalog or Catalog()
    opt = opt or Options()
    warnings = list(loaded.warnings)
    skipped = Counter(loaded.skipped)
    txs = list(loaded.transactions)
    if not txs:
        warnings.append("No transactions found.")
    as_of = opt.as_of or (max(t.date for t in txs) if txs else date.today())

    groups: dict[tuple[str, str], list[Transaction]] = defaultdict(list)
    merchants: dict[tuple[str, str], Merchant] = {}
    refunds: dict[tuple[str, str], list[Transaction]] = defaultdict(list)

    category_filter = {c.casefold() for c in opt.categories}
    if category_filter:
        known_categories = {c.casefold() for c in catalog.categories} | {"uncategorized"}
        unknown = category_filter - known_categories
        if unknown:
            raise InputError("unknown category: " + ", ".join(sorted(unknown)))

    considered = 0
    for t in txs:
        if t.date > as_of:
            skipped["after_as_of"] += 1
            continue
        m = catalog.resolve(t.description, t.alternatives)
        transfer_text = " ".join(re.findall(r"[A-Za-z0-9]+", t.description))
        if not opt.include_transfers and TRANSFERS.search(transfer_text):
            skipped["transfers"] += 1
            continue
        if opt.ignore and matches_ignore(opt.ignore, m, t):
            skipped["ignored"] += 1
            continue
        if m.usage_based and not opt.include_usage_based:
            skipped["usage_based"] += 1
            continue
        if opt.known_only and not m.known:
            skipped["uncategorized"] += 1
            continue
        cats = m.categories or ["Uncategorized"]
        if category_filter and not any(c.casefold() in category_filter for c in cats):
            skipped["category_filter"] += 1
            continue
        key = (merchant_key(m), t.currency)
        merchants[key] = m
        if t.amount < 0:
            refunds[key].append(t)
        else:
            groups[key].append(t)
            considered += 1

    subscriptions: list[dict] = []
    flags: list[dict] = []

    def add_flag(kind: str, sub: Optional[dict], m: Merchant, currency: str, d: date, message: str, **extra):
        f = {
            "type": kind,
            "merchant": m.name,
            "currency": currency,
            "date": d.isoformat(),
            "subscription": None,
            "message": message,
        }
        f.update(extra)
        flags.append(f)
        if sub is not None:
            sub["_flags"].append(f)
        return f

    for key in sorted(groups):
        m = merchants[key]
        currency = key[1]
        group = sorted(groups[key], key=lambda t: (t.date, t.source, t.line))
        paid, conversions, _ = separate_trials(group, opt, m)
        clusters = make_clusters(paid, opt)
        chains, remaining = find_chains(clusters, m, opt)

        for conv in conversions:
            p = conv["paid"]
            owner = next((ch for ch in chains if any(t is p or t == p for c in ch.clusters for t in c.items)), None)
            # Transaction objects are unique in practice, but equal dataclasses
            # can occur; matching by identity is preferable.
            if owner is None:
                owner = next((ch for ch in chains if any(
                    t == p for c in ch.clusters for t in c.items
                )), None)
            if owner is None and m.known and "monthly" in opt.cadences:
                cl = next((c for c in remaining if any(t == p for t in c.items)), None)
                if cl is not None:
                    ch = Chain(CADENCES["monthly"], [cl])
                    chains.append(ch)
                    remaining = [c for c in remaining if c is not cl]

        # Attach isolated extra charges that fall inside an existing billing
        # cycle, after all independent recurring series have been identified.
        for cl in list(remaining):
            best = None
            for ch in chains:
                if len(ch.clusters) < 2:
                    continue
                for idx, base in enumerate(ch.clusters):
                    start = base.date
                    end = advance(start, ch.cadence)
                    if idx + 1 < len(ch.clusters):
                        end = min(end, ch.clusters[idx + 1].date)
                    if start <= cl.date < end:
                        period = (advance(start, ch.cadence) - start).days
                        # An extra charge must occur well before the next renewal.
                        if (cl.date - start).days <= period * 0.65 and compatible(
                            base.main.amount, cl.main.amount, min(opt.amount_tolerance, Decimal("0.10"))
                        ):
                            distance = (cl.date - start).days
                            if best is None or distance < best[0]:
                                best = (distance, base)
                        break
            if best:
                best[1].items.extend(cl.items)
                remaining.remove(cl)

        available_refunds = sorted(refunds.get(key, []), key=lambda t: t.date)

        def consume_refund(t: Transaction) -> Optional[Transaction]:
            for i, r in enumerate(available_refunds):
                if -r.amount == t.amount and 0 <= (r.date - t.date).days <= 60:
                    return available_refunds.pop(i)
            return None

        for ch in sorted(chains, key=lambda x: x.clusters[0].date):
            main = [c.main for c in ch.clusters]
            first, last = main[0], main[-1]
            cadence = ch.cadence
            anchor = first.date.day
            if cadence.months:
                days = [t.date.day for t in main]
                counts = Counter(days)
                anchor = max(counts, key=lambda d: (counts[d], d == days[-1], d))
                # Preserve month-end billing such as Jan 31, Feb 28, Mar 31.
                if len(main) >= 2 and all(
                    t.date.day == calendar.monthrange(t.date.year, t.date.month)[1] for t in main
                ):
                    anchor = 31
            next_date = advance(last.date, cadence, 1, anchor if cadence.months else None)
            grace = cadence.grace if opt.grace_days is None else opt.grace_days
            overdue_days = max(0, (as_of - next_date).days)
            status = "possibly_cancelled" if as_of > next_date + timedelta(days=grace) else "active"
            tentative = len(main) == 1
            if tentative or len(main) == 2:
                confidence = "low"
            elif len(main) >= 6 and ch.missed == 0 and ch.deviation / (len(main) - 1) <= 0.5:
                confidence = "high"
            else:
                confidence = "medium"

            annual = money(last.amount * cadence.per_year)
            all_charges = sorted((t for c in ch.clusters for t in c.items), key=lambda t: (t.date, t.source, t.line))
            sub = {
                "id": "",
                "merchant": m.name,
                "recognized": m.known,
                "categories": list(m.categories) or ["Uncategorized"],
                "currency": currency,
                "cadence": cadence.name,
                "status": status,
                "confidence": confidence,
                "tentative": tentative,
                "charge_count": len(main),
                "total_charges": len(all_charges),
                "first_charge": first.date.isoformat(),
                "last_charge": last.date.isoformat(),
                "next_expected": next_date.isoformat(),
                "overdue_days": overdue_days,
                "missed_cycles": ch.missed,
                "last_amount": fmt(last.amount),
                "annual_cost": fmt(annual),
                "monthly_cost": fmt(annual / 12),
                "total_spent": fmt(sum((t.amount for t in all_charges), ZERO)),
                "usage": None,
                "charges": [tx_dict(t) for t in all_charges],
                "_flags": [],
                "_key": key[0],
                "_merchant": m,
            }
            if opt.usage:
                sub["usage"] = format(opt.usage.get(key[0], ZERO).normalize(), "f")
            subscriptions.append(sub)

            for previous, current in zip(main, main[1:]):
                diff = current.amount - previous.amount
                if diff > 0 and diff / previous.amount >= Decimal("0.01"):
                    pct = (diff / previous.amount * 100).quantize(Decimal("0.1"))
                    add_flag(
                        "price_increase", sub, m, currency, current.date,
                        f"{m.name} increased from {currency} {fmt(previous.amount)} to "
                        f"{currency} {fmt(current.amount)} ({pct}%).",
                        previous_amount=fmt(previous.amount),
                        new_amount=fmt(current.amount),
                        increase_percent=str(pct),
                        annual_increase=fmt(diff * cadence.per_year),
                    )
                elif diff < 0 and -diff / previous.amount >= Decimal("0.01"):
                    add_flag(
                        "price_decrease", sub, m, currency, current.date,
                        f"{m.name} decreased from {currency} {fmt(previous.amount)} to "
                        f"{currency} {fmt(current.amount)}.",
                        previous_amount=fmt(previous.amount),
                        new_amount=fmt(current.amount),
                    )

            for c in ch.clusters:
                for extra in sorted(c.items[1:], key=lambda t: t.date):
                    refund = consume_refund(extra)
                    details = dict(
                        amount=fmt(extra.amount),
                        original=tx_dict(c.main),
                        duplicate=tx_dict(extra),
                        refunded=refund is not None,
                    )
                    if refund is not None:
                        details["refund"] = tx_dict(refund)
                    msg = (
                        f"{m.name} charged {currency} {fmt(c.main.amount)} on {c.main.date.isoformat()} "
                        f"and {currency} {fmt(extra.amount)} on {extra.date.isoformat()} in the same billing cycle."
                    )
                    if refund is not None:
                        msg += f" Refunded on {refund.date.isoformat()}."
                    add_flag("duplicate_charge", sub, m, currency, extra.date, msg, **details)

            for conv in conversions:
                p = conv["paid"]
                if any(t == p for t in all_charges) and not conv.get("_assigned"):
                    conv["_assigned"] = True
                    tr = conv["trial"]
                    sub.setdefault("trial", tx_dict(tr))
                    add_flag(
                        "trial_conversion", sub, m, currency, p.date,
                        f"{m.name} charged {currency} {fmt(p.amount)} on {p.date.isoformat()}, "
                        f"after a {currency} {fmt(tr.amount)} trial or verification charge on {tr.date.isoformat()}."
                        + (" Only one paid charge is present; monthly billing is assumed." if tentative else ""),
                        trial_amount=fmt(tr.amount),
                        paid_amount=fmt(p.amount),
                        trial_date=tr.date.isoformat(),
                    )

            if status == "possibly_cancelled":
                add_flag(
                    "possibly_cancelled", sub, m, currency, next_date,
                    f"{m.name} was expected on {next_date.isoformat()}; no charge appears through {as_of.isoformat()}.",
                )

        for conv in conversions:
            if not conv.get("_assigned"):
                tr, p = conv["trial"], conv["paid"]
                add_flag(
                    "trial_conversion", None, m, currency, p.date,
                    f"{m.name} charged {currency} {fmt(p.amount)} on {p.date.isoformat()}, "
                    f"after a {currency} {fmt(tr.amount)} trial or verification charge on {tr.date.isoformat()}. "
                    "No recurring series was confirmed.",
                    trial_amount=fmt(tr.amount),
                    paid_amount=fmt(p.amount),
                    trial_date=tr.date.isoformat(),
                )

    if opt.active_only:
        hidden = [s for s in subscriptions if s["status"] != "active"]
        hidden_flags = {id(f) for s in hidden for f in s["_flags"]}
        flags = [f for f in flags if id(f) not in hidden_flags]
        subscriptions = [s for s in subscriptions if s["status"] == "active"]

    if opt.sort == "name":
        subscriptions.sort(key=lambda s: (s["merchant"].casefold(), s["currency"], s["first_charge"]))
    elif opt.sort == "next":
        subscriptions.sort(key=lambda s: (s["next_expected"], s["merchant"].casefold()))
    else:
        subscriptions.sort(key=lambda s: (
            s["status"] != "active", s["currency"], -Decimal(s["annual_cost"]),
            s["merchant"].casefold(), s["first_charge"],
        ))

    for i, s in enumerate(subscriptions, 1):
        s["id"] = f"sub-{i:03d}"
        for f in s["_flags"]:
            f["subscription"] = s["id"]

    same: dict[tuple[str, str], list[dict]] = defaultdict(list)
    active = [s for s in subscriptions if s["status"] == "active"]
    for s in active:
        same[(s["_key"], s["currency"])].append(s)
    for (_, currency), subs in same.items():
        if len(subs) > 1:
            total = sum((Decimal(s["annual_cost"]) for s in subs), ZERO)
            ids = [s["id"] for s in subs]
            flags.append({
                "type": "duplicate_subscription",
                "merchant": subs[0]["merchant"],
                "currency": currency,
                "date": max(s["last_charge"] for s in subs),
                "subscription": ids[0],
                "subscriptions": ids,
                "message": (
                    f"{len(subs)} active recurring series for {subs[0]['merchant']} "
                    f"({', '.join(ids)}), totaling {currency} {fmt(total)} per year. "
                    "These may be separate accounts or duplicate subscriptions."
                ),
            })

    by_category: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for s in active:
        for c in s["categories"]:
            if c == "Uncategorized" and not s["recognized"]:
                continue
            if category_filter and c.casefold() not in category_filter:
                continue
            if not catalog.categories.get(c, {"overlap": True}).get("overlap", True):
                continue
            by_category[(c, s["currency"])].append(s)

    overlaps = []
    prefer_keys = [merchant_lookup_key(p, catalog) for p in opt.prefer]
    for (category, currency), subs in by_category.items():
        if len(subs) < 2:
            continue

        def cheap(s):
            return (Decimal(s["annual_cost"]), s["first_charge"], s["merchant"].casefold(), s["id"])

        strategy = opt.keep
        if strategy == "auto":
            strategy = "most-used" if opt.usage else "cheapest"
        preferred = []
        for pk in prefer_keys:
            preferred = [s for s in subs if s["_key"] == pk]
            if preferred:
                break
        if preferred:
            keeper = min(preferred, key=cheap)
            reason = "selected with --prefer"
        elif strategy == "most-used":
            # If none of the services has recorded usage, fall back to cost.
            if any(Decimal(s["usage"] or "0") > 0 for s in subs):
                keeper = min(subs, key=lambda s: (-Decimal(s["usage"] or "0"),) + cheap(s))
                reason = f"used most often: {keeper['usage']} uses"
            else:
                keeper = min(subs, key=cheap)
                reason = "lowest annual cost; no usage recorded for this category"
        elif strategy == "longest":
            keeper = min(subs, key=lambda s: (s["first_charge"],) + cheap(s))
            reason = "longest billing history"
        else:
            keeper = min(subs, key=cheap)
            reason = "lowest annual cost"

        others = sorted((s for s in subs if s is not keeper), key=lambda s: -Decimal(s["annual_cost"]))
        combined = sum((Decimal(s["annual_cost"]) for s in subs), ZERO)
        savings = combined - Decimal(keeper["annual_cost"])
        entry = {
            "category": category,
            "currency": currency,
            "subscriptions": [s["id"] for s in [keeper] + others],
            "merchants": [s["merchant"] for s in [keeper] + others],
            "combined_annual_cost": fmt(combined),
            "keep": keeper["id"],
            "keep_merchant": keeper["merchant"],
            "reason": reason,
            "review": [s["id"] for s in others],
            "review_merchants": [s["merchant"] for s in others],
            "potential_annual_savings": fmt(savings),
        }
        note = catalog.categories.get(category, {}).get("note")
        if note:
            entry["note"] = note
        overlaps.append(entry)
    overlaps.sort(key=lambda o: (o["currency"], -Decimal(o["combined_annual_cost"]), o["category"]))

    summary_currencies = {}
    currencies = sorted({s["currency"] for s in subscriptions} | {f["currency"] for f in flags})
    for cur in currencies:
        cur_active = [s for s in active if s["currency"] == cur]
        annual = sum((Decimal(s["annual_cost"]) for s in cur_active), ZERO)
        cur_overlaps = [o for o in overlaps if o["currency"] == cur]
        protected = {o["keep"] for o in cur_overlaps}
        removable = {sid for o in cur_overlaps for sid in o["review"]} - protected
        savings = sum((Decimal(s["annual_cost"]) for s in cur_active if s["id"] in removable), ZERO)
        duplicate_total = sum((
            Decimal(f["amount"]) for f in flags
            if f["type"] == "duplicate_charge" and f["currency"] == cur and not f.get("refunded")
        ), ZERO)
        summary_currencies[cur] = {
            "active_subscriptions": len(cur_active),
            "active_annual_cost": fmt(annual),
            "active_monthly_cost": fmt(annual / 12),
            "potential_overlap_savings": fmt(savings),
            "unrefunded_duplicate_charges": fmt(duplicate_total),
        }

    for s in subscriptions:
        s.pop("_flags", None)
        s.pop("_key", None)
        s.pop("_merchant", None)

    order = {
        "duplicate_charge": 0, "duplicate_subscription": 1, "price_increase": 2,
        "trial_conversion": 3, "price_decrease": 4, "possibly_cancelled": 5,
    }
    flags.sort(key=lambda f: (order.get(f["type"], 99), f["date"], f["merchant"].casefold()))

    unknown_active = [s["merchant"] for s in active if not s["recognized"]]
    return {
        "as_of": as_of.isoformat(),
        "summary": {
            "transactions_read": len(loaded.transactions),
            "expenses_analyzed": considered,
            "subscriptions": len(subscriptions),
            "active_subscriptions": len(active),
            "possibly_cancelled": sum(s["status"] == "possibly_cancelled" for s in subscriptions),
            "overlapping_categories": len(overlaps),
            "currencies": summary_currencies,
            "uncategorized_active": sorted(set(unknown_active)),
        },
        "subscriptions": subscriptions,
        "overlaps": overlaps,
        "flags": flags,
        "inputs": loaded.mappings,
        "skipped": dict(sorted(skipped.items())),
        "warnings": warnings,
    }
