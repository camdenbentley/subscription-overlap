"""Generate the synthetic example exports. No real account data is used."""

import csv
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent


def write(name, header, rows):
    with open(HERE / name, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


def us(d):
    return d.strftime("%m/%d/%Y")


def main():
    chase, amex, capital = [], [], []

    def add_chase(d, desc, amount, category="Shopping", kind="Sale"):
        chase.append((d, desc, category, kind, amount))

    add_chase(date(2025, 12, 15), "AMAZON PRIME*AB12CD34E", "-139.00")
    add_chase(date(2025, 12, 28), "LOCAL COFFEE", "-4.50", "Food & Drink")

    for month in range(7, 13):
        def day(n):
            return date(2026, month, n)

        add_chase(day(2), "OPENAI *CHATGPT SUBSCR", "-20.00")
        add_chase(day(5), f"KLAVIYO INC {month:02d}48291", "-45.00" if month < 10 else "-60.00")
        add_chase(day(9), "JUDGE.ME", "-15.00")
        add_chase(day(12), "NETFLIX.COM", "-15.49" if month < 11 else "-17.99", "Entertainment")
        add_chase(day(18), "PAYPAL *SPOTIFY USA", "-11.99", "Entertainment")
        add_chase(day(20), "SHOPIFY* 482193847", "-105.00")
        groceries = {7: (3, "23.40"), 8: (17, "81.12"), 9: (22, "36.75"),
                     10: (6, "119.30"), 11: (28, "42.18"), 12: (13, "95.60")}
        gd, ga = groceries[month]
        add_chase(day(gd), "CORNER GROCERY #%04d" % month, "-" + ga, "Groceries")
        if month <= 9:
            amex.append((day(7), "MAILCHIMP *MONTHLY", "20.00"))
        amex.append((day(3), "ANTHROPIC* CLAUDE SUB", "20.00"))
        amex.append((day(11), "LOOX LTD", "12.99"))
        amex.append((day(14), "CANVA* 02183-8441", "15.00"))
        amex.append((day(16), "FIGMA MONTHLY", "16.00"))
        capital.append((day(8), "PAYPAL *OAKSTREET GYM 0042", "29.00", ""))
        if month >= 9:
            capital.append((day(10), "OMNISEND", "16.00", ""))

    # A second billing of the same service in one cycle.
    add_chase(date(2026, 11, 13), "NETFLIX.COM", "-17.99", "Entertainment")
    # A trial followed by paid billing.
    amex.append((date(2026, 10, 8), "1PASSWORD *TRIAL", "0.00"))
    amex.append((date(2026, 10, 22), "1PASSWORD", "3.99"))
    amex.append((date(2026, 11, 22), "1PASSWORD", "3.99"))
    amex.append((date(2026, 12, 22), "1PASSWORD", "3.99"))
    # Annual renewal.
    add_chase(date(2026, 12, 15), "AMAZON PRIME*ZZ91YY22X", "-139.00")

    # Weekly recurring delivery.
    d = date(2026, 11, 4)
    while d <= date(2026, 12, 23):
        capital.append((d, "TST* FRESH MEAL BOX", "12.00", ""))
        d += timedelta(days=7)

    capital.append((date(2026, 12, 1), "BRIGHTBUNDLE REVIEWS", "9.00", ""))
    capital.append((date(2026, 11, 1), "BRIGHTBUNDLE REVIEWS", "9.00", ""))
    capital.append((date(2026, 10, 1), "BRIGHTBUNDLE REVIEWS", "9.00", ""))

    add_chase(date(2026, 12, 27), "Payment Thank You - Web", "500.00", "", "Payment")
    add_chase(date(2026, 12, 28), "TARGET 00012345", "-86.42")
    amex.append((date(2026, 12, 29), "AUTOPAY PAYMENT - THANK YOU", "-800.00"))
    capital.append((date(2026, 12, 29), "CAPITAL ONE MOBILE PYMT", "", "300.00"))

    chase.sort(key=lambda r: r[0])
    amex.sort(key=lambda r: r[0])
    capital.sort(key=lambda r: r[0])
    write("chase.csv", ["Transaction Date", "Post Date", "Description", "Category", "Type", "Amount", "Memo"],
          [[us(d), us(d + timedelta(days=1)), desc, cat, kind, amt, ""] for d, desc, cat, kind, amt in chase])
    write("amex.csv", ["Date", "Description", "Card Member", "Account #", "Amount", "Extended Details",
                       "Appears On Your Statement As", "Category"],
          [[us(d), desc, "EXAMPLE CUSTOMER", "-1000", amt, "", desc, "Business Services"] for d, desc, amt in amex])
    write("capital_one.csv", ["Transaction Date", "Posted Date", "Card No.", "Description", "Category", "Debit", "Credit"],
          [[d.isoformat(), d.isoformat(), "1234", desc, "Other", dr, cr] for d, desc, dr, cr in capital])


if __name__ == "__main__":
    main()
