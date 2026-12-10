import { cents, fmt, fmtShort, percentOf, type Micro } from './decimal.js';
import type { Invoice } from './invoice.js';
import type { MatchException, MatchResult, Supplier } from './match.js';

/** The parts of a German chart of accounts (Kontenrahmen) that the booking proposal needs. */
export interface Chart {
  name: 'SKR03' | 'SKR04';
  /** DATEV tax keys (BU-Schlüssel) for deductible input tax, by VAT rate in percent. */
  inputTaxKeys: Readonly<Record<string, string>>;
  /**
   * Automatic accounts (AV-Konten): DATEV derives the input tax from the account itself, so a
   * booking to them carries no tax key. Account number to the VAT rate it implies.
   */
  automaticAccounts: Readonly<Record<string, string>>;
}

/** SKR03 defaults: key 9 = 19% input tax, key 8 = 7%; 3400/3300 = goods received at 19%/7%. */
export const SKR03: Chart = {
  name: 'SKR03',
  inputTaxKeys: { '19': '9', '7': '8' },
  automaticAccounts: { '3400': '19', '3300': '7' },
};

export interface BookingLine {
  expenseAccount: string;
  vatRate: string;
  /** null when the account is automatic or the line carries no VAT. */
  taxKey: string | null;
  net: string;
  vat: string;
  gross: string;
}

/** One supplier invoice as it will be booked: expense accounts debited, the creditor credited. */
export interface BookingProposal {
  creditorAccount: string;
  documentNumber: string;
  documentDate: string;
  dueDate: string | null;
  currency: string;
  text: string;
  lines: BookingLine[];
  netTotal: string;
  vatTotal: string;
  grossTotal: string;
}

/**
 * Group the invoice lines by expense account and VAT rate and work out the tax key for each group.
 * Account mismatches come back as ACCOUNT_VAT_MISMATCH exceptions, which block approval.
 */
export function proposeBooking(
  invoice: Invoice,
  supplier: Supplier,
  match: MatchResult,
  chart: Chart = SKR03,
): { proposal: BookingProposal; exceptions: MatchException[] } {
  const exceptions: MatchException[] = [];
  const groups = new Map<string, { account: string; rate: Micro; net: Micro; firstLine: number }>();

  invoice.lines.forEach((line, i) => {
    const account = match.lines[i]?.expenseAccount ?? supplier.defaultExpenseAccount;
    const key = `${account}|${line.vatRate}`;
    const group = groups.get(key);
    if (group) group.net += line.netAmount;
    else groups.set(key, { account, rate: line.vatRate, net: line.netAmount, firstLine: i + 1 });
  });

  let netTotal = 0n;
  let vatTotal = 0n;
  const lines = [...groups.values()].map(({ account, rate, net, firstLine }): BookingLine => {
    const vat = cents(percentOf(net, rate));
    netTotal += net;
    vatTotal += vat;
    const rateText = fmtShort(rate);
    const automaticRate = chart.automaticAccounts[account];
    let taxKey: string | null = null;
    if (automaticRate !== undefined) {
      if (automaticRate !== rateText) {
        exceptions.push({
          code: 'ACCOUNT_VAT_MISMATCH',
          message: `Account ${account} books ${automaticRate}% input tax automatically, but line ${firstLine} has ${rateText}% VAT. Fix the account on the purchase order or the supplier, then re-match.`,
          line: firstLine,
        });
      }
    } else if (rate !== 0n) {
      taxKey = chart.inputTaxKeys[rateText] ?? null;
      if (taxKey === null) {
        exceptions.push({
          code: 'ACCOUNT_VAT_MISMATCH',
          message: `${chart.name} has no input tax key for ${rateText}% VAT (line ${firstLine}).`,
          line: firstLine,
        });
      }
    }
    return {
      expenseAccount: account,
      vatRate: rateText,
      taxKey,
      net: fmt(net),
      vat: fmt(vat),
      gross: fmt(net + vat),
    };
  });

  return {
    proposal: {
      creditorAccount: supplier.creditorAccount,
      documentNumber: invoice.number,
      documentDate: invoice.date,
      dueDate: invoice.dueDate,
      currency: invoice.currency,
      text: `${supplier.name} ${invoice.number}`,
      lines,
      netTotal: fmt(netTotal),
      vatTotal: fmt(vatTotal),
      grossTotal: fmt(netTotal + vatTotal),
    },
    exceptions,
  };
}
