import Link from "next/link";
import { Glyph } from "@/components/system/Glyph";
import { Folio } from "@/components/system/Label";
import styles from "./Method.module.css";

const STEPS = [
  {
    title: "Two searches, not one",
    body: "The question is run against the record twice: BM25 for the exact terms a regulation uses, and an embedding search for passages that mean the same thing in other words.",
    note: "Top 50 from each arm",
  },
  {
    title: "Fuse, then rerank",
    body: "The two lists are merged by reciprocal rank fusion, and a cross-encoder re-reads the best thirty against the question. You can watch both happen.",
    note: "RRF, k = 60",
  },
  {
    title: "Answer only from the passages",
    body: "The model is given the top eight passages and nothing else. Each factual sentence must name the passage it rests on and quote it.",
    note: "At most 3 passages per document",
  },
  {
    title: "Verify, or refuse",
    body: "The server looks for every quote in its passage. A citation that cannot be found is removed with its sentence. If nothing survives, or the best match is weak, the answer is “not found”.",
    note: "Abstention is evaluated too",
  },
];

/** A short and honest "how it works". The long version, with the diagram and the limits, is /how. */
export function Method() {
  return (
    <section className={styles.section} aria-labelledby="method-title">
      <div className="wrap">
        <Folio n="02">
          <span id="method-title">How it works</span>
        </Folio>
        <ol className={styles.steps}>
          {STEPS.map((s, i) => (
            <li key={s.title} className={styles.step}>
              <span className={styles.n} aria-hidden>
                {i + 1}
              </span>
              <h3 className={styles.title}>{s.title}</h3>
              <p className={styles.body}>{s.body}</p>
              <p className={styles.note}>{s.note}</p>
            </li>
          ))}
        </ol>
        <div className={styles.limits}>
          <p className={styles.limitsLead}>What it is not</p>
          <p className={styles.limitsBody}>
            Not legal advice, and not the RBI. The record is a subset of what the RBI has published and stops at a cut-off
            date. Verification proves a quote is in the source; it does not prove the sentence built on it is right. Read the
            clause.
          </p>
          <Link href="/how" className={styles.more}>
            Architecture and limitations <Glyph name="arrow" />
          </Link>
        </div>
      </div>
    </section>
  );
}
