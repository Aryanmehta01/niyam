import type { SVGProps } from "react";

/** The handful of glyphs the product needs, drawn on a 12 unit grid with a hairline stroke. No icon set. */
const PATHS = {
  arrow: "M1 6h10M7 2l4 4-4 4",
  out: "M3 9l6-6M4 3h5v5",
  up: "M6 2.5l4 6.5H2z",
  down: "M6 9.5l4-6.5H2z",
  check: "M2 6.5l2.8 2.8L10 3.5",
  cross: "M2.5 2.5l7 7M9.5 2.5l-7 7",
  dash: "M2.5 6h7",
  pin: "M6 1v6M3 4h6M6 7v4",
  caret: "M3 4.5l3 3 3-3",
  enter: "M10 2v5H3M5.5 4.5L3 7l2.5 2.5",
} as const;

export type GlyphName = keyof typeof PATHS;

const FILLED: ReadonlySet<GlyphName> = new Set(["up", "down"]);

export function Glyph({ name, size = 12, ...rest }: { name: GlyphName; size?: number } & SVGProps<SVGSVGElement>) {
  const filled = FILLED.has(name);
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 12 12"
      fill={filled ? "currentColor" : "none"}
      stroke={filled ? "none" : "currentColor"}
      strokeWidth={1.1}
      strokeLinecap="square"
      strokeLinejoin="miter"
      aria-hidden
      focusable="false"
      {...rest}
    >
      <path d={PATHS[name]} />
    </svg>
  );
}
