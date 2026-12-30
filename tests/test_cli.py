import csv
import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import Base, EXAMPLES, SRC

from subscription_overlap.render import spreadsheet_safe


class CliTests(Base, unittest.TestCase):
    def examples(self):
        return [EXAMPLES / "chase.csv", EXAMPLES / "amex.csv", EXAMPLES / "capital_one.csv"]

    def test_example_report(self):
        code, out, err = self.cli(*self.examples(), "--format", "json")
        self.assertEqual(code, 0, err)
        r = json.loads(out)
        subs = {s["merchant"]: s for s in r["subscriptions"]}
        self.assertEqual(len(subs), 17)
        self.assertEqual(subs["Mailchimp"]["status"], "possibly_cancelled")
        self.assertEqual(subs["Amazon Prime"]["cadence"], "annual")
        self.assertEqual({o["category"] for o in r["overlaps"]},
                         {"AI chat assistants", "Email marketing", "Design tools", "Product reviews"})
        self.assertEqual(err, "")

    def test_text_and_markdown(self):
        code, out, _ = self.cli(*self.examples())
        self.assertEqual(code, 0)
        self.assertIn("OVERLAPPING SUBSCRIPTIONS", out)
        code, out, _ = self.cli(*self.examples(), "-f", "markdown", "--limit", "2")
        self.assertEqual(code, 0)
        self.assertIn("| Merchant |", out)
        self.assertIn("more not shown", out)
        code, out, _ = self.cli(*self.examples(), "--summary")
        self.assertNotIn("SUBSCRIPTIONS\n", out.split("\n", 1)[-1])

    def test_csv_sections(self):
        for section, column in [("subscriptions", "merchant"), ("overlaps", "category"), ("flags", "type")]:
            with self.subTest(section=section):
                code, out, err = self.cli(*self.examples(), "-f", "csv", "--csv-section", section)
                self.assertEqual(code, 0, err)
                rows = list(csv.DictReader(io.StringIO(out)))
                self.assertTrue(rows)
                self.assertIn(column, rows[0])

    def test_formula_and_control_characters(self):
        for value in ["=SUM(A1)", "+cmd", "-cmd", "@cmd", "  =1"]:
            self.assertTrue(spreadsheet_safe(value).startswith("'"))
        p = self.txfile([
            ("2026-01-01", "=EVIL\x1b[31m", "5"),
            ("2026-02-01", "=EVIL\x1b[31m", "5"),
            ("2026-03-01", "=EVIL\x1b[31m", "5"),
        ])
        code, out, _ = self.cli(p)
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b", out)

    def test_inspect(self):
        code, out, _ = self.cli(*self.examples(), "--inspect")
        self.assertEqual(code, 0)
        self.assertEqual([x["format"] for x in json.loads(out)], ["Chase", "Amex", "Capital One"])

    def test_catalog_commands(self):
        code, out, _ = self.cli("--dump-catalog")
        self.assertEqual(code, 0)
        self.assertGreaterEqual(len(json.loads(out)["merchants"]), 150)
        code, out, _ = self.cli("--list-catalog", "password")
        self.assertEqual(code, 0)
        self.assertIn("1Password", out)
        self.assertNotIn("Netflix", out)

    def test_usage_file(self):
        p = self.file("merchant,uses\nChatGPT,4\nClaude,80\n")
        code, out, err = self.cli(*self.examples(), "--usage", p, "-f", "json")
        self.assertEqual(code, 0, err)
        o = next(o for o in json.loads(out)["overlaps"] if o["category"] == "AI chat assistants")
        self.assertEqual(o["keep_merchant"], "Claude")
        bad = self.file("merchant,uses\nChatGPT,-1\n")
        self.assertEqual(self.cli(*self.examples(), "--usage", bad)[0], 2)

    def test_output_protection(self):
        target = Path(self.tmp.name) / "report.md"
        self.assertEqual(self.cli(*self.examples(), "-o", target)[0], 0)
        self.assertEqual(self.cli(*self.examples(), "-o", target)[0], 2)
        self.assertEqual(self.cli(*self.examples(), "-o", target, "--force", "-f", "json")[0], 0)
        json.loads(target.read_text())
        source = self.txfile([("2026-01-01", "Netflix", "10")])
        before = Path(source).read_text()
        self.assertEqual(self.cli(source, "-o", source, "--force")[0], 2)
        self.assertEqual(Path(source).read_text(), before)

    def test_invalid_options(self):
        cases = [
            [], ["--amount-tolerance", "nan"], ["--amount-tolerance", "2"],
            ["--min-charges", "1"], ["--grace-days", "-1"], ["--cadences", "daily"],
            ["--as-of", "yesterday"], ["--currency", "dollars"], ["--keep", "most-used"],
            ["--limit", "-2"],
        ]
        for i, case in enumerate(cases):
            args = case if i == 0 else self.examples() + case
            with self.subTest(case=case):
                code, out, err = self.cli(*args)
                self.assertEqual(code, 2)
                self.assertIn("error:", err)

    def test_fail_on(self):
        self.assertEqual(self.cli(*self.examples(), "--fail-on", "overlap")[0], 1)
        self.assertEqual(self.cli(*self.examples(), "--fail-on", "flag")[0], 1)
        p = self.txfile([("2026-01-01", "Target", "10")])
        self.assertEqual(self.cli(p, "--fail-on", "any")[0], 0)

    def test_quiet(self):
        p = self.file("Date,Description,Amount\n2026-01-01,Netflix,10\n")
        self.assertIn("warning:", self.cli(p)[2])
        self.assertEqual(self.cli(p, "--quiet")[2], "")

    def test_stdin_module(self):
        env = dict(os.environ, PYTHONPATH=str(SRC))
        data = (EXAMPLES / "chase.csv").read_bytes()
        p = subprocess.run(
            [sys.executable, "-m", "subscription_overlap", "-", "-f", "json"],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
        )
        self.assertEqual(p.returncode, 0, p.stderr.decode())
        self.assertTrue(json.loads(p.stdout)["subscriptions"])
