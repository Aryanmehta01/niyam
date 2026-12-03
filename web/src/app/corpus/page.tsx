import type { Metadata } from "next";
import { CorpusPage } from "@/components/corpus/CorpusPage";

export const metadata: Metadata = {
  title: "Corpus",
  description:
    "What Niyam has indexed: the RBI documents in the record, how they split by type, year and department, how they were chunked, and where the record stops.",
};

export default function Page() {
  return <CorpusPage />;
}
