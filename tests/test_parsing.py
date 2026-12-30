import unittest
from datetime import date
from decimal import Decimal

from helpers import Base, EXAMPLES, FIXTURES

from subscription_overlap.errors import InputError
from subscription_overlap.parsing import ReaderOptions, load_file, load_files, parse_date, parse_money


class MoneyTests(unittest.TestCase):
    def test_formats(self):
        cases = {
            "$1,234.56": ("1234.56", None),
            "-$12.30": ("-12.30", None),
            "$-12.30": ("-12.30", None),
            "($1,000.00)": ("-1000.00", None),
            "12.00-": ("-12.00", None),
            "+42": ("42.00", None),
            "€19.99": ("19.99", "EUR"),
            "19.99 EUR": ("19.99", "EUR"),
            "GBP 7.50": ("7.50", "GBP"),
            "£3": ("3.00", "GBP"),
            "CA$8.10": ("8.10", "CAD"),
            "−5.00": ("-5.00", None),
            "12.50 DR": ("-12.50", None),
            "12.50 CR": ("12.50", None),
            "0": ("0.00", None),
            ".99": ("0.99", None),
        }
        for raw, (amount, cur) in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(parse_money(raw), (Decimal(amount), cur))

    def test_decimal_comma(self):
        self.assertEqual(parse_money("€1.234,56", decimal_comma=True), (Decimal("1234.56"), "EUR"))
        self.assertEqual(parse_money("-12,50", decimal_comma=True)[0], Decimal("-12.50"))

    def test_invalid(self):
        for raw in ["", "abc", "NaN", "Infinity", "1,23", "--4", "--", "12..3", "$4 EUR", "4.5.6"]:
            with self.subTest(raw=raw), self.assertRaises(InputError):
                parse_money(raw)


class DateTests(unittest.TestCase):
    def test_formats(self):
        expected = date(2026, 3, 4)
        values = [
            "2026-03-04", "2026/03/04", "03/04/2026", "03/04/26", "03-04-2026",
            "Mar 4, 2026", "March 4th, 2026", "4 Mar 2026", "04-Mar-2026",
            "20260304", "2026-03-04T23:15:00Z", "2026-03-04 10:20",
            "2026-03-04 10:20:30.123+00:00", "2026-03-04 10:20 AM",
        ]
        for value in values:
            with self.subTest(value=value):
                self.assertEqual(parse_date(value), expected)
        self.assertEqual(parse_date("04/03/2026", day_first=True), expected)

    def test_unix(self):
        self.assertEqual(parse_date("1767225600"), date(2026, 1, 1))
        self.assertEqual(parse_date("1767225600000"), date(2026, 1, 1))

    def test_invalid(self):
        for value in ["", "2026-02-30", "13/40/2026", "yesterday", "2026-01-01 garbage"]:
            with self.subTest(value=value), self.assertRaises(InputError):
                parse_date(value)


