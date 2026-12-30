"""Merchant normalization and the built-in and user-supplied catalogs."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Optional

from .errors import InputError


def words(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.casefold().replace("&", " and ")
    text = text.replace("+", " plus ")
    text = re.sub(r"['’]", "", text)
    return " ".join(re.findall(r"[^\W_]+", text, flags=re.UNICODE))


PREFIXES = [
    r"sq\s*\*", r"square\s*\*", r"tst\s*\*", r"paypal\s*\*", r"pp\s*\*",
    r"sp\s*\*", r"stripe\s*\*", r"paddle(?:\.net)?\s*\*", r"py\s*\*",
    r"in\s*\*", r"ls\s*\*", r"lemon\s*squeezy\s*\*", r"dnh\s*\*",
    r"ckos\s*\*", r"pos\s*\*", r"sumup\s*\*", r"iz\s*\*",
    r"purchase authorized on\s+\d{1,2}/\d{1,2}",
    r"recurring payment authorized on\s+\d{1,2}/\d{1,2}",
    r"recurring debit card", r"recurring payment", r"recurring purchase",
    r"debit card purchase", r"debit card", r"checkcard", r"check card",
    r"pos purchase", r"pos debit", r"pos", r"ach debit", r"ach withdrawal",
    r"preauthorized ach", r"pre-authorized", r"web payment", r"card purchase",
    r"purchase",
]
LEGAL = {"inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "gmbh", "plc", "llp", "co"}
BILLING = {"subscription", "subscriptions", "recurring", "monthly", "annual", "yearly"}


def strip_prefixes(text: str) -> str:
    s = unicodedata.normalize("NFKC", text).strip()
    for _ in range(6):
        changed = False
        for pattern in PREFIXES:
            m = re.match(pattern, s, re.I)
            if not m:
                continue
            end = m.end()
            rest = s[end:]
            # A processor prefix must end at a separator, unless it already
            # consumed an asterisk (as in "TST*COFFEE").
            consumed = s[:end]
            if rest and not consumed.endswith("*") and not rest[0].isspace() and rest[0] not in "*:#-":
                continue
            rest = rest.lstrip(" \t*:#-")
            if rest:
                s = rest
                changed = True
                break
        if not changed:
            break
    return s


AMBIGUOUS_TAILS = {
    "com", "net", "org", "io", "ai", "app", "us", "usa", "bill", "billing",
    "payment", "premium", "pro", "plus", "plan", "online", "help", "san",
    "francisco", "ca", "digital", "services",
}

# Very common words identify a service only when they stand alone or are
# followed by billing noise.
STRICT_AMBIGUOUS = {
    "box", "max", "kit", "front", "later", "make", "close", "render", "around",
    "bear", "craft", "mem", "pika", "fera", "att", "poe", "rivo",
}
# Other ordinary words identify a service when they begin the descriptor.
AMBIGUOUS = STRICT_AMBIGUOUS | {
    "runway", "linear", "buffer", "keeper", "recharge", "calm", "granola",
    "claude", "jasper", "cursor", "sketch", "loom", "stamped", "disney",
    "paramount", "peacock", "sling", "tidal", "audible", "rewind", "notion",
    "obsidian", "slack", "zoom", "otter", "fireflies", "fathom", "bench",
    "hover", "doodle", "attentive", "emotive", "postscript", "lovable",
    "windsurf", "shogun", "railway", "pandora", "carbonite",
}


def is_reference(token: str) -> bool:
    if re.fullmatch(r"\d+", token):
        return True
    if re.fullmatch(r"x{2,}\d{2,}", token):
        return True
    digits = sum(c.isdigit() for c in token)
    letters = sum(c.isalpha() for c in token)
    if digits and letters:
        if len(token) >= 8 and digits >= 2:
            return True
        if re.fullmatch(r"(?:ref|id|inv|txn|trans|order)\d+", token):
            return True
    return False


def normalize_merchant(description: str) -> str:
    """Return a normalized key for a merchant that is not in the catalog."""
    s = strip_prefixes(description).lower()
    s = re.sub(r"https?://", "", s)
    s = re.sub(r"\bwww\.", "", s)
    s = re.sub(r"(?<!\d)(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?!\d)", " ", s)
    s = re.sub(r"\.(?:com|net|org|io|co|ai|app)\b", " ", s)
    s = re.sub(r"#\s*[a-z0-9-]+", " ", s)
    s = re.sub(r"\bstore\s*(?:no\.?\s*)?\d+\b", " ", s)
    s = re.sub(r"\b(?:ref|reference|txn|transaction id|order id)[\s:#-]+(?=\S*\d)\S+", " ", s)
    tokens = words(s).split()
    kept = [t for t in tokens if not is_reference(t)]
    while kept and (kept[-1] in LEGAL or kept[-1] in BILLING):
        kept.pop()
    cleaned = []
    for i, t in enumerate(kept):
        if t in {"inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "gmbh", "plc", "llp"}:
            continue
        cleaned.append(t)
    while cleaned and cleaned[-1] in {"usa", "us"} and len(cleaned) > 1:
        cleaned.pop()
    result = " ".join(cleaned)
    return result or words(description) or "unknown merchant"


@dataclass
class Merchant:
    name: str
    categories: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    usage_based: bool = False
    known: bool = True

    def to_dict(self) -> dict:
        d = {"name": self.name, "categories": list(self.categories), "aliases": list(self.aliases)}
        if self.usage_based:
            d["usage_based"] = True
        return d


def read_text(path: str, warnings: Optional[list[str]] = None) -> str:
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise InputError(f"{path}: {exc.strerror or exc}") from exc
    return decode(raw, path, warnings)


def decode(raw: bytes, path: str, warnings: Optional[list[str]] = None) -> str:
    try:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16")
        else:
            text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            raise InputError(f"{path}: invalid UTF-16 text") from exc
        try:
            text = raw.decode("cp1252")
        except UnicodeDecodeError:
            raise InputError(f"{path}: cannot decode file; save it as UTF-8") from exc
        if warnings is not None:
            warnings.append(f"{path}: not UTF-8; read as Windows-1252")
    if "\x00" in text:
        raise InputError(f"{path}: binary data is not supported")
    return text


def is_billing_aggregator(m: Merchant) -> bool:
    return m.name in {"Shopify", "Apple App Store", "Google Play", "Amazon Digital"}


class Catalog:
    def __init__(self, paths: Optional[list[str]] = None, builtin: bool = True):
        self.categories: dict[str, dict] = {}
        self.entries: dict[str, Merchant] = {}
        self._aliases: list[tuple[int, int, str, str]] = []
        self._cache: dict[str, Merchant] = {}
        if builtin:
            text = resources.files("subscription_overlap").joinpath("catalog.json").read_text(encoding="utf-8")
            self._merge(json.loads(text), "built-in catalog", 0)
        for i, path in enumerate(paths or [], start=1):
            text = read_text(path)
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                raise InputError(f"{path}: invalid JSON at line {exc.lineno}: {exc.msg}") from exc
            self._merge(data, path, i)
        self._rebuild()

    def _merge(self, data: object, source: str, priority: int) -> None:
        def fail(msg: str):
            raise InputError(f"{source}: {msg}")

        if not isinstance(data, dict):
            fail("catalog must be a JSON object")
        unknown = set(data) - {"version", "categories", "merchants"}
        if unknown:
            fail("unknown catalog fields: " + ", ".join(sorted(unknown)))
        if data.get("version", 1) != 1:
            fail("unsupported catalog version; expected 1")
        cats = data.get("categories", {})
        if not isinstance(cats, dict):
            fail("'categories' must be an object")
        for name, cfg in cats.items():
            if not isinstance(name, str) or not name.strip():
                fail("category names must be nonempty strings")
            if not isinstance(cfg, dict):
                fail(f"category '{name}' must be an object")
            if set(cfg) - {"overlap", "note"}:
                fail(f"category '{name}' has unknown fields")
            if "overlap" in cfg and not isinstance(cfg["overlap"], bool):
                fail(f"category '{name}': overlap must be true or false")
            if "note" in cfg and not isinstance(cfg["note"], str):
                fail(f"category '{name}': note must be a string")
            merged = dict(self.categories.get(name, {"overlap": True}))
            merged.update(cfg)
            self.categories[name] = merged
        merchants = data.get("merchants", [])
        if not isinstance(merchants, list):
            fail("'merchants' must be a list")
        self._priorities = getattr(self, "_priorities", {})
        for item in merchants:
            if not isinstance(item, dict):
                fail("each merchant must be an object")
            extra = set(item) - {"name", "categories", "category", "aliases", "usage_based", "disabled"}
            if extra:
                fail("unknown merchant fields: " + ", ".join(sorted(extra)))
            name = item.get("name")
            if not isinstance(name, str) or not words(name):
                fail("each merchant needs a nonempty name")
            key = words(name)
            for flag in ("usage_based", "disabled"):
                if flag in item and not isinstance(item[flag], bool):
                    fail(f"merchant '{name}': {flag} must be true or false")
            if item.get("disabled"):
                self.entries.pop(key, None)
                self._priorities.pop(key, None)
                continue
            old = self.entries.get(key)
            if "category" in item and "categories" in item:
                fail(f"merchant '{name}': use either category or categories")
            if "category" in item:
                mc = [item["category"]]
            elif "categories" in item:
                mc = item["categories"]
            elif old:
                mc = list(old.categories)
            else:
                mc = []
            if not isinstance(mc, list) or any(not isinstance(c, str) or not c.strip() for c in mc):
                fail(f"merchant '{name}': categories must be a list of nonempty strings")
            aliases = item.get("aliases", [])
            if not isinstance(aliases, list) or any(not isinstance(a, str) or not words(a) for a in aliases):
                fail(f"merchant '{name}': aliases must be a list of nonempty strings")
            combined = []
            for a in ([name] + (old.aliases if old else []) + aliases):
                if words(a) not in {words(x) for x in combined}:
                    combined.append(a)
            usage = item.get("usage_based", old.usage_based if old else False)
            self.entries[key] = Merchant(name, list(dict.fromkeys(mc)), combined, usage, True)
            self._priorities[key] = priority
            for c in mc:
                self.categories.setdefault(c, {"overlap": True})

    def _rebuild(self) -> None:
        self._aliases = []
        for key, m in self.entries.items():
            priority = self._priorities.get(key, 0)
            for a in m.aliases:
                w = words(a)
                self._aliases.append((priority, len(w), w, key))
        self._aliases.sort(key=lambda x: (-x[0], -x[1], x[2], x[3]))
        self._first: dict[str, list[tuple[int, int, str, str]]] = {}
        for item in self._aliases:
            self._first.setdefault(item[2].split()[0], []).append(item)

    def find(self, description: str) -> Optional[Merchant]:
        # Rebuildable lazy index is created in __init__.
        text = words(strip_prefixes(description))
        tokens = text.split()
        best = None
        best_score = None
        for i, token in enumerate(tokens):
            candidates = list(self._first.get(token, []))
            for priority, length, alias, key in candidates:
                parts = alias.split()
                if tokens[i:i + len(parts)] == parts:
                    if alias in AMBIGUOUS:
                        if i != 0:
                            continue
                    if alias in STRICT_AMBIGUOUS:
                        tail = tokens[i + len(parts):]
                        if any(
                            t not in LEGAL and t not in BILLING and t not in AMBIGUOUS_TAILS
                            and not is_reference(t)
                            for t in tail
                        ):
                            continue
                    # A named Shopify app is more specific than the Shopify
                    # platform that processed or bundled its charge.
                    generic = 0 if is_billing_aggregator(self.entries[key]) else 1
                    score = (priority, generic, length, -i)
                    if best_score is None or score > best_score:
                        best_score = score
                        best = self.entries[key]
        return best

    def resolve(self, description: str, alternatives: tuple[str, ...] = ()) -> Merchant:
        cache_key = json.dumps([description, alternatives], ensure_ascii=False)
        if cache_key in self._cache:
            return self._cache[cache_key]
        found = self.find(description)
        if found is None:
            for alt in alternatives:
                if alt and alt != description:
                    found = self.find(alt)
                    if found:
                        break
        if found is None:
            base = description.strip() or next((a for a in alternatives if a.strip()), "")
            normalized = normalize_merchant(base)
            found = Merchant(normalized.title(), [], [], False, False)
        self._cache[cache_key] = found
        return found

    def to_dict(self) -> dict:
        return {
            "version": 1,
            "categories": self.categories,
            "merchants": sorted((m.to_dict() for m in self.entries.values()), key=lambda m: m["name"].casefold()),
        }


def merchant_key(m: Merchant) -> str:
    return ("known:" if m.known else "other:") + words(m.name)
