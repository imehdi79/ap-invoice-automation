import { describe, expect, it } from 'vitest';
import { proposeBooking, type BookingProposal } from '../../src/domain/booking.js';
import {
  belegfeld1,
  buildBuchungsstapel,
  DatevError,
  encodeWindows1252,
  fiscalYearStart,
  type DatevBatch,
} from '../../src/domain/datev.js';
import type { MatchResult } from '../../src/domain/match.js';
import { cleanInvoice, kontor, lindner, officeInvoice } from './fixtures.js';

const settings = {
  consultantNumber: 29098,
  clientNumber: 55003,
  fiscalYearStartMonth: 1,
  accountLength: 4,
  chart: '03' as const,
};

const matched = (accounts: string[]): MatchResult => ({
  status: 'matched',
  exceptions: [],
  lines: accounts.map((expenseAccount, i) => ({ line: i + 1, poLineNo: i + 1, expenseAccount })),
});

const goods = proposeBooking(cleanInvoice(), lindner, matched(['3400', '3400', '3400'])).proposal;
const office = proposeBooking(officeInvoice, kontor, matched(['4930', '4930', '4940'])).proposal;

function batch(bookings: BookingProposal[], overrides: Partial<DatevBatch> = {}): DatevBatch {
  return {
    settings,
    from: '2026-12-01',
    to: '2026-12-31',
    createdAt: new Date(Date.UTC(2026, 11, 10, 14, 4, 40, 439)),
    label: 'Eingangsrechnungen 12/2026',
    bookings,
    ...overrides,
  };
}

const lines = (content: Buffer) => content.toString('latin1').split('\r\n');

describe('buildBuchungsstapel', () => {
  it('writes the 31-field EXTF header and the column headings', () => {
    const file = buildBuchungsstapel(batch([goods]));
    const [header, columns] = lines(file.content);
    expect(header).toBe(
      '"EXTF";700;21;"Buchungsstapel";13;20261210140440439;;"RE";"";"";29098;55003;20260101;4;20261201;20261231;"Eingangsrechnungen 12/2026";"";1;0;0;"EUR";;"";;;"03";;;"";""',
    );
    expect(header?.split(';')).toHaveLength(31);
    expect(columns).toBe(
      'Umsatz (ohne Soll/Haben-Kz);Soll/Haben-Kennzeichen;WKZ Umsatz;Kurs;Basis-Umsatz;WKZ Basis-Umsatz;Konto;Gegenkonto (ohne BU-Schlüssel);BU-Schlüssel;Belegdatum;Belegfeld 1;Belegfeld 2;Skonto;Buchungstext',
    );
    expect(file.fileName).toBe('EXTF_Buchungsstapel_20261201_20261231.csv');
  });

  it('writes one posting per booking line, crediting the creditor', () => {
    const file = buildBuchungsstapel(batch([goods, office]));
    expect(file.postings).toBe(3);
    expect(lines(file.content).slice(2)).toEqual([
      '4496,42;"H";"EUR";;;;70001;3400;"";0812;"RE-2026-1187";"070127";;"Baustoffe Lindner GmbH RE-2026-1187"',
      '542,40;"H";"EUR";;;;70002;4930;"9";0812;"RE-2026-0412";"070127";;"Kontor Bürobedarf GmbH RE 2026.0412"',
      '42,69;"H";"EUR";;;;70002;4940;"8";0812;"RE-2026-0412";"070127";;"Kontor Bürobedarf GmbH RE 2026.0412"',
      '',
    ]);
  });

  it('is Windows-1252 with CRLF line ends', () => {
    const { content } = buildBuchungsstapel(batch([office]));
    expect(content.includes(Buffer.from('B\xfcrobedarf', 'latin1'))).toBe(true);
    expect(content.includes(Buffer.from('Bürobedarf', 'utf8'))).toBe(false);
    expect(content.toString('latin1').endsWith('\r\n')).toBe(true);
    expect(content.toString('latin1').replace(/\r\n/g, '')).not.toContain('\n');
  });

  it('quotes text, doubles inner quotes and cuts the posting text at 60 characters', () => {
    const quoted = {
      ...goods,
      text: 'Lindner "Bau" GmbH, Lieferung Baustelle Augsburg Nord, Abschnitt 4 und 5',
    };
    const row = lines(buildBuchungsstapel(batch([quoted])).content)[2] ?? '';
    const text = row.split(';').slice(13).join(';');
    expect(text).toBe('"Lindner ""Bau"" GmbH, Lieferung Baustelle Augsburg Nord, Absch"');
  });

  it('skips zero groups and debits the creditor for a negative group', () => {
    const withDiscount: BookingProposal = {
      ...goods,
      lines: [
        ...goods.lines,
        {
          expenseAccount: '3736',
          vatRate: '19',
          taxKey: '9',
          net: '-50.00',
          vat: '-9.50',
          gross: '-59.50',
        },
        {
          expenseAccount: '4930',
          vatRate: '19',
          taxKey: '9',
          net: '0.00',
          vat: '0.00',
          gross: '0.00',
        },
      ],
    };
    const rows = lines(buildBuchungsstapel(batch([withDiscount])).content).slice(2, -1);
    expect(rows).toHaveLength(2);
    expect(rows[1]?.startsWith('59,50;"S";"EUR";;;;70001;3736;"9";')).toBe(true);
  });

  it('refuses periods across fiscal years, dates outside the period and other currencies', () => {
    expect(() => buildBuchungsstapel(batch([goods], { to: '2027-01-31' }))).toThrow(DatevError);
    expect(() =>
      buildBuchungsstapel(
        batch([goods], {
          settings: { ...settings, fiscalYearStartMonth: 7 },
          to: '2027-01-31',
        }),
      ),
    ).not.toThrow();
    expect(() => buildBuchungsstapel(batch([goods], { from: '2026-12-09' }))).toThrow(
      'outside 2026-12-09 to 2026-12-31',
    );
    expect(() => buildBuchungsstapel(batch([{ ...goods, currency: 'CHF' }]))).toThrow(
      'only EUR is supported',
    );
    expect(() =>
      buildBuchungsstapel(batch([goods], { settings: { ...settings, consultantNumber: 12 } })),
    ).toThrow(DatevError);
  });
});

describe('belegfeld1', () => {
  it('keeps only the characters DATEV allows in Belegfeld 1', () => {
    expect(belegfeld1('RE 2026.0412')).toBe('RE-2026-0412');
    expect(belegfeld1('Ä-17/2026')).toBe('17/2026');
    expect(belegfeld1('INV#000123')).toBe('INV-000123');
    expect(belegfeld1('X'.repeat(50))).toHaveLength(36);
    expect(() => belegfeld1('...')).toThrow(DatevError);
  });
});

describe('fiscalYearStart', () => {
  it('finds the first day of the fiscal year a date falls in', () => {
    expect(fiscalYearStart('2026-12-08', 1)).toBe('2026-01-01');
    expect(fiscalYearStart('2027-03-15', 7)).toBe('2026-07-01');
    expect(fiscalYearStart('2026-07-01', 7)).toBe('2026-07-01');
  });
});

describe('encodeWindows1252', () => {
  it('maps the euro sign and German quotes, and replaces what it cannot encode', () => {
    expect([...encodeWindows1252('€ü„ł')]).toEqual([0x80, 0xfc, 0x84, 0x3f]);
  });
});
