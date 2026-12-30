import csv
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from subscription_overlap.catalog import Catalog
from subscription_overlap.cli import main
from subscription_overlap.detect import Options, analyze
from subscription_overlap.parsing import ReaderOptions, load_files

FIXTURES = ROOT / "tests" / "fixtures"
EXAMPLES = ROOT / "examples"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.counter = 0

    def file(self, content, name=None, encoding="utf-8"):
        self.counter += 1
        p = Path(self.tmp.name) / (name or f"input-{self.counter}.csv")
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_bytes(content.encode(encoding))
        return str(p)

    def json_file(self, data, name=None):
        return self.file(json.dumps(data), name)

    def txfile(self, rows, currency=None):
        """Write rows of (date, description, expense); store expenses as negatives."""
        from decimal import Decimal
        out = io.StringIO(newline="")
        w = csv.writer(out, lineterminator="\n")
        w.writerow(["Date", "Description", "Amount"] + (["Currency"] if currency else []))
        for d, desc, amount in rows:
            row = [str(d), desc, str(-Decimal(str(amount)))]
            if currency:
                row.append(currency)
            w.writerow(row)
        return self.file(out.getvalue())

    def analyze_rows(self, rows, catalog=None, currency=None, **kwargs):
        loaded = load_files([self.txfile(rows, currency)], ReaderOptions(sign="negative"))
        cat = Catalog([self.json_file(catalog)]) if catalog is not None else Catalog()
        return analyze(loaded, cat, Options(**kwargs))

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()


def monthly(description, amounts, start=1, day=10, year=2026):
    if not isinstance(amounts, (list, tuple)):
        amounts = [amounts] * 3
    rows = []
    for i, amount in enumerate(amounts):
        m = start + i
        y = year + (m - 1) // 12
        m = (m - 1) % 12 + 1
        rows.append((f"{y:04d}-{m:02d}-{day:02d}", description, amount))
    return rows


def flags(report, kind):
    return [f for f in report["flags"] if f["type"] == kind]
