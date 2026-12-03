/** FNV-1a, 32 bit. Stable across platforms, which is all a serial number needs. */
export function fnv1a(text: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}

/** Small seeded PRNG (mulberry32): the same seed always draws the same rosette. */
export function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function seedOf(text: string): number {
  return fnv1a(text.trim().toLowerCase().replace(/\s+/g, " "));
}

const LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ";

/** A banknote-style serial for a question: prefix letters, then six digits. Derived, not stored. */
export function serialOf(text: string): string {
  const h = seedOf(text);
  const a = LETTERS[h % LETTERS.length];
  const b = LETTERS[(h >>> 5) % LETTERS.length];
  const n = String((h >>> 10) % 1_000_000).padStart(6, "0");
  return `${(h >>> 28) % 10}${a}${b} ${n}`;
}
