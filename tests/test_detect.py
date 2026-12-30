import unittest
from datetime import date, timedelta
from decimal import Decimal

from helpers import Base, FIXTURES, flags, monthly

from subscription_overlap.detect import CADENCES, advance, analyze
from subscription_overlap.errors import InputError
from subscription_overlap.parsing import Loaded, load_files


class DetectionTests(Base, unittest.TestCase):
    def test_monthly(self):
        r = self.analyze_rows(monthly("NETFLIX.COM", ["15.49"] * 6))
        self.assertEqual(len(r["subscriptions"]), 1)
        s = r["subscriptions"][0]
        self.assertEqual(s["cadence"], "monthly")
        self.assertEqual(s["annual_cost"], "185.88")
        self.assertEqual(s["last_charge"], "2026-06-10")
        self.assertEqual(s["next_expected"], "2026-07-10")
        self.assertEqual(s["status"], "active")
        self.assertEqual(s["confidence"], "high")

    def test_weekly(self):
        rows = [(date(2026, 1, 1) + timedelta(days=7 * i), "Neighborhood Laundry", "8") for i in range(6)]
        r = self.analyze_rows(rows)
        s = r["subscriptions"][0]
        self.assertEqual((s["cadence"], s["charge_count"], s["annual_cost"]), ("weekly", 6, "416.00"))

    def test_annual_and_leap_day(self):
        r = self.analyze_rows([("2024-02-29", "Local Association", "120"), ("2025-02-28", "Local Association", "120")])
        self.assertEqual(r["subscriptions"][0]["cadence"], "annual")
        r = self.analyze_rows([("2025-03-01", "GoDaddy", "120"), ("2026-03-01", "GoDaddy", "120")])
        s = r["subscriptions"][0]
        self.assertEqual((s["cadence"], s["annual_cost"], s["next_expected"]), ("annual", "120.00", "2027-03-01"))
        self.assertEqual(advance(date(2024, 2, 29), CADENCES["annual"]), date(2025, 2, 28))

    def test_unknown_annual(self):
        r = self.analyze_rows([("2025-03-01", "Local Association", "120"), ("2026-03-01", "Local Association", "120")])
        self.assertEqual(r["subscriptions"][0]["cadence"], "annual")

    def test_quarterly(self):
        r = self.analyze_rows([(d, "Acme Hosting Service", "30") for d in ["2026-01-05", "2026-04-05", "2026-07-05", "2026-10-05"]])
        self.assertEqual(r["subscriptions"][0]["cadence"], "quarterly")
        self.assertEqual(r["subscriptions"][0]["annual_cost"], "120.00")

    def test_optional_cadences(self):
        rows = [(date(2026, 1, 1) + timedelta(days=14 * i), "Weekly Box Service", "8") for i in range(4)]
        self.assertEqual(self.analyze_rows(rows)["subscriptions"], [])
        r = self.analyze_rows(rows, cadences=("biweekly",))
        self.assertEqual(r["subscriptions"][0]["cadence"], "biweekly")
        rows = [(d, "Adobe", "100") for d in ["2025-12-01", "2026-06-01", "2026-12-01"]]
        self.assertEqual(self.analyze_rows(rows, cadences=("semiannual",))["subscriptions"][0]["cadence"], "semiannual")

    def test_month_end(self):
        rows = [(d, "Netflix", "10") for d in ["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30"]]
        s = self.analyze_rows(rows)["subscriptions"][0]
        self.assertEqual(s["charge_count"], 4)
        self.assertEqual(s["next_expected"], "2026-05-31")

    def test_weekend_shifts(self):
        rows = [(d, "Netflix", "10") for d in ["2026-01-10", "2026-02-12", "2026-03-10", "2026-04-08"]]
        self.assertEqual(self.analyze_rows(rows)["subscriptions"][0]["charge_count"], 4)

    def test_missed_cycle(self):
        rows = [(d, "Netflix", "10") for d in ["2026-01-10", "2026-02-10", "2026-04-10", "2026-05-10"]]
        s = self.analyze_rows(rows)["subscriptions"][0]
        self.assertEqual(s["charge_count"], 4)
        self.assertEqual(s["missed_cycles"], 1)

    def test_unknown_requires_more_evidence(self):
        rows = monthly("Local Hardware", ["10", "10"])
        self.assertEqual(self.analyze_rows(rows)["subscriptions"], [])
        self.assertEqual(len(self.analyze_rows(rows, min_charges=2)["subscriptions"]), 1)

    def test_irregular_and_variable_purchases(self):
        rows = [
            ("2026-01-01", "Restaurant", "12"),
            ("2026-01-06", "Restaurant", "80"),
            ("2026-02-17", "Restaurant", "31"),
            ("2026-04-03", "Restaurant", "150"),
        ]
        self.assertEqual(self.analyze_rows(rows)["subscriptions"], [])
        variable = monthly("Variable Shop", ["10", "90", "20", "200"])
        self.assertEqual(self.analyze_rows(variable)["subscriptions"], [])

    def test_price_increase_and_decrease(self):
        r = self.analyze_rows(monthly("Netflix", ["10", "12", "12", "11"]))
        up = flags(r, "price_increase")
        self.assertEqual(len(up), 1)
        self.assertEqual(up[0]["previous_amount"], "10.00")
        self.assertEqual(up[0]["new_amount"], "12.00")
        self.assertEqual(up[0]["annual_increase"], "24.00")
        self.assertEqual(len(flags(r, "price_decrease")), 1)

    def test_tiny_price_changes_not_flagged(self):
        r = self.analyze_rows(monthly("Netflix", ["100.00", "100.20", "100.20"]))
        self.assertEqual(flags(r, "price_increase"), [])

    def test_amount_tolerance(self):
        rows = monthly("Netflix", ["10", "10", "14", "14"])
        self.assertEqual(len(self.analyze_rows(rows, amount_tolerance=Decimal("0.1"))["subscriptions"]), 2)
        r = self.analyze_rows(monthly("Netflix", ["10", "11", "12"]), amount_tolerance=Decimal("0"))
        self.assertEqual(r["subscriptions"], [])

    def test_cancellation(self):
        rows = monthly("Netflix", "10", start=8)
        self.assertEqual(self.analyze_rows(rows, as_of=date(2026, 11, 17))["subscriptions"][0]["status"], "active")
        r = self.analyze_rows(rows, as_of=date(2026, 11, 18))
        self.assertEqual(r["subscriptions"][0]["status"], "possibly_cancelled")
        self.assertEqual(len(flags(r, "possibly_cancelled")), 1)
        self.assertEqual(r["summary"]["currencies"]["USD"]["active_annual_cost"], "0.00")
        r = self.analyze_rows(rows, as_of=date(2026, 11, 18), grace_days=20)
        self.assertEqual(r["subscriptions"][0]["status"], "active")

    def test_as_of_excludes_future(self):
        r = self.analyze_rows(monthly("Netflix", ["10"] * 5), as_of=date(2026, 3, 15))
        self.assertEqual(r["subscriptions"][0]["charge_count"], 3)
        self.assertEqual(r["skipped"]["after_as_of"], 2)

    def test_duplicate_charge(self):
        rows = monthly("Netflix", ["10"] * 4)
        rows.append(("2026-02-11", "NETFLIX", "10"))
        r = self.analyze_rows(rows)
        self.assertEqual(len(r["subscriptions"]), 1)
        self.assertEqual(r["subscriptions"][0]["charge_count"], 4)
        self.assertEqual(r["subscriptions"][0]["total_charges"], 5)
        d = flags(r, "duplicate_charge")
        self.assertEqual(len(d), 1)
        self.assertFalse(d[0]["refunded"])
        self.assertEqual(r["summary"]["currencies"]["USD"]["unrefunded_duplicate_charges"], "10.00")

    def test_duplicate_later_in_cycle(self):
        rows = monthly("Netflix", ["10"] * 4)
        rows.append(("2026-02-20", "Netflix", "10"))
        r = self.analyze_rows(rows)
        self.assertEqual(len(flags(r, "duplicate_charge")), 1)

    def test_same_day_duplicates(self):
        rows = monthly("Netflix", ["10"] * 3) + [("2026-03-10", "Netflix", "10")]
        self.assertEqual(len(flags(self.analyze_rows(rows), "duplicate_charge")), 1)

    def test_refunded_duplicate(self):
        rows = monthly("Netflix", ["10"] * 3)
        rows += [("2026-02-11", "Netflix", "10"), ("2026-02-15", "Netflix", "-10")]
        r = self.analyze_rows(rows)
        self.assertTrue(flags(r, "duplicate_charge")[0]["refunded"])
        self.assertEqual(r["summary"]["currencies"]["USD"]["unrefunded_duplicate_charges"], "0.00")

    def test_parallel_subscriptions(self):
        rows = monthly("Canva", ["15"] * 4, day=2) + monthly("Canva", ["15"] * 4, day=17)
        r = self.analyze_rows(rows)
        self.assertEqual(len(r["subscriptions"]), 2)
        self.assertEqual(len(flags(r, "duplicate_subscription")), 1)

    def test_different_plans_same_merchant(self):
        rows = monthly("Dropbox", ["12"] * 4, day=2) + monthly("Dropbox", ["20"] * 4, day=2)
        r = self.analyze_rows(rows)
        self.assertEqual(sorted(s["last_amount"] for s in r["subscriptions"]), ["12.00", "20.00"])
        self.assertEqual(flags(r, "duplicate_charge"), [])

    def test_zero_trial(self):
        rows = [("2025-12-27", "Notion", "0")] + monthly("Notion", ["10"] * 3)
        r = self.analyze_rows(rows)
        f = flags(r, "trial_conversion")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["trial_amount"], "0.00")
        self.assertEqual(flags(r, "price_increase"), [])

    def test_one_dollar_trial(self):
        r = analyze(load_files([str(FIXTURES / "stripe_invoices.csv")]))
        self.assertEqual(len(flags(r, "trial_conversion")), 1)
        self.assertEqual(r["subscriptions"][0]["merchant"], "Notion")

    def test_single_paid_charge_after_trial(self):
        r = self.analyze_rows([("2026-01-01", "Figma", "1"), ("2026-01-15", "Figma", "16")])
        self.assertTrue(r["subscriptions"][0]["tentative"])
        self.assertEqual(r["subscriptions"][0]["cadence"], "monthly")
        r = self.analyze_rows([("2026-01-01", "Unknown Service", "0"), ("2026-01-15", "Unknown Service", "16")])
        self.assertEqual(r["subscriptions"], [])
        self.assertEqual(len(flags(r, "trial_conversion")), 1)

    def test_cheap_recurring_plan_is_not_trial(self):
        r = self.analyze_rows(monthly("iCloud", ["0.99"] * 4))
        self.assertEqual(len(r["subscriptions"]), 1)
        self.assertEqual(r["subscriptions"][0]["last_amount"], "0.99")
        self.assertEqual(flags(r, "trial_conversion"), [])

    def test_verification_during_subscription(self):
        rows = monthly("Netflix", ["10"] * 3) + [("2026-02-20", "Netflix", "0")]
        self.assertEqual(flags(self.analyze_rows(rows), "trial_conversion"), [])

    def test_old_trial_not_linked(self):
        rows = [("2025-01-01", "Netflix", "0")] + monthly("Netflix", ["10"] * 3)
        self.assertEqual(flags(self.analyze_rows(rows), "trial_conversion"), [])

    def test_transfers_and_usage_excluded(self):
        rows = (monthly("CHASE CREDIT CRD AUTOPAY", "500") +
                monthly("FACEBK *ADS", "100") + monthly("Netflix", "10"))
        # FACEBK without further detail is still advertising.
        r = self.analyze_rows(rows)
        self.assertEqual([s["merchant"] for s in r["subscriptions"]], ["Netflix"])
        self.assertEqual(r["skipped"]["transfers"], 3)
        self.assertEqual(r["skipped"]["usage_based"], 3)
        r = self.analyze_rows(rows, include_transfers=True, include_usage_based=True)
        self.assertEqual(len(r["subscriptions"]), 3)

    def test_filters(self):
        rows = (monthly("Netflix", "10", start=1) + monthly("Hulu", "10", start=10) +
                monthly("Local Gym", "20", start=10))
        r = self.analyze_rows(rows, active_only=True)
        self.assertNotIn("Netflix", [s["merchant"] for s in r["subscriptions"]])
        r = self.analyze_rows(rows, known_only=True)
        self.assertNotIn("Local Gym", [s["merchant"] for s in r["subscriptions"]])
        r = self.analyze_rows(rows, ignore=["hulu"])
        self.assertNotIn("Hulu", [s["merchant"] for s in r["subscriptions"]])
        r = self.analyze_rows(rows, categories=["video streaming"])
        self.assertEqual({s["merchant"] for s in r["subscriptions"]}, {"Netflix", "Hulu"})
        with self.assertRaises(InputError):
            self.analyze_rows(rows, categories=["No such category"])

    def test_sorting(self):
        rows = monthly("Netflix", "10", day=3) + monthly("Adobe", "50", day=20) + monthly("Canva", "5", day=12)
        self.assertEqual([s["merchant"] for s in self.analyze_rows(rows)["subscriptions"]], ["Adobe Creative Cloud", "Netflix", "Canva"])
        self.assertEqual([s["merchant"] for s in self.analyze_rows(rows, sort="name")["subscriptions"]], ["Adobe Creative Cloud", "Canva", "Netflix"])
        self.assertEqual(self.analyze_rows(rows, sort="next", as_of=date(2026, 3, 21))["subscriptions"][0]["merchant"], "Netflix")

    def test_empty(self):
        r = analyze(Loaded())
        self.assertEqual(r["subscriptions"], [])
        self.assertTrue(r["warnings"])


