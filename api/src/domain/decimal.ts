/**
 * Exact decimal arithmetic on bigint micro-units (value x 10^6).
 *
 * Money never goes through floating point. Amounts, quantities, unit prices and VAT rates arrive
 * as decimal strings ("1234.56", "19") and are parsed into micro-units. Rounding is half away from
 * zero, the commercial rounding German invoices and DATEV use.
 */
export type Micro = bigint;

const SCALE = 6;
export const ONE: Micro = 10n ** BigInt(SCALE);

/** Decimal string to micro-units. Digits beyond the 6th decimal round half away from zero. */
export function dec(value: string): Micro {
  const m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value.trim());
  if (!m) throw new RangeError(`not a decimal string: "${value}"`);
  const frac = m[3] ?? '';
  let units = BigInt((m[2] ?? '0') + frac.slice(0, SCALE).padEnd(SCALE, '0'));
  if (/^[5-9]/.test(frac.slice(SCALE))) units += 1n;
  return m[1] === '-' ? -units : units;
}

/** n / d rounded half away from zero. */
export function divRound(n: bigint, d: bigint): bigint {
  if (d === 0n) throw new RangeError('division by zero');
  const negative = n < 0n !== d < 0n;
  const an = n < 0n ? -n : n;
  const ad = d < 0n ? -d : d;
  const q = (2n * an + ad) / (2n * ad);
  return negative ? -q : q;
}

export const mul = (a: Micro, b: Micro): Micro => divRound(a * b, ONE);

export const abs = (a: Micro): Micro => (a < 0n ? -a : a);

export const sum = (values: readonly Micro[]): Micro => values.reduce((acc, v) => acc + v, 0n);

/** Round to `places` decimals (0 to 6). */
export function round(a: Micro, places: number): Micro {
  const step = 10n ** BigInt(SCALE - places);
  return divRound(a, step) * step;
}

/** Round to whole cents. */
export const cents = (a: Micro): Micro => round(a, 2);

/** `rate` percent of `amount`, unrounded: percentOf(100, 19) = 19. */
export const percentOf = (amount: Micro, rate: Micro): Micro => divRound(amount * rate, ONE * 100n);

/** How many percent `part` is of `whole`: percentage(6, 120) = 5. */
export const percentage = (part: Micro, whole: Micro): Micro => divRound(part * ONE * 100n, whole);

/** Fixed-point string with exactly `places` decimals: fmt(dec("4.5")) = "4.50". */
export function fmt(a: Micro, places = 2): string {
  const r = round(a, places);
  const negative = r < 0n;
  const digits = (negative ? -r : r).toString().padStart(SCALE + 1, '0');
  const int = digits.slice(0, -SCALE);
  const frac = digits.slice(digits.length - SCALE, digits.length - SCALE + places);
  return `${negative ? '-' : ''}${int}${places > 0 ? `.${frac}` : ''}`;
}

/** Shortest readable form with at least `minPlaces` decimals: "12", "4.50", "0.0125". */
export function fmtShort(a: Micro, minPlaces = 0): string {
  const full = fmt(a, SCALE);
  const [int, frac = ''] = full.split('.');
  const trimmed = frac.replace(/0+$/, '').padEnd(minPlaces, '0');
  return trimmed ? `${int}.${trimmed}` : (int ?? '0');
}
