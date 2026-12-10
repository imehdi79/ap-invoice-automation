import { describe, expect, it } from 'vitest';
import { dec } from '../../src/domain/decimal.js';
import { BLOCKING, findPoLine, similarity, threeWayMatch } from '../../src/domain/match.js';
import { cleanInvoice, context, line, lindner, po0101 } from './fixtures.js';

const codes = (result: ReturnType<typeof threeWayMatch>) => result.exceptions.map((e) => e.code);

describe('threeWayMatch', () => {
  it('matches an invoice that bills exactly what was ordered and received', () => {
    const result = threeWayMatch(cleanInvoice(), context());
    expect(result.status).toBe('matched');
    expect(result.exceptions).toEqual([]);
    expect(result.lines).toEqual([
      { line: 1, poLineNo: 1, expenseAccount: '3400' },
      { line: 2, poLineNo: 2, expenseAccount: '3400' },
      { line: 3, poLineNo: 3, expenseAccount: '3400' },
    ]);
  });

  it('accepts a price increase inside the tolerance and any price decrease', () => {
    // 6.90 -> 7.00 is +1.4%; 24.50 -> 23.90 is cheaper
    const invoice = cleanInvoice({
      lines: [
        line('ZE-4250', 'Zement CEM II 25 kg', '40', '7.00', '280.00'),
        line('FL-6060', 'Feinsteinzeug 60x60 grau', '120', '23.90', '2868.00'),
      ],
      netTotal: dec('3148.00'),
      vatTotal: dec('598.12'),
      grossTotal: dec('3746.12'),
    });
    expect(threeWayMatch(invoice, context()).status).toBe('matched');
  });

  it('flags a unit price above the tolerance, with both prices in the message', () => {
    const invoice = cleanInvoice({
      lines: [line('KL-0025', 'Fliesenkleber flexibel 25 kg', '30', '19.90', '597.00')],
      netTotal: dec('597.00'),
      vatTotal: dec('113.43'),
      grossTotal: dec('710.43'),
    });
    const result = threeWayMatch(invoice, context());
    expect(result.exceptions).toEqual([
      {
        code: 'PRICE_VARIANCE',
        message: 'Line 1: unit price 19.90 is 6.1% above the order price 18.75 (tolerance 2%).',
        line: 1,
      },
    ]);
  });

  it('flags billed quantities that have not been received yet', () => {
    const result = threeWayMatch(
      cleanInvoice(),
      context({
        received: new Map([
          [1, dec('40')],
          [2, dec('80')],
          [3, dec('30')],
        ]),
      }),
    );
    expect(result.status).toBe('exceptions');
    expect(result.exceptions).toEqual([
      {
        code: 'QUANTITY_NOT_RECEIVED',
        message: 'PO line 2 (Feinsteinzeug 60x60 grau): 120 billed, 80 received.',
        line: 2,
      },
    ]);
  });

  it('counts quantities already billed on other invoices against the receipts', () => {
    const result = threeWayMatch(cleanInvoice(), context({ invoiced: new Map([[1, dec('10')]]) }));
    expect(result.exceptions[0]?.message).toBe(
      'PO line 1 (Zement CEM II 25 kg): 40 billed, 40 received, 10 already invoiced.',
    );
  });

  it('adds up several invoice lines that bill the same PO line', () => {
    const invoice = cleanInvoice({
      lines: [
        line('ZE-4250', 'Zement CEM II 25 kg', '25', '6.90', '172.50'),
        line('ZE-4250', 'Zement CEM II 25 kg (Nachlieferung)', '20', '6.90', '138.00'),
      ],
      netTotal: dec('310.50'),
      vatTotal: dec('59.00'),
      grossTotal: dec('369.50'),
    });
    const result = threeWayMatch(invoice, context());
    expect(codes(result)).toEqual(['QUANTITY_NOT_RECEIVED']);
    expect(result.exceptions[0]?.message).toContain('45 billed, 40 received');
  });

  it('flags a VAT rate that differs from the order', () => {
    const invoice = cleanInvoice({
      lines: [line('ZE-4250', 'Zement CEM II 25 kg', '40', '6.90', '276.00', '7')],
      netTotal: dec('276.00'),
      vatTotal: dec('19.32'),
      grossTotal: dec('295.32'),
    });
    expect(threeWayMatch(invoice, context()).exceptions).toEqual([
      {
        code: 'VAT_RATE_MISMATCH',
        message: 'Line 1: VAT 7%, the purchase order has 19%.',
        line: 1,
      },
    ]);
  });

  it('flags lines that are not on the purchase order', () => {
    const invoice = cleanInvoice({
      lines: [line(null, 'Anfahrtspauschale', '1', '45.00', '45.00')],
      netTotal: dec('45.00'),
      vatTotal: dec('8.55'),
      grossTotal: dec('53.55'),
    });
    const result = threeWayMatch(invoice, context());
    expect(codes(result)).toEqual(['LINE_NOT_ON_PO']);
    expect(result.lines[0]).toEqual({ line: 1, poLineNo: null, expenseAccount: '3400' });
  });

  describe('totals', () => {
    it('flags a line whose amount is not quantity times price', () => {
      const invoice = cleanInvoice();
      invoice.lines[0] = line('ZE-4250', 'Zement CEM II 25 kg', '40', '6.90', '267.00');
      const result = threeWayMatch(invoice, context());
      expect(result.exceptions[0]).toEqual({
        code: 'TOTALS_MISMATCH',
        message: 'Line 1: 40 x 6.90 is 276.00, the invoice says 267.00.',
        line: 1,
      });
    });

    it('flags VAT and gross totals that do not add up', () => {
      const result = threeWayMatch(
        cleanInvoice({ vatTotal: dec('700.00'), grossTotal: dec('4500.00') }),
        context(),
      );
      expect(result.exceptions.map((e) => e.message)).toEqual([
        'VAT on these lines is 717.92, the invoice says 700.00.',
        'Net 3778.50 plus VAT 700.00 is 4478.50, the invoice says 4500.00.',
      ]);
    });

    it('allows a cent or two of rounding when VAT was rounded per line', () => {
      expect(
        threeWayMatch(
          cleanInvoice({ vatTotal: dec('717.93'), grossTotal: dec('4496.43') }),
          context(),
        ).status,
      ).toBe('matched');
    });
  });

  describe('purchase order and supplier', () => {
    it('books invoices without a purchase order to the supplier default account', () => {
      const result = threeWayMatch(cleanInvoice({ poNumber: null }), context({ po: null }));
      expect(codes(result)).toEqual(['NO_PO_REFERENCE']);
      expect(result.lines.every((l) => l.expenseAccount === lindner.defaultExpenseAccount)).toBe(
        true,
      );
    });

    it('reports a purchase order number that is not on file', () => {
      const result = threeWayMatch(
        cleanInvoice({ poNumber: 'PO-2026-9999' }),
        context({ po: null }),
      );
      expect(result.exceptions).toEqual([
        {
          code: 'PO_NOT_FOUND',
          message: 'Purchase order PO-2026-9999 is not on file.',
          line: null,
        },
      ]);
    });

    it('blocks an unknown supplier, a duplicate, and a PO from another supplier', () => {
      const result = threeWayMatch(
        cleanInvoice(),
        context({
          supplier: null,
          duplicateOf: 'inv-42',
          po: { ...po0101, supplierId: 'sup-other' },
        }),
      );
      expect(codes(result)).toEqual(['SUPPLIER_UNKNOWN', 'DUPLICATE_INVOICE']);
      expect(codes(result).every((c) => BLOCKING.has(c))).toBe(true);

      const otherSupplier = threeWayMatch(
        cleanInvoice(),
        context({ po: { ...po0101, supplierId: 'sup-other' } }),
      );
      expect(codes(otherSupplier)).toEqual(['PO_SUPPLIER_MISMATCH']);
    });

    it('blocks a currency that differs from the order', () => {
      const result = threeWayMatch(cleanInvoice({ currency: 'CHF' }), context());
      expect(codes(result)).toEqual(['CURRENCY_MISMATCH']);
    });

    it('turns extraction warnings into exceptions a person has to look at', () => {
      const result = threeWayMatch(
        cleanInvoice(),
        context({ extractionWarnings: ['IBAN checksum is invalid.'] }),
      );
      expect(result.exceptions).toEqual([
        { code: 'EXTRACTION_WARNING', message: 'IBAN checksum is invalid.', line: null },
      ]);
    });
  });
});

describe('findPoLine', () => {
  it('matches article numbers regardless of spaces, dashes and case', () => {
    expect(findPoLine(line('fl 6060', 'Fliesen', '1', '1', '1'), po0101)?.lineNo).toBe(2);
  });

  it('falls back to the description when there is no article number', () => {
    const l = line(null, 'Feinsteinzeug Fliese 60x60 grau, matt', '1', '1', '1');
    expect(findPoLine(l, po0101)?.lineNo).toBe(2);
  });

  it('does not guess when descriptions share too few words', () => {
    expect(findPoLine(line(null, 'Zement Transport', '1', '1', '1'), po0101)).toBeNull();
  });
});

describe('similarity', () => {
  it('is word overlap, ignoring case and punctuation', () => {
    expect(similarity('Zement CEM II', 'zement, cem ii')).toBe(1);
    expect(similarity('a b', 'c d')).toBe(0);
  });
});
