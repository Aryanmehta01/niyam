import type { Metadata, Viewport } from "next";
import { IBM_Plex_Mono, Schibsted_Grotesk, Source_Serif_4, Tiro_Devanagari_Hindi } from "next/font/google";
import type { ReactNode } from "react";
import { Footer } from "@/components/shell/Footer";
import { Header } from "@/components/shell/Header";
import { SampleBanner } from "@/components/shell/SampleBanner";
import { ApiProvider } from "@/lib/api/context";
import "./globals.css";

const ui = Schibsted_Grotesk({ subsets: ["latin"], variable: "--font-ui", display: "swap" });
const read = Source_Serif_4({ subsets: ["latin"], style: ["normal", "italic"], axes: ["opsz"], variable: "--font-read", display: "swap" });
const mono = IBM_Plex_Mono({ subsets: ["latin"], weight: ["400", "500"], variable: "--font-mono", display: "swap" });
const deva = Tiro_Devanagari_Hindi({ subsets: ["devanagari"], weight: "400", variable: "--font-deva", display: "swap" });

export const metadata: Metadata = {
  title: { default: "Niyam: RBI regulations, answered with verified citations", template: "%s · Niyam" },
  description:
    "Niyam answers questions about Reserve Bank of India regulations with citations that are checked against the source, refuses when the record does not support an answer, and publishes its own evaluation.",
  applicationName: "Niyam",
};

export const viewport: Viewport = {
  themeColor: "#F3F1EA",
  width: "device-width",
  initialScale: 1,
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className={`${ui.variable} ${read.variable} ${mono.variable} ${deva.variable}`}>
      <body>
        <a href="#main" className="skip">
          Skip to content
        </a>
        <ApiProvider>
          <Header />
          <SampleBanner />
          <main id="main">{children}</main>
          <Footer />
        </ApiProvider>
      </body>
    </html>
  );
}
