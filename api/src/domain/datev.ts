import type { BookingProposal } from './booking.js';

/**
 * DATEV-Format (EXTF) Buchungsstapel: the CSV that tax advisors import into DATEV Rechnungswesen.
 *
 * Line 1 is the 31-field header, line 2 the column headings, then one posting per line. The file
 * is ANSI (Windows-1252), semicolon-separated, text in double quotes, decimal comma, no thousands
 * separator, CRLF line ends. This writer fills fields 1 to 14 of each posting; the others may be
 * empty. Field rules follow DATEV document 1003221 and the sample on developer.datev.de.
 */
export interface DatevSettings {
  /** Beraternummer, 1001 to 9999999. */
  consultantNumber: number;
  /** Mandantennummer, 1 to 99999. */
  clientNumber: number;
  /** Month the fiscal year starts in, 1 to 12. */
  fiscalYearStartMonth: number;
  /** Sachkontenlänge: digits of a G/L account (4 for standard SKR03). */
  accountLength: number;
  chart: '03' | '04';
}

export interface DatevBatch {
  settings: DatevSettings;
  /** Posting period, ISO dates, inside one fiscal year. */
  from: string;
  to: string;
  createdAt: Date;
  /** Bezeichnung, up to 30 characters. */
  label: string;
  bookings: readonly BookingProposal[];
}

export interface DatevFile {
  fileName: string;
  /** Windows-1252 bytes. */
  content: Buffer;
  postings: number;
}

export class DatevError extends Error {}

const COLUMNS = [
  'Umsatz (ohne Soll/Haben-Kz)',
  'Soll/Haben-Kennzeichen',
  'WKZ Umsatz',
  'Kurs',
  'Basis-Umsatz',
  'WKZ Basis-Umsatz',
  'Konto',
  'Gegenkonto (ohne BU-Schlüssel)',
  'BU-Schlüssel',
  'Belegdatum',
  'Belegfeld 1',
  'Belegfeld 2',
  'Skonto',
  'Buchungstext',
];

export function buildBuchungsstapel(batch: DatevBatch): DatevFile {
  const { settings, from, to } = batch;
  validateSettings(settings);
  if (from > to) throw new DatevError(`The period starts after it ends (${from} to ${to}).`);
  const fiscalYear = fiscalYearStart(from, settings.fiscalYearStartMonth);
  if (fiscalYearStart(to, settings.fiscalYearStartMonth) !== fiscalYear) {
    throw new DatevError(`${from} to ${to} spans two fiscal years; export each year separately.`);
  }

  const rows: string[] = [];
  for (const booking of batch.bookings) {
    if (booking.currency !== 'EUR') {
      throw new DatevError(
        `Invoice ${booking.documentNumber} is in ${booking.currency}; only EUR is supported.`,
      );
    }
    if (booking.documentDate < from || booking.documentDate > to) {
      throw new DatevError(
        `Invoice ${booking.documentNumber} is dated ${booking.documentDate}, outside ${from} to ${to}.`,
      );
    }
    const document1 = belegfeld1(booking.documentNumber);
    for (const line of booking.lines) {
      if (/^-?0+\.00$/.test(line.gross)) continue; // nothing to post (a free item)
      // S/H refers to the Konto field (the creditor): an invoice credits it, a negative group
      // (a discount booked to its own account) debits it. Umsatz itself is always positive.
      const negative = line.gross.startsWith('-');
      rows.push(
        [
          amount(negative ? line.gross.slice(1) : line.gross),
          text(negative ? 'S' : 'H'),
          text('EUR'),
          '',
          '',
          '',
          account(booking.creditorAccount, settings.accountLength + 1),
          account(line.expenseAccount, settings.accountLength),
          text(line.taxKey ?? ''),
          ddmm(booking.documentDate),
          text(document1),
          text(booking.dueDate ? ddmmyy(booking.dueDate) : ''),
          '',
          text(clean(booking.text).slice(0, 60)),
        ].join(';'),
      );
    }
  }

  const header = [
    text('EXTF'),
    '700',
    '21',
    text('Buchungsstapel'),
    '13',
    timestamp(batch.createdAt),
    '',
    text('RE'),
    text(''),
    text(''),
    String(settings.consultantNumber),
    String(settings.clientNumber),
    compact(fiscalYear),
    String(settings.accountLength),
    compact(from),
    compact(to),
    text(clean(batch.label).slice(0, 30)),
    text(''),
    '1', // Buchungstyp: financial accounting
    '0', // Rechnungslegungszweck: independent of the purpose
    '0', // Festschreibung: leave the batch open for the tax advisor
    text('EUR'),
    '',
    text(''),
    '',
    '',
    text(settings.chart),
    '',
    '',
    text(''),
    text(''),
  ].join(';');

  const lines = [header, COLUMNS.join(';'), ...rows];
  return {
    fileName: `EXTF_Buchungsstapel_${compact(from)}_${compact(to)}.csv`,
    content: encodeWindows1252(`${lines.join('\r\n')}\r\n`),
    postings: rows.length,
  };
}

