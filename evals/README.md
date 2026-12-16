# Evals

Eighteen samples, each with the extraction it should produce: thirteen supplier invoices (PDF) and
five photos of till receipts (PNG). `manifest.json` lists every case with its file, its kind
(`invoice` or `receipt`), its language (`de`, `it`, `en`) and whether the offline rules baseline is
expected to read it (`rules`).

| Layout           | Looks like                                                              | Cases          |
| ---------------- | ----------------------------------------------------------------------- | -------------- |
| `de-classic`     | German, numbered positions, labels left of the values, `1.234,56 €`     | 01, 02, 03, 08, 09, 12 |
| `de-compact`     | German, units after quantities, one VAT line per rate, `USt-ID DE 123 …` | 04, 05, 11     |
| `en-modern`      | English, description before the article number, three date styles      | 06, 07, 10     |
| `it-fattura`     | Italian, Partita IVA of supplier and buyer, IVA 22% and 10%, `Totale documento` | 13 (models only) |
| receipt, German  | Kassenbon: a DIY store (weighed item, 19% and 7%), a petrol station (litres at 1,799) | rcp-01, rcp-02 |
| receipt, Italian | Documento commerciale: a ferramenta (22%), a building supplier (22% and 10%), a bar (10% and 4%) | rcp-03, rcp-04, rcp-05 |

The invoices cover two VAT rates on one document, fractional quantities, a four-decimal unit price,
thousands separators, lines without article numbers, and invoices with and without a purchase
order. Invoices 01 to 12 match the API's demo seed, so `pnpm demo` uploads the same files. The
receipts are rendered like phone photos: a narrow till roll in a monospace font on a grey table,
tilted 1 to 3 degrees, with uneven light, noise and a slight blur, from a fixed seed. Every company,
VAT ID and IBAN is invented; the check digits are valid and `generate.py` asserts them.

## Receipts: gross to net

Receipts print gross prices; the contract holds net ones. The truth is derived from the printed
values with one rule, which the extractor applies too (`extractor/app/gross.py`), rounding half up:

1. Per line at rate r: net amount = gross amount × 100 / (100 + r), to the cent; unit price =
   gross unit price × 100 / (100 + r), to four decimals, written without trailing zeros.
2. Per rate with gross sum G: VAT = G × r / (100 + r), to the cent, and net = G − VAT. The
   difference between that net and the sum of the line nets goes to the line with the largest
   gross amount (the first on a tie). The receipt's VAT summary prints exactly these amounts.
3. Gross total = the printed total, VAT total = the sum of the VAT per rate, net total = the difference.

Receipts have no IBAN, purchase order or due date, and no article numbers.

## Running

```bash
python evals/run.py                         # rules baseline: 100% on the cases it reads
python evals/run.py --extractor claude      # needs ANTHROPIC_API_KEY; costs money
python evals/run.py --extractor openai      # needs OPENAI_API_KEY; costs money
python evals/run.py --extractor openai --only rcp --report
python evals/generate.py                    # after changing cases.py or receipts.py
```

Scoring: 11 header fields, the line count, and six fields per line; numbers are compared by value,
text ignoring case and repeated spaces. A case an extractor cannot read by design (for the rules
baseline, every case marked `"rules": false`) is **skipped**: listed as skipped and left out of the
accuracy. Per case the run records latency, tokens, the cost estimated from
`extractor/app/pricing.py` (null when the model is not in the table) and the extractor's notes; it
prints accuracy per kind and language, the most missed fields, total and average cost, and p50 and
p95 latency. Below `--min-accuracy` (default 0.95) it exits 1.

Results go to `evals/results/<extractor>.json`; `--report` also writes `evals/results/<extractor>.md`,
a short summary to paste into a README. Neither is committed.
