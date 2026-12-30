import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from subscription_overlap.calendar_export import escape, render_calendar
from subscription_overlap.cli import main

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = str(ROOT / "examples" / "chase.csv")


def subscription(**changes):
    sub = {
        "id": "sub-001", "merchant": "Example", "categories": ["Video, music"],
        "currency": "USD", "cadence": "monthly", "status": "active", "confidence": "high",
        "tentative": False, "first_charge": "2026-11-30", "last_charge": "2027-01-31",
        "next_expected": "2027-02-28", "last_amount": "10.00",
        "charges": [{"date": "2026-11-30"}, {"date": "2026-12-31"}, {"date": "2027-01-31"}],
    }
    sub.update(changes)
    return sub


def report(*subs, as_of="2027-02-01"):
    return {"as_of": as_of, "subscriptions": list(subs), "flags": [], "overlaps": []}


def events(text):
    unfolded = text.replace("\r\n ", "")
    result = []
    current = None
    for line in unfolded.split("\r\n"):
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT":
            result.append(current)
            current = None
        elif current is not None:
            key, _, value = line.partition(":")
            current.setdefault(key, value)
    return result


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


class CalendarTests(unittest.TestCase):
    def test_month_end_dates(self):
        ev = events(render_calendar(report(subscription()), days=90))
        dates = [e["DTSTART;VALUE=DATE"] for e in ev]
        self.assertEqual(dates, ["20270228", "20270331", "20270430"])
        self.assertEqual(ev[0]["DTEND;VALUE=DATE"], "20270301")

    def test_window_boundaries_and_overdue(self):
        sub = subscription(cadence="weekly", last_charge="2027-01-25", charges=[{"date": "2027-01-25"}])
        ev = events(render_calendar(report(sub), days=8))
        self.assertEqual([e["DTSTART;VALUE=DATE"] for e in ev], ["20270201", "20270208"])
        overdue = subscription(cadence="weekly", last_charge="2027-01-24", charges=[])
        ev = events(render_calendar(report(overdue), days=14))
        self.assertEqual([e["DTSTART;VALUE=DATE"] for e in ev], ["20270207", "20270214"])

    def test_cancelled_subscriptions_are_omitted(self):
        sub = subscription(status="possibly_cancelled")
        self.assertEqual(events(render_calendar(report(sub))), [])
        self.assertEqual(events(render_calendar(report(as_of=None))), [])

    def test_reminders(self):
        rep = report(subscription())
        self.assertIn("TRIGGER;RELATED=START:-PT63H", render_calendar(rep, days=30))
        self.assertIn("TRIGGER;RELATED=START:PT9H", render_calendar(rep, days=30, reminder_days=0))
        self.assertNotIn("BEGIN:VALARM", render_calendar(rep, days=30, reminder_days=-1))

    def test_escaping_and_unicode_folding(self):
        name = "Café; " + "订阅🎬" * 20 + ", Inc.\nBEGIN:VEVENT"
        text = render_calendar(report(subscription(merchant=name)), days=30)
        self.assertEqual(len(events(text)), 1)
        for line in text.split("\r\n"):
            self.assertLessEqual(len(line.encode("utf-8")), 75)
        self.assertNotIn("\n", text.replace("\r\n", ""))
        self.assertIn("Café\\;", events(text)[0]["SUMMARY"])
        self.assertIn("\\nBEGIN:VEVENT", events(text)[0]["SUMMARY"])
        self.assertEqual(escape("a\\b;c,d"), "a\\\\b\\;c\\,d")

    def test_stable_unique_ids(self):
        a = subscription()
        b = subscription(id="sub-002", merchant="Another")
        first = {e["UID"] for e in events(render_calendar(report(a, b), days=90))}
        a2 = subscription(id="sub-009")
        second = {e["UID"] for e in events(render_calendar(report(b, a2), days=90))}
        self.assertEqual(first, second)
        self.assertEqual(len(first), 6)

    def test_cli_file_matches_report(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d, "renewals.ics")
            code, stdout, err = cli(EXAMPLE, "--format", "ics", "--calendar-days", "366", "-o", str(out))
            self.assertEqual(code, 0, err)
            self.assertEqual(stdout, "")
            data = out.read_bytes()
            self.assertTrue(data.startswith(b"BEGIN:VCALENDAR\r\n"))
            ev = events(data.decode("utf-8"))
            self.assertTrue(ev)
            _, js, _ = cli(EXAMPLE, "--format", "json")
            subs = json.loads(js)["subscriptions"]
            for sub in subs:
                matches = [e for e in ev if e["SUMMARY"].startswith(escape(sub["merchant"]) + " renewal")]
                if sub["status"] != "active":
                    self.assertFalse(matches)
                elif sub["next_expected"] >= "2026-12-29":
                    self.assertTrue(matches)
                    self.assertIn(sub["next_expected"].replace("-", ""),
                                  [e["DTSTART;VALUE=DATE"] for e in matches])
            klaviyo = next(e for e in ev if e["SUMMARY"].startswith("Klaviyo"))
            self.assertIn("increased", klaviyo["DESCRIPTION"])
            self.assertNotIn("SHOPIFY*", klaviyo["DESCRIPTION"])

    def test_cli_validation(self):
        for args in [
            ["--format", "ics", "--calendar-days", "0"],
            ["--format", "ics", "--calendar-days", "3651"],
            ["--format", "ics", "--reminder-days", "-2"],
            ["--reminder-days", "2"],
        ]:
            with self.subTest(args=args):
                code, _, err = cli(EXAMPLE, *args)
                self.assertEqual(code, 2)
                self.assertIn("--", err)


if __name__ == "__main__":
    unittest.main()