class OverlapTests(Base, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.rows = (monthly("ChatGPT", "20", start=9) +
                     monthly("Claude", "30", start=8) +
                     monthly("Perplexity", "10", start=10, day=12))

    def test_cheapest(self):
        r = self.analyze_rows(self.rows, as_of=date(2026, 12, 1))
        # Claude ends in October; Perplexity runs October through December.
        o = r["overlaps"][0]
        self.assertEqual(o["category"], "AI chat assistants")
        self.assertEqual(o["keep_merchant"], "Perplexity")
        self.assertEqual(set(o["merchants"]), {"ChatGPT", "Perplexity"})
        self.assertEqual(o["combined_annual_cost"], "360.00")
        self.assertEqual(o["potential_annual_savings"], "240.00")

    def test_usage_longest_and_preferred(self):
        rows = monthly("ChatGPT", "20", start=9) + monthly("Claude", "30", start=8)
        r = self.analyze_rows(rows, usage={"known:claude": Decimal("50")})
        self.assertEqual(r["overlaps"][0]["keep_merchant"], "Claude")
        r = self.analyze_rows(rows, keep="longest")
        self.assertEqual(r["overlaps"][0]["keep_merchant"], "Claude")
        r = self.analyze_rows(rows, prefer=["ChatGPT"], usage={"known:claude": Decimal("50")})
        self.assertEqual(r["overlaps"][0]["keep_merchant"], "ChatGPT")

    def test_currencies_are_separate(self):
        a = self.txfile(monthly("ChatGPT", "20"), currency="USD")
        b = self.txfile(monthly("Claude", "20"), currency="EUR")
        from subscription_overlap.parsing import ReaderOptions
        r = analyze(load_files([a, b], ReaderOptions(sign="negative")))
        self.assertEqual(r["overlaps"], [])
        self.assertEqual(set(r["summary"]["currencies"]), {"USD", "EUR"})

    def test_uncategorized_and_disabled_categories(self):
        rows = monthly("Local Gym", "20") + monthly("Other Local Service", "30")
        self.assertEqual(self.analyze_rows(rows)["overlaps"], [])
        rows = monthly("Netflix", "10") + monthly("Hulu", "12")
        r = self.analyze_rows(rows, catalog={"categories": {"Video streaming": {"overlap": False}}})
        self.assertEqual(r["overlaps"], [])

    def test_annual_and_monthly_compared_by_annual_cost(self):
        rows = [("2025-12-10", "Dropbox", "100"), ("2026-12-10", "Dropbox", "100")]
        rows += monthly("Google One", "10", start=10)
        r = self.analyze_rows(rows)
        self.assertEqual(r["overlaps"][0]["keep_merchant"], "Dropbox")

    def test_multicategory_savings_not_double_counted(self):
        cat = {"merchants": [
            {"name": "Alpha Service", "categories": ["One", "Two"]},
            {"name": "Beta Service", "categories": ["One", "Two"]},
        ]}
        rows = monthly("Alpha Service", "10") + monthly("Beta Service", "20")
        r = self.analyze_rows(rows, catalog=cat)
        self.assertEqual(len(r["overlaps"]), 2)
        self.assertEqual(r["summary"]["currencies"]["USD"]["potential_overlap_savings"], "240.00")
