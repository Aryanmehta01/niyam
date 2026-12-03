import type { Metadata } from "next";
import { Suspense } from "react";
import { Workspace } from "@/components/ask/Workspace";

export const metadata: Metadata = {
  title: "Ask",
  description: "Ask a question about RBI regulations and watch the retrieval pipeline find, rank and cite the passages.",
};

export default function AskPage() {
  // The workspace reads the question and configuration from the URL, which only exists in the browser.
  return (
    <Suspense fallback={<div className="wrap" style={{ minHeight: "70vh" }} />}>
      <Workspace />
    </Suspense>
  );
}
