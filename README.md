# subscription-overlap

Find recurring subscriptions in bank and credit-card CSV exports and see which ones do the same job. **subscription-overlap** detects weekly, monthly, quarterly, and annual charges, estimates their yearly cost, groups active services by category, and flags duplicate charges, price increases, trial conversions, and subscriptions that appear to have stopped.

It runs entirely offline with Python's standard library. No API keys, bank connections, or third-party packages are needed.

## Why

In a [December 2026 post on X](https://x.com/i/status/2137986760596701345), the author wrote:

> Someone should build an AI tool that looks at your SaaS subscriptions and tells you which ones do the same job. I want to know why I'm paying three companies for the same feature.

This project takes a deterministic, local approach to that problem. A Shopify merchant might pay for Klaviyo and Omnisend, or for several review apps across different brands, without noticing that the charges are spread across multiple cards. Upload nothing: run the command on the CSV files exported from your banks.

## Installation

Requires Python 3.9 or later.

```bash
pip install git+https://github.com/camdenbentley/subscription-overlap
```

From a local clone:

```bash
pip install .
# Or run without installing:
PYTHONPATH=src python -m subscription_overlap --help
```

## Quick start

The files in [examples/](examples/) are synthetic exports from Chase, American Express, and Capital One.

```bash
subscription-overlap examples/chase.csv examples/amex.csv examples/capital_one.csv
```

Output:

```text
Subscriptions as of 2026-12-29: 16 active, 1 possibly cancelled, 4 overlapping categories.

USD: active cost $4,986.52/year ($415.54/month); potential overlap savings $1,332.00/year; unrefunded duplicate charges $17.99.

SUBSCRIPTIONS

ID       Merchant              Cadence  Last amount  Annual cost  Last charge  Next expected  Status
-------  --------------------  -------  -----------  -----------  -----------  -------------  ------------------
sub-001  Shopify               monthly  $105.00      $1,260.00    2026-12-20   2027-01-20     active
sub-002  Klaviyo               monthly  $60.00       $720.00      2026-12-05   2027-01-05     active
sub-003  Fresh Meal Box        weekly   $12.00       $624.00      2026-12-23   2026-12-30     active
sub-004  Oakstreet Gym         monthly  $29.00       $348.00      2026-12-08   2027-01-08     active
sub-005  ChatGPT               monthly  $20.00       $240.00      2026-12-02   2027-01-02     active
sub-006  Claude                monthly  $20.00       $240.00      2026-12-03   2027-01-03     active
sub-007  Netflix               monthly  $17.99       $215.88      2026-12-12   2027-01-12     active
sub-008  Figma                 monthly  $16.00       $192.00      2026-12-16   2027-01-16     active
sub-009  Omnisend              monthly  $16.00       $192.00      2026-12-10   2027-01-10     active
sub-010  Canva                 monthly  $15.00       $180.00      2026-12-14   2027-01-14     active
sub-011  Judge.me              monthly  $15.00       $180.00      2026-12-09   2027-01-09     active
sub-012  Loox                  monthly  $12.99       $155.88      2026-12-11   2027-01-11     active
sub-013  Spotify               monthly  $11.99       $143.88      2026-12-18   2027-01-18     active
sub-014  Amazon Prime          annual   $139.00      $139.00      2026-12-15   2027-12-15     active
sub-015  Brightbundle Reviews  monthly  $9.00        $108.00      2026-12-01   2027-01-01     active
sub-016  1Password             monthly  $3.99        $47.88       2026-12-22   2027-01-22     active
sub-017  Mailchimp             monthly  $20.00       $240.00      2026-09-07   2026-10-07     possibly cancelled

OVERLAPPING SUBSCRIPTIONS

- Email marketing: Omnisend, Klaviyo — $912.00/year combined.
    Keep Omnisend (lowest annual cost); review Klaviyo. Potential savings: $720.00/year.
- AI chat assistants: ChatGPT, Claude — $480.00/year combined.
    Keep ChatGPT (lowest annual cost); review Claude. Potential savings: $240.00/year.
- Design tools: Canva, Figma — $372.00/year combined.
    Keep Canva (lowest annual cost); review Figma. Potential savings: $192.00/year.
- Product reviews: Loox, Judge.me — $335.88/year combined.
    Keep Loox (lowest annual cost); review Judge.me. Potential savings: $180.00/year.

BILLING FLAGS

- [duplicate charge] Netflix charged USD 17.99 on 2026-11-12 and USD 17.99 on 2026-11-13 in the same billing cycle.
- [price increase] Klaviyo increased from USD 45.00 to USD 60.00 (33.3%).
- [price increase] Netflix increased from USD 15.49 to USD 17.99 (16.1%).
- [trial conversion] 1Password charged USD 3.99 on 2026-10-22, after a USD 0.00 trial or verification charge on 2026-10-08.
- [possibly cancelled] Mailchimp was expected on 2026-10-07; no charge appears through 2026-12-29.

Uncategorized active merchants: Brightbundle Reviews, Fresh Meal Box, Oakstreet Gym. Add them with --catalog to check their overlap.
```

Each file is interpreted separately, so you can combine a bank export where purchases are negative with a credit-card export where purchases are positive.

## Usage

Check how the columns were detected:

```bash
subscription-overlap examples/chase.csv examples/capital_one.csv --inspect
```

Export reports:

```bash
subscription-overlap examples/chase.csv examples/amex.csv examples/capital_one.csv --format markdown --output report.md
subscription-overlap examples/chase.csv --format json --output report.json
subscription-overlap examples/chase.csv --format csv --csv-section overlaps
```


### Renewal calendar

```bash
subscription-overlap examples/chase.csv examples/amex.csv --format ics --output renewals.ics
subscription-overlap examples/chase.csv --format ics --calendar-days 90 --reminder-days 7 --output renewals.ics --force
```

Import `renewals.ics` into Google Calendar, Apple Calendar, or Outlook. It contains an all-day event for each expected renewal of every active subscription, starting from the analysis date (`--as-of`, or the latest transaction) and covering 365 days by default. Each event reminds you three days beforehand at 09:00 local time; use `--reminder-days -1` to omit reminders. Events include recorded price changes and overlap recommendations. Possibly cancelled subscriptions are omitted. Dates are estimates; generate a new calendar after importing newer statements. Older statements produce a calendar relative to those statements, so set `--as-of` to today to start from the current date.

Recommend services based on actual usage:

```bash
subscription-overlap examples/chase.csv examples/amex.csv --usage examples/usage.csv
subscription-overlap examples/chase.csv --prefer Klaviyo --category "Email marketing"
```

With the example usage data, the AI chat assistants overlap becomes:

```text
- AI chat assistants: Claude, ChatGPT — $480.00/year combined.
    Keep Claude (used most often: 130 uses); review ChatGPT. Potential savings: $240.00/year.
- Design tools: Figma, Canva — $372.00/year combined.
    Keep Figma (used most often: 65 uses); review Canva. Potential savings: $180.00/year.
- Product reviews: Loox, Judge.me — $335.88/year combined.
    Keep Loox (lowest annual cost; no usage recorded for this category); review Judge.me. Potential savings: $180.00/year.
```

Filter and read from standard input:

```bash
subscription-overlap examples/chase.csv --active-only --known-only --ignore Shopify
cat examples/amex.csv | subscription-overlap - --format csv
```

## Input files

Use a CSV with a header row. The tool looks for the header within the first 50 rows and supports comma, semicolon, tab, and pipe delimiters. Files can be UTF-8, UTF-16, or Windows-1252.

| Export | Recognized layout | Expenses |
|---|---|---|
| Chase credit card | `Transaction Date, Post Date, Description, Category, Type, Amount, Memo` | Negative |
| Chase bank | `Details, Posting Date, Description, Amount, Type, Balance, ...` | Negative |
| American Express | `Date, Description, Amount, Extended Details, Appears On Your Statement As, ...` | Positive |
| Capital One | `Transaction Date, Posted Date, Card No., Description, Category, Debit, Credit` | Debit column |
| Apple Card | `Transaction Date, Clearing Date, Description, Merchant, Category, Type, Amount (USD), ...` | Positive |
| Mercury | `Date (UTC), Description, Amount, Status, Bank Description, ...` | Negative |
| Stripe-style | Charges or invoices with creation/date, amount, description, and customer or payment fields | Positive |

For other files, common column names are matched automatically. If most nonzero amounts are negative, negative values are treated as expenses. If most are positive, positive values are treated as expenses and a warning is printed. Unsigned amounts accompanied by debit/credit transaction types use those types.

Separate debit and credit columns are recognized under names such as `Debit`/`Credit`, `Withdrawals`/`Deposits`, and `Money Out`/`Money In`.

### Custom columns and amounts

```bash
subscription-overlap custom.csv --date-col "When" --desc-col "Paid to" --amount-col "Value" --sign positive
subscription-overlap custom.csv --debit-col "Out" --credit-col "In"
subscription-overlap european.csv --decimal-comma --date-order dmy --currency EUR
subscription-overlap stripe.csv --amount-unit cents
```

Column overrides apply to every file in the command. If your exports use different nonstandard column names, analyze them separately or normalize the headers.

Supported amounts include currency symbols, ISO currency codes, thousands separators, parentheses for negative values, and trailing minus signs. Use `--decimal-comma` for values such as `1.234,56`.

Supported dates include ISO dates and timestamps, numeric dates with slashes or hyphens, two-digit years, and month names. Ambiguous numeric dates default to month/day/year. If a file contains an unambiguous day-first date, the whole file is read as day-first.

Different currencies are always totaled separately. No exchange rates are fetched or applied.

Pending, failed, cancelled, declined, and similar transactions are skipped when a status column identifies them. Transfers and recognized credit-card payments are excluded unless you pass `--include-transfers`. Advertising and usage-based cloud infrastructure charges are excluded unless you pass `--include-usage-based`.

Invalid rows produce a warning and are skipped. Use `--strict` to stop on the first invalid row.

### Combining overlapping exports

Byte-for-byte identical files are skipped. Matching transaction IDs across files are also merged. Other repeated charges are preserved because they may be real duplicate bills. If two different exports cover overlapping date ranges, pass `--dedupe-imports` to remove repeated transactions that match across those files.

## How detection works

### Merchants

The normalizer removes payment-processor prefixes such as `SQ *`, `PAYPAL *`, `TST*`, and `STRIPE*`, as well as store numbers, reference IDs, domain suffixes, and legal suffixes such as `INC` and `LLC`. The bundled catalog recognizes 322 merchants across 56 categories, including Shopify apps, marketing software, AI tools, design tools, streaming services, and personal utilities.

### Recurring charges

| Cadence | Allowed date variation | Grace period before possibly cancelled |
|---|---:|---:|
| Weekly | 2 days | 3 days |
| Monthly | 4 days | 7 days |
| Quarterly | 7 days | 10 days |
| Annual | 15 days | 20 days |

Optional `biweekly` and `semiannual` cadences can be enabled with `--cadences`.

By default, catalog merchants and annual plans need two charges; other merchants need three. Weekly, monthly, and quarterly series may contain an occasional missed cycle. Consecutive charges can differ by up to 35% relative to the larger amount, with a further allowance of 10 cents for small variations. Change this with `--amount-tolerance`.

The annualized cost is the latest regular charge multiplied by the number of billing periods per year. Duplicate extra charges are reported separately and are not added to this recurring estimate.

The reference date is the latest transaction date across all inputs. Use `--as-of YYYY-MM-DD` to evaluate a different date; transactions after that date are ignored. If an export ends before the current date, pass `--as-of` with today's date to check whether subscriptions should still be considered active. For a possibly cancelled subscription, **Next expected** shows the first missed charge date.

### Billing flags

- **duplicate charge**: another similar charge from the same merchant within the same billing cycle, including charges on the same day. If a matching refund follows within 60 days, the flag records the refund.
- **duplicate subscription**: two or more active recurring series from the same merchant, for example separate accounts billed on different days.
- **price increase** and **price decrease**: a change of at least 1% between consecutive regular charges.
- **trial conversion**: the first paid charge within 60 days after a charge from 0 to 1 in the transaction currency. If a catalog merchant has only one paid charge after the trial, it is shown as a tentative monthly subscription marked with `?`.
- **possibly cancelled**: the next charge is overdue by more than the grace period.

### Overlaps and recommendations

An overlap is a category containing at least two active subscriptions in the same currency. By default, the recommendation is to keep the one with the lowest annual cost. `--keep longest` keeps the longest-running one. Supplying `--usage` keeps the most-used service, falling back to cost when no usage is recorded for that category. `--prefer MERCHANT` overrides the choice for that merchant's categories. Billing frequency is not treated as a measure of usage.

The usage file has two columns:

```csv
merchant,uses
ChatGPT,42
Claude,130
```

The total potential savings count each subscription only once and never count a subscription that another category recommends keeping. These are suggestions to review; services in the same category are not always interchangeable.

## Custom catalog

Browse or export the built-in catalog:

```bash
subscription-overlap --list-catalog
subscription-overlap --list-catalog "email marketing"
subscription-overlap --dump-catalog --output my-catalog.json
```

Add or change entries with a smaller JSON file. The included [examples/custom_catalog.json](examples/custom_catalog.json) adds a fictional Shopify review app:

```json
{
  "version": 1,
  "merchants": [
    {
      "name": "BrightBundle Reviews",
      "category": "Product reviews",
      "aliases": [
        "brightbundle",
        "bright bundle reviews"
      ]
    }
  ]
}
```

```bash
subscription-overlap examples/chase.csv examples/amex.csv examples/capital_one.csv --catalog examples/custom_catalog.json --category "Product reviews"
```

Result:

```text
- Product reviews: BrightBundle Reviews, Judge.me, Loox — $443.88/year combined.
    Keep BrightBundle Reviews (lowest annual cost); review Judge.me, Loox. Potential savings: $335.88/year.
```

Rules for custom catalogs:

- A new merchant is added. A merchant with the same name as an existing one updates it; existing aliases are retained.
- Use `category` for one category or `categories` for several. New categories are created automatically.
- Aliases match whole words, ignoring case and punctuation.
- Set `"disabled": true` on a merchant to remove it.
- Set `"usage_based": true` to exclude a merchant's charges by default.
- Add `"categories": {"Domain registrations": {"overlap": false}}` to stop a category from generating overlap warnings.
- Repeat `--catalog` to apply several files in order.

## Options

| Option | Description |
|---|---|
| `CSV ...` | One or more CSV exports; use `-` for standard input. |
| `--date-col` | Name of the date column |
| `--desc-col` | Name of the merchant description column |
| `--amount-col` | Name of the signed amount column |
| `--debit-col` | Name of the debit (expense) column |
| `--credit-col` | Name of the credit (refund or income) column |
| `--sign` | Sign used for expenses in amount columns (default: auto, per file) |
| `--date-order` | Order of numeric dates; auto uses month-first unless a file proves otherwise (default: auto) |
| `--currency` | Currency when the export does not specify one (default: USD) |
| `--decimal-comma` | Parse amounts written like 1.234,56 |
| `--amount-unit` | Use cents for amount values in minor currency units (default: major) |
| `--dedupe-imports` | Remove matching transactions repeated across overlapping export files |
| `--strict` | Fail on the first invalid transaction instead of skipping it |
| `--inspect` | Show detected columns and amount conventions as JSON and exit |
| `--catalog` | Add or override merchants from a JSON catalog; repeatable |
| `--dump-catalog` | Print the merged catalog as editable JSON and exit |
| `--list-catalog` | List catalog merchants, optionally filtered by a search term |
| `--as-of` | Analyze through this date (YYYY-MM-DD); default: latest transaction date in the input |
| `--min-charges` | Minimum charges per subscription (default: 2 for known merchants and annual plans, otherwise 3) |
| `--amount-tolerance` | Allowed relative difference between consecutive charges, from 0 to 0.9 (default: 0.35) |
| `--grace-days` | Days after an expected charge before marking a subscription possibly cancelled (default: depends on cadence) |
| `--cadences` | Comma-separated cadences: weekly, biweekly, monthly, quarterly, semiannual, annual (default: weekly,monthly,quarterly,annual) |
| `--known-only` | Only analyze merchants found in the catalog |
| `--ignore` | Exclude merchants or descriptions containing this text; repeatable |
| `--category` | Only include this category; repeatable |
| `--active-only` | Hide possibly cancelled subscriptions and their flags |
| `--include-usage-based` | Also analyze usage-based advertising and cloud infrastructure charges |
| `--include-transfers` | Also analyze transfers and credit-card payments |
| `--keep` | Overlap recommendation: auto uses usage data if supplied, otherwise lowest cost (default: auto) |
| `--usage` | CSV with merchant,uses columns describing actual usage |
| `--prefer` | Prefer keeping this merchant when it overlaps others; repeatable, first match wins |
| `-f`, `--format` | Report format (default: text) |
| `--csv-section` | Section to export with --format csv (default: subscriptions) |
| `--sort` | Sort subscriptions by annual cost, name, or next expected charge (default: annual) |
| `--limit` | Maximum entries per section in text and Markdown; -1 shows all |
| `--summary` | Show only totals in text and Markdown |
| `-o`, `--output` | Write the report to a file instead of stdout |
| `--force` | Overwrite an existing output file |
| `-q`, `--quiet` | Suppress warnings on stderr |
| `--fail-on` | Exit with code 1 if overlaps, billing issues, or either are found (default: never) |

Output files are not overwritten unless you pass `--force`, and an output file can never replace an input file. Text and Markdown reports honor `--limit` and `--summary`; JSON always contains the full report. JSON monetary values are decimal strings.

Exit codes: `0` success, `1` when the condition selected by `--fail-on` is met, and `2` for input or usage errors. `--fail-on flag` covers unrefunded duplicate charges, duplicate subscriptions, price increases, and trial conversions.

## Library usage

```python
from subscription_overlap.detect import analyze
from subscription_overlap.parsing import load_files

loaded = load_files(["examples/chase.csv", "examples/amex.csv"])
report = analyze(loaded)
for overlap in report["overlaps"]:
    print(overlap["category"], overlap["keep_merchant"], overlap["potential_annual_savings"])
```

## Privacy

All processing happens locally, and the tool makes no network requests. Reports contain merchant names, amounts, and, in JSON, original transaction descriptions and source filenames. Review a report before sharing it. Do not commit private bank exports to a public repository.

## Limitations

- Shopify often combines its plan and multiple app subscriptions into a single bank charge. The same applies to Apple and Google app-store billing. A combined charge cannot be split into individual apps without more detailed billing data.
- Some recurring expenses, such as rent or meal deliveries, can be detected even though they are not software subscriptions. Use `--ignore` or `--known-only` to filter them.
- A missing charge is only evidence that a subscription may have been cancelled. The payment may have moved to another card.
- The tool does not cancel subscriptions or contact any service.

## Development

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
python examples/generate.py
```

## Contributing

Issues and pull requests are welcome. To add a merchant or fix an alias, edit [src/subscription_overlap/catalog.json](src/subscription_overlap/catalog.json). Include only synthetic or fully anonymized data in tests and bug reports. Run the test suite on Python 3.9 or later before submitting a change, and keep the project free of runtime dependencies.

## License

[MIT](LICENSE) © 2026 Camden Bentley.
