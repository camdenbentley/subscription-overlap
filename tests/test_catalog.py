import unittest

from helpers import Base

from subscription_overlap.catalog import Catalog, normalize_merchant
from subscription_overlap.errors import InputError


class CatalogTests(Base, unittest.TestCase):
    def test_builtin_size(self):
        c = Catalog()
        self.assertGreaterEqual(len(c.entries), 150)
        for m in c.entries.values():
            self.assertTrue(m.categories, m.name)
            for cat in m.categories:
                self.assertIn(cat, c.categories)

    def test_builtin_names_resolve(self):
        c = Catalog()
        # Ambiguous single-word names resolve when used as the whole descriptor.
        failures = []
        for m in list(c.entries.values()):
            found = c.resolve(m.name)
            if found.name != m.name:
                failures.append((m.name, found.name))
        self.assertEqual(failures, [])

    def test_processor_noise(self):
        cases = {
            "SQ *BLUE BOTTLE COFFEE #123": "blue bottle coffee",
            "PAYPAL *ACME CLOUD INC": "acme cloud",
            "TST*MORNING BAKERY STORE 42": "morning bakery",
            "CHECKCARD 1201 ACME LLC REF123456": "acme",
            "ACME.COM 800-555-1234": "acme",
            "STRIPE* ACME SERVICES A1B2C3D4E5": "acme services",
            "PURCHASE AUTHORIZED ON 12/01 ACME CO": "acme",
            "12345": "12345",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_merchant(raw), expected)

    def test_product_specific_matches(self):
        c = Catalog()
        cases = {
            "GOOGLE *YouTube Premium": "YouTube Premium",
            "GOOGLE *ADOBE": "Adobe Creative Cloud",
            "GITHUB COPILOT": "GitHub Copilot",
            "GITHUB.COM": "GitHub",
            "AMAZON PRIME VIDEO": "Prime Video",
            "AMAZON PRIME*1234ABCD": "Amazon Prime",
            "DROPBOX SIGN": "Dropbox Sign",
            "SHOPIFY* KLAVIYO": "Klaviyo",
            "DISNEY+": "Disney+",
            "BOX.COM": "Box",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(c.resolve(raw).name, expected)

    def test_no_partial_or_ambiguous_matches(self):
        c = Catalog()
        for raw in ["FRESH MEAL BOX", "AMAZON MARKETPLACE", "MAX DONUTS", "NETFLIXISH STORE"]:
            # MAX DONUTS starts with an ambiguous name but has unrelated words.
            with self.subTest(raw=raw):
                self.assertFalse(c.resolve(raw).known)

    def test_alternative_description(self):
        c = Catalog()
        self.assertEqual(c.resolve("Monthly payment", ("Spotify USA",)).name, "Spotify")

    def test_custom_add_override_disable(self):
        p = self.json_file({
            "merchants": [
                {"name": "Acme", "category": "Design tools", "aliases": ["acme billing"]},
                {"name": "Notion", "categories": ["Project management"]},
                {"name": "Hulu", "disabled": True},
            ],
            "categories": {"Design tools": {"overlap": False}},
        })
        c = Catalog([p])
        self.assertEqual(c.resolve("ACME BILLING 123").categories, ["Design tools"])
        self.assertEqual(c.resolve("NOTION LABS").categories, ["Project management"])
        self.assertFalse(c.resolve("HULU").known)
        self.assertFalse(c.categories["Design tools"]["overlap"])

    def test_custom_alias_takes_priority(self):
        p = self.json_file({"merchants": [{"name": "Special Service", "category": "Custom", "aliases": ["netflix"]}]})
        # Use the full descriptor with an additional word: custom still wins.
        self.assertEqual(Catalog([p]).resolve("NETFLIX").name, "Special Service")

    def test_roundtrip(self):
        c = Catalog()
        p = self.json_file(c.to_dict())
        self.assertEqual(Catalog([p], builtin=False).to_dict(), c.to_dict())

    def test_invalid_catalogs(self):
        cases = [
            [], {"version": 2}, {"merchants": {}}, {"merchants": [{}]},
            {"merchants": [{"name": "A", "aliases": "abc"}]},
            {"merchants": [{"name": "A", "categories": [3]}]},
            {"merchants": [{"name": "A", "disabled": "yes"}]},
            {"categories": {"A": {"overlap": "no"}}},
            {"unexpected": 1},
        ]
        for i, data in enumerate(cases):
            with self.subTest(i=i), self.assertRaises(InputError):
                Catalog([self.json_file(data)])
        with self.assertRaises(InputError):
            Catalog([self.file("{broken")])
