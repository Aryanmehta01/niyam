import type { Metadata } from "next";
import { HowPage } from "@/components/how/HowPage";

export const metadata: Metadata = {
  title: "How it works",
  description:
    "The architecture of Niyam: heading-aware chunking, BM25 and dense retrieval fused by reciprocal rank, a cross-encoder reranker, one grounded prompt, server-side verification of every quote, and what the system gets wrong.",
};

export default function Page() {
  return <HowPage />;
}
