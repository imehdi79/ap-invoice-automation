/**
 * The file types an invoice may arrive as, recognised by their first bytes (never by the file name
 * or the client's Content-Type, which anyone can set). The extractor sniffs the same way.
 */
export const MEDIA_TYPES = ['application/pdf', 'image/png', 'image/jpeg', 'image/webp'] as const;
export type MediaType = (typeof MEDIA_TYPES)[number];

/** How the accepted types read in a message to a person. */
export const MEDIA_TYPE_NAMES = 'PDF, PNG, JPEG or WebP';

const startsWith = (data: Uint8Array, bytes: readonly number[], offset = 0) =>
  data.length >= offset + bytes.length && bytes.every((b, i) => data[offset + i] === b);

const ascii = (s: string) => [...s].map((c) => c.charCodeAt(0));

/** The media type of `data` from its magic bytes, or null when it is none of the four. */
export function sniffMediaType(data: Uint8Array): MediaType | null {
  if (startsWith(data, ascii('%PDF-'))) return 'application/pdf';
  if (startsWith(data, [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) return 'image/png';
  if (startsWith(data, [0xff, 0xd8, 0xff])) return 'image/jpeg';
  if (startsWith(data, ascii('RIFF')) && startsWith(data, ascii('WEBP'), 8)) return 'image/webp';
  return null;
}
