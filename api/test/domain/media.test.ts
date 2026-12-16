import { describe, expect, it } from 'vitest';
import { sniffMediaType } from '../../src/domain/media.js';

const bytes = (...b: number[]) => Uint8Array.from(b);
const text = (s: string) => new TextEncoder().encode(s);

describe('sniffMediaType', () => {
  it.each([
    ['a PDF', text('%PDF-1.7\n...'), 'application/pdf'],
    ['a PNG', bytes(0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0), 'image/png'],
    ['a JPEG', bytes(0xff, 0xd8, 0xff, 0xe0, 0, 0x10), 'image/jpeg'],
    ['a WebP', text('RIFF\x24\x00\x00\x00WEBPVP8 '), 'image/webp'],
  ])('recognises %s by its first bytes', (_, data, type) => {
    expect(sniffMediaType(data)).toBe(type);
  });

  it.each([
    ['plain text', text('hello')],
    ['an empty file', bytes()],
    ['a PNG cut short', bytes(0x89, 0x50, 0x4e, 0x47)],
    ['a RIFF file that is not WebP (WAV)', text('RIFF\x24\x00\x00\x00WAVEfmt ')],
    ['a GIF', text('GIF89a')],
    ['"PDF" without the dash', text('%PDF1.7')],
  ])('refuses %s', (_, data) => {
    expect(sniffMediaType(data)).toBeNull();
  });
});
