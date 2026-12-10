import { describe, expect, it } from 'vitest';
import {
  cents,
  dec,
  divRound,
  fmt,
  fmtShort,
  mul,
  percentOf,
  percentage,
} from '../../src/domain/decimal.js';

describe('decimal', () => {
  it('parses decimal strings exactly', () => {
    expect(dec('1234.56')).toBe(1_234_560_000n);
    expect(dec('0.1')).toBe(100_000n);
    expect(dec('-7')).toBe(-7_000_000n);
    expect(dec(' 19 ')).toBe(19_000_000n);
  });

  it('rounds digits beyond the 6th decimal half away from zero', () => {
    expect(dec('0.0000005')).toBe(1n);
    expect(dec('0.0000004')).toBe(0n);
    expect(dec('-0.0000005')).toBe(-1n);
  });

  it('rejects anything that is not a plain decimal', () => {
    for (const bad of ['', '1,5', '1e3', '12.', '.5', 'abc', '1.234,56']) {
      expect(() => dec(bad)).toThrow(RangeError);
    }
  });

  it('rounds half away from zero, also for negatives', () => {
    expect(divRound(5n, 2n)).toBe(3n);
    expect(divRound(-5n, 2n)).toBe(-3n);
    expect(divRound(4n, 3n)).toBe(1n);
    expect(divRound(5n, -3n)).toBe(-2n);
  });

  it('does commercial rounding of VAT to cents', () => {
    // 19% of 562.50 = 106.875 -> 106.88; 19% of 0.05 = 0.0095 -> 0.01
    expect(fmt(cents(percentOf(dec('562.50'), dec('19'))))).toBe('106.88');
    expect(fmt(cents(percentOf(dec('0.05'), dec('19'))))).toBe('0.01');
  });

  it('multiplies quantities by unit prices without floating point error', () => {
    // 0.1 x 3 is 0.30000000000000004 in floating point
    expect(fmt(mul(dec('0.1'), dec('3')))).toBe('0.30');
    expect(fmt(mul(dec('2.5'), dec('24.50')))).toBe('61.25');
  });

  it('formats with fixed or shortest decimals', () => {
    expect(fmt(dec('4.5'))).toBe('4.50');
    expect(fmt(dec('-0.005'))).toBe('-0.01');
    expect(fmt(dec('12'), 0)).toBe('12');
    expect(fmtShort(dec('19'))).toBe('19');
    expect(fmtShort(dec('4.5'), 2)).toBe('4.50');
    expect(fmtShort(dec('0.0125'), 2)).toBe('0.0125');
  });

  it('computes percentages', () => {
    expect(fmt(percentage(dec('5.50'), dec('89.00')), 1)).toBe('6.2');
  });
});
