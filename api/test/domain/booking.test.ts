import { describe, expect, it } from 'vitest';
import { proposeBooking } from '../../src/domain/booking.js';
import { dec } from '../../src/domain/decimal.js';
import type { MatchResult } from '../../src/domain/match.js';
import { cleanInvoice, kontor, line, lindner, officeInvoice } from './fixtures.js';

const matched = (accounts: (string | null)[]): MatchResult => ({
  status: 'matched',
  exceptions: [],
  lines: accounts.map((expenseAccount, i) => ({ line: i + 1, poLineNo: i + 1, expenseAccount })),
});

describe('proposeBooking', () => {
  it('books goods to the automatic account 3400 without a tax key', () => {
    const { proposal, exceptions } = proposeBooking(
      cleanInvoice(),
      lindner,
      matched(['3400', '3400', '3400']),
    );
    expect(exceptions).toEqual([]);
    expect(proposal).toEqual({
      creditorAccount: '70001',
      documentNumber: 'RE-2026-1187',
      documentDate: '2026-12-08',
      dueDate: '2027-01-07',
      currency: 'EUR',
      text: 'Baustoffe Lindner GmbH RE-2026-1187',
      lines: [
        {
          expenseAccount: '3400',
          vatRate: '19',
          taxKey: null,
          net: '3778.50',
          vat: '717.92',
          gross: '4496.42',
        },
      ],
      netTotal: '3778.50',
      vatTotal: '717.92',
      grossTotal: '4496.42',
    });
  });

  it('groups lines by account and rate, with key 9 for 19% and key 8 for 7%', () => {
    const { proposal, exceptions } = proposeBooking(
      officeInvoice,
      kontor,
      matched(['4930', '4930', '4940']),
    );
    expect(exceptions).toEqual([]);
    expect(proposal.lines).toEqual([
      {
        expenseAccount: '4930',
        vatRate: '19',
        taxKey: '9',
        net: '455.80',
        vat: '86.60',
        gross: '542.40',
      },
      {
        expenseAccount: '4940',
        vatRate: '7',
        taxKey: '8',
        net: '39.90',
        vat: '2.79',
        gross: '42.69',
      },
    ]);
    expect([proposal.netTotal, proposal.vatTotal, proposal.grossTotal]).toEqual([
      '495.70',
      '89.39',
      '585.09',
    ]);
  });

  it('uses the supplier default account for lines without a PO line', () => {
    const { proposal } = proposeBooking(officeInvoice, kontor, matched([null, null, '4940']));
    expect(proposal.lines.map((l) => l.expenseAccount)).toEqual(['4930', '4940']);
  });

  it('blocks a 7% line on the 19% automatic account', () => {
    const invoice = cleanInvoice({
      lines: [line('ZE-4250', 'Zement CEM II 25 kg', '40', '6.90', '276.00', '7')],
      netTotal: dec('276.00'),
      vatTotal: dec('19.32'),
      grossTotal: dec('295.32'),
    });
    const { exceptions } = proposeBooking(invoice, lindner, matched(['3400']));
    expect(exceptions).toEqual([
      {
        code: 'ACCOUNT_VAT_MISMATCH',
        message:
          'Account 3400 books 19% input tax automatically, but line 1 has 7% VAT. Fix the account on the purchase order or the supplier, then re-match.',
        line: 1,
      },
    ]);
  });

  it('books VAT-free lines without a key', () => {
    const invoice = cleanInvoice({
      lines: [line(null, 'Pfand Paletten', '2', '15.00', '30.00', '0')],
      netTotal: dec('30.00'),
      vatTotal: dec('0'),
      grossTotal: dec('30.00'),
    });
    const { proposal, exceptions } = proposeBooking(invoice, kontor, matched([null]));
    expect(exceptions).toEqual([]);
    expect(proposal.lines[0]).toMatchObject({
      taxKey: null,
      net: '30.00',
      vat: '0.00',
      gross: '30.00',
    });
  });
});