class ImportTests(Base, unittest.TestCase):
    def test_chase_credit(self):
        d = load_file(str(EXAMPLES / "chase.csv"), ReaderOptions())
        self.assertEqual(d.mappings[0]["format"], "Chase")
        self.assertEqual(d.mappings[0]["expenses"], "negative")
        self.assertFalse(d.warnings)
        first_openai = next(t for t in d.transactions if "OPENAI" in t.description)
        self.assertEqual(first_openai.amount, Decimal("20.00"))

    def test_chase_bank_prefers_description(self):
        d = load_file(str(FIXTURES / "chase_bank.csv"), ReaderOptions())
        self.assertEqual(d.mappings[0]["columns"]["description"], "Description")
        self.assertEqual(d.transactions[0].amount, Decimal("11.99"))
        self.assertEqual(d.transactions[-1].amount, Decimal("-2000.00"))

    def test_amex(self):
        d = load_file(str(EXAMPLES / "amex.csv"), ReaderOptions())
        self.assertEqual(d.mappings[0]["format"], "Amex")
        self.assertTrue(all(t.amount >= 0 for t in d.transactions if "ANTHROPIC" in t.description))

    def test_capital_one_split(self):
        d = load_file(str(EXAMPLES / "capital_one.csv"), ReaderOptions())
        self.assertEqual(d.mappings[0]["expenses"], "split")
        self.assertEqual(d.transactions[0].amount, Decimal("29.00"))
        self.assertEqual(d.transactions[-1].amount, Decimal("-300.00"))

    def test_apple_card(self):
        d = load_file(str(FIXTURES / "apple_card.csv"), ReaderOptions())
        self.assertEqual(d.mappings[0]["format"], "Apple Card")
        self.assertEqual(d.transactions[0].currency, "USD")
        self.assertEqual([t.amount for t in d.transactions], [Decimal("11.99")] * 3 + [Decimal("-35.97")])

    def test_mercury_skips_failed_and_pending(self):
        d = load_file(str(FIXTURES / "mercury.csv"), ReaderOptions())
        self.assertEqual(d.mappings[0]["format"], "Mercury")
        self.assertEqual(len(d.transactions), 3)
        self.assertEqual(d.skipped["pending_or_failed"], 2)

    def test_stripe(self):
        d = load_file(str(FIXTURES / "stripe_invoices.csv"), ReaderOptions())
        self.assertEqual(d.mappings[0]["format"], "Stripe")
        self.assertEqual(len(d.transactions), 4)
        self.assertEqual(d.transactions[1].amount, Decimal("10.00"))

    def test_explicit_columns(self):
        p = self.file("When,Who,Taken,Returned\n2026-01-01,Netflix,10,\n2026-01-02,Refund,,3\n")
        opt = ReaderOptions(date_col="When", desc_col="Who", debit_col="Taken", credit_col="Returned")
        d = load_file(p, opt)
        self.assertEqual([t.amount for t in d.transactions], [Decimal("10"), Decimal("-3")])
        p2 = self.file("A,B,C\n2026-01-01,Netflix,10\n")
        d2 = load_file(p2, ReaderOptions(date_col="a", desc_col="b", amount_col="c", sign="positive"))
        self.assertEqual(d2.transactions[0].amount, Decimal("10"))

    def test_missing_explicit_column(self):
        p = self.file("Date,Description,Amount\n2026-01-01,Netflix,-10\n")
        with self.assertRaisesRegex(InputError, "Missing"):
            load_file(p, ReaderOptions(amount_col="Missing"))

    def test_conflicting_overrides(self):
        with self.assertRaises(InputError):
            load_files([], ReaderOptions(amount_col="A", debit_col="B"))

    def test_sign_override(self):
        p = self.file("Date,Description,Amount\n2026-01-01,Netflix,10\n2026-01-02,Refund,-3\n")
        d = load_file(p, ReaderOptions(sign="positive"))
        self.assertEqual([t.amount for t in d.transactions], [Decimal("10"), Decimal("-3")])
        self.assertFalse(d.warnings)

    def test_unknown_positive_format_warns(self):
        p = self.file("Date,Description,Amount\n2026-01-01,Netflix,10\n")
        d = load_file(p, ReaderOptions())
        self.assertEqual(d.transactions[0].amount, Decimal("10"))
        self.assertTrue(d.warnings)

    def test_typed_unsigned_amounts(self):
        p = self.file("Date,Description,Amount,Type\n2026-01-01,Netflix,10,Debit\n2026-01-02,Netflix,3,Refund\n")
        d = load_file(p, ReaderOptions())
        self.assertEqual([t.amount for t in d.transactions], [Decimal("10"), Decimal("-3")])

    def test_positive_type_refund(self):
        p = self.file("Date,Description,Amount,Type\n2026-01-01,Netflix,10,Sale\n2026-01-02,Netflix,10,Refund\n")
        d = load_file(p, ReaderOptions(sign="positive"))
        self.assertEqual(d.transactions[1].amount, Decimal("-10"))

    def test_day_first_detection(self):
        p = self.file("Date,Description,Amount\n03/04/2026,Netflix,-10\n25/04/2026,Netflix,-10\n")
        d = load_file(p, ReaderOptions())
        self.assertEqual(d.transactions[0].date, date(2026, 4, 3))
        mixed = self.file("Date,Description,Amount\n04/25/2026,Netflix,-10\n25/04/2026,Netflix,-10\n")
        with self.assertRaisesRegex(InputError, "mixed"):
            load_file(mixed, ReaderOptions())

    def test_preamble_and_delimiters(self):
        for delimiter in [";", "\t", "|"]:
            with self.subTest(delimiter=delimiter):
                p = self.file("Account statement\n\n" + delimiter.join(["Date", "Merchant", "Amount"]) +
                              "\n" + delimiter.join(["2026-01-01", "Netflix", "-10"]) + "\n")
                d = load_file(p, ReaderOptions())
                self.assertEqual(d.transactions[0].description, "Netflix")

    def test_encodings(self):
        text = "Date,Description,Amount\n2026-01-01,Café,-10\n"
        for enc in ["utf-8-sig", "utf-16", "cp1252"]:
            with self.subTest(enc=enc):
                d = load_file(self.file(text, encoding=enc), ReaderOptions())
                self.assertEqual(d.transactions[0].description, "Café")

    def test_invalid_rows(self):
        p = self.file("Date,Description,Amount\n2026-01-01,Netflix,-10\nbad,Other,-2\n2026-01-03,,-3\n")
        d = load_file(p, ReaderOptions())
        self.assertEqual(len(d.transactions), 1)
        self.assertEqual(d.skipped["invalid"], 2)
        self.assertIn(":3:", d.warnings[0])
        with self.assertRaises(InputError):
            load_file(p, ReaderOptions(strict=True))

    def test_split_conflict(self):
        p = self.file("Date,Description,Debit,Credit\n2026-01-01,A,10,3\n2026-01-02,B,5,\n")
        d = load_file(p, ReaderOptions())
        self.assertEqual(len(d.transactions), 1)
        self.assertIn("both debit and credit", d.warnings[0])

    def test_cents_and_currency(self):
        p = self.file("Date,Description,Amount,Currency\n2026-01-01,Netflix,-1299,EUR\n")
        d = load_file(p, ReaderOptions(amount_unit="cents"))
        self.assertEqual(d.transactions[0].amount, Decimal("12.99"))
        self.assertEqual(d.transactions[0].currency, "EUR")
        bad = self.file("Date,Description,Amount,Currency\n2026-01-01,Netflix,€12.99,USD\n")
        with self.assertRaises(InputError):
            load_file(bad, ReaderOptions())

    def test_empty_and_unknown_files(self):
        for content in ["", "A,B,C\n1,2,3\n", b"\x00\x00abc"]:
            with self.subTest(content=content), self.assertRaises(InputError):
                load_file(self.file(content), ReaderOptions())
        with self.assertRaises(InputError):
            load_file(self.tmp.name + "/missing.csv", ReaderOptions())

    def test_identical_import_files_skipped(self):
        content = "Date,Description,Amount\n2026-01-01,Netflix,-10\n"
        a, b = self.file(content), self.file(content)
        d = load_files([a, b])
        self.assertEqual(len(d.transactions), 1)
        self.assertEqual(d.skipped["duplicate_import"], 1)

    def test_overlapping_imports(self):
        a = self.file("Date,Description,Amount\n2026-01-01,Netflix,-10\n2026-01-01,Netflix,-10\n2026-02-01,Netflix,-10\n")
        b = self.file("Date,Description,Amount\n2026-01-01,Netflix,-10\n2026-01-01,Netflix,-10\n2026-03-01,Netflix,-10\n")
        self.assertEqual(len(load_files([a, b]).transactions), 6)
        d = load_files([a, b], ReaderOptions(dedupe_imports=True))
        self.assertEqual(len(d.transactions), 4)
        self.assertEqual(d.skipped["duplicate_import"], 2)

    def test_transaction_ids_deduplicate_across_files(self):
        a = self.file("id,Date,Description,Amount\n1,2026-01-01,Netflix,-10\n")
        b = self.file("id,Date,Description,Amount\n1,2026-01-01,Netflix,-10\n2,2026-02-01,Netflix,-10\n")
        self.assertEqual(len(load_files([a, b]).transactions), 2)

    def test_multiline_description_and_line_numbers(self):
        p = self.file('Date,Description,Amount\n2026-01-01,"Netflix\nsubscription",-10\nbad,X,-1\n')
        d = load_file(p, ReaderOptions())
        self.assertEqual(d.transactions[0].line, 3)
        self.assertIn(":4:", d.warnings[0])


if __name__ == "__main__":
    unittest.main()
