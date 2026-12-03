import type { NextConfig } from "next";

// Build output directory. Overridable because this repo may live in an iCloud-synced folder, where a
// `*.nosync` name keeps the sync daemon away from build files (set NIYAM_DIST_DIR in .env.local).
const distDir = process.env.NIYAM_DIST_DIR || ".next";

const config: NextConfig = {
  distDir,
  output: "standalone",
  reactStrictMode: true,
  poweredByHeader: false,
  turbopack: { root: __dirname },
  devIndicators: false,
  // Next writes an AGENTS.md into the project on `next dev` unless told not to.
  agentRules: false,
  experimental: { agentUpgrade: false },
};

export default config;
