# Evals

Twelve sample invoices in three layouts, each with the extraction it should produce.

| Layout       | Looks like                                                              | Cases          |
| ------------ | ----------------------------------------------------------------------- | -------------- |
| `de-classic` | German, numbered positions, labels left of the values, `1.234,56 €`     | 01, 02, 03, 08, 09, 12 |
| `de-compact` | German, units after quantities, one VAT line per rate, `USt-ID DE 123 …` | 04, 05, 11     |
| `en-modern`  | English, description before the article number, three date styles      | 06, 07, 10     |

They cover two VAT rates on one invoice, fractional quantities, a four-decimal unit price,
thousands separators, lines without article numbers, and invoices with and without a purchase
order. The suppliers and orders match the API's demo seed, so `pnpm demo` uploads the same files.

```bash
python evals/run.py                         # rules baseline
python evals/run.py --extractor claude      # needs ANTHROPIC_API_KEY; costs money
python evals/generate.py                    # after changing cases.py
```

Scoring: 11 header fields, the line count, and six fields per line; numbers are compared by value,
text ignoring case and repeated spaces. Results are written to `evals/results/` (not committed).
