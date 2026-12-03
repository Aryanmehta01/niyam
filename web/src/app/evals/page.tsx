import type { Metadata } from "next";
import { Suspense } from "react";
import { EvalsPage } from "@/components/evals/EvalsPage";

export const metadata: Metadata = {
  title: "Evals",
  description:
    "The evaluation run behind Niyam: retrieval metrics for each configuration with bootstrap intervals, paired comparisons, a per-question matrix of where the gold passage ranked, abstention and latency.",
};

export default function Page() {
  // The selected run and the open question live in the URL, which only exists in the browser.
  return (
    <Suspense fallback={<div className="onNight" style={{ minHeight: "100dvh", background: "var(--night)" }} />}>
      <EvalsPage />
    </Suspense>
  );
}
