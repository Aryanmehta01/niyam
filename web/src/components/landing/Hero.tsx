"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useDeferredValue, useState } from "react";
import { QuestionBar } from "@/components/ask/QuestionBar";
import { Guilloche } from "@/components/guilloche/Guilloche";
import { useApi, useResource } from "@/lib/api/context";
import { date, int } from "@/lib/format";
import { seedOf, serialOf } from "@/lib/hash";
import styles from "./Hero.module.css";

const EXAMPLES = [
  "What is the minimum tenor of a term deposit?",
  "How often must a bank update KYC for a high-risk customer?",
  "What is the cooling-off period for a digital loan?",
];

export function Hero() {
  const router = useRouter();
  const { connection, health } = useApi();
  const [text, setText] = useState("");
  const [leaving, setLeaving] = useState(false);
  // The rosette is seeded from what is typed: every question draws its own figure.
  const seedText = useDeferredValue(text.trim()) || "niyam";
  const recorded = useResource((api, signal) => api.recordedQuestions(signal));
  const suggestions = connection === "sample" ? (recorded.data ?? []).map((r) => r.question) : connection === "live" ? EXAMPLES : [];

  const ask = (q: string) => {
    setLeaving(true);
    router.push(`/ask?q=${encodeURIComponent(q)}`);
  };

  return (
    <section className={styles.hero} aria-labelledby="hero-title">
      <div className={`wrap ${styles.inner}`}>
        <div className={styles.copy}>
          <p className={styles.kicker}>
            <span className={styles.kickerN}>Niyam</span>
            <span lang="hi" className="deva">
              नियम
            </span>
            <span>noun: rule, regulation</span>
          </p>
          <p className={styles.mark} lang="hi" aria-hidden>
            नियम
          </p>
          <h1 id="hero-title" className={styles.title}>
            <span className="press" style={{ ["--press-to" as string]: 820 }}>
              Questions about RBI regulations,
            </span>{" "}
            <span className="press" style={{ ["--press-to" as string]: 820, ["--press-delay" as string]: "0.18s" }}>
              answered from the source, with every citation checked.
            </span>
          </h1>
          <div className={styles.ask}>
            <QuestionBar value="" busy={leaving} onAsk={ask} onDraft={setText} />
            {suggestions.length > 0 && (
              <ul className={styles.suggest}>
                {suggestions.map((q) => (
                  <li key={q}>
                    <Link href={`/ask?q=${encodeURIComponent(q)}`} className={styles.suggestLink}>
                      {q}
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>

        <div className={styles.figure}>
          <Guilloche seed={seedOf(seedText)} state={leaving ? "retrieving" : "idle"} />
          <dl className={styles.plateData}>
            <div>
              <dt>Serial</dt>
              <dd className={styles.serial}>{serialOf(seedText)}</dd>
            </div>
            <div>
              <dt>Record</dt>
              <dd>{health ? `${int(health.documents)} documents` : "—"}</dd>
            </div>
            <div>
              <dt>Index built</dt>
              <dd>{health ? date(health.index_built_at) : "—"}</dd>
            </div>
          </dl>
          <p className={styles.figureNote}>
            The figure is drawn from the question. Type one and it changes; ask it and the same figure follows the retrieval.
          </p>
        </div>
      </div>
    </section>
  );
}