function validateSettings(s: DatevSettings): void {
  const ok =
    Number.isInteger(s.consultantNumber) &&
    s.consultantNumber >= 1001 &&
    s.consultantNumber <= 9_999_999 &&
    Number.isInteger(s.clientNumber) &&
    s.clientNumber >= 1 &&
    s.clientNumber <= 99_999 &&
    Number.isInteger(s.fiscalYearStartMonth) &&
    s.fiscalYearStartMonth >= 1 &&
    s.fiscalYearStartMonth <= 12 &&
    Number.isInteger(s.accountLength) &&
    s.accountLength >= 4 &&
    s.accountLength <= 8;
  if (!ok)
    throw new DatevError('DATEV consultant number, client number or account settings are invalid.');
}

/** First day of the fiscal year that contains `date` (ISO), as an ISO date. */
export function fiscalYearStart(date: string, startMonth: number): string {
  const year = Number(date.slice(0, 4));
  const month = Number(date.slice(5, 7));
  const startYear = month >= startMonth ? year : year - 1;
  return `${startYear}-${String(startMonth).padStart(2, '0')}-01`;
}

/**
 * Belegfeld 1 allows letters, digits and $ & % * + - / only, up to 36 characters. Other characters
 * (spaces, dots, umlauts) become "-", so "RE 2026.0142" is written as "RE-2026-0142".
 */
export function belegfeld1(documentNumber: string): string {
  const value = documentNumber
    .replace(/[^A-Za-z0-9$&%*+\-/]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 36);
  if (!value) throw new DatevError(`Invoice number "${documentNumber}" has no usable characters.`);
  return value;
}

const amount = (decimal: string): string => {
  if (!/^\d+\.\d{2}$/.test(decimal)) {
    throw new DatevError(`Amount ${decimal} is not an amount with two decimals.`);
  }
  return decimal.replace('.', ',');
};

const account = (value: string, maxDigits: number): string => {
  if (!/^\d+$/.test(value) || value.length > maxDigits) {
    throw new DatevError(`Account ${value} does not fit the account length.`);
  }
  return value;
};

const text = (value: string): string => `"${value.replace(/"/g, '""')}"`;
const clean = (value: string): string => value.replace(/[\r\n\t]+/g, ' ').trim();
const compact = (iso: string): string => iso.replace(/-/g, '');
const ddmm = (iso: string): string => `${iso.slice(8, 10)}${iso.slice(5, 7)}`;
const ddmmyy = (iso: string): string => `${iso.slice(8, 10)}${iso.slice(5, 7)}${iso.slice(2, 4)}`;

/** YYYYMMDDHHMMSSFFF in UTC. */
function timestamp(d: Date): string {
  const pad = (n: number, w = 2) => String(n).padStart(w, '0');
  return (
    `${d.getUTCFullYear()}${pad(d.getUTCMonth() + 1)}${pad(d.getUTCDate())}` +
    `${pad(d.getUTCHours())}${pad(d.getUTCMinutes())}${pad(d.getUTCSeconds())}${pad(d.getUTCMilliseconds(), 3)}`
  );
}

/** Windows-1252 code points 0x80 to 0x9F that differ from Latin-1. */
const CP1252_EXTRA: Readonly<Record<string, number>> = {
  '€': 0x80,
  '‚': 0x82,
  ƒ: 0x83,
  '„': 0x84,
  '…': 0x85,
  '†': 0x86,
  '‡': 0x87,
  ˆ: 0x88,
  '‰': 0x89,
  Š: 0x8a,
  '‹': 0x8b,
  Œ: 0x8c,
  Ž: 0x8e,
  '‘': 0x91,
  '’': 0x92,
  '“': 0x93,
  '”': 0x94,
  '•': 0x95,
  '–': 0x96,
  '—': 0x97,
  '˜': 0x98,
  '™': 0x99,
  š: 0x9a,
  '›': 0x9b,
  œ: 0x9c,
  ž: 0x9e,
  Ÿ: 0x9f,
};

/** Encode to Windows-1252. Characters it cannot represent become "?". */
export function encodeWindows1252(value: string): Buffer {
  const bytes: number[] = [];
  for (const ch of value) {
    const code = ch.codePointAt(0) ?? 0x3f;
    const extra = CP1252_EXTRA[ch];
    if (extra !== undefined) bytes.push(extra);
    else if (code < 0x80 || (code >= 0xa0 && code <= 0xff)) bytes.push(code);
    else bytes.push(0x3f);
  }
  return Buffer.from(bytes);
}
