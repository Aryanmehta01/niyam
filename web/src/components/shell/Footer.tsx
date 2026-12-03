"use client";

import Link from "next/link";
import { Guilloche } from "@/components/guilloche/Guilloche";
import { useApi } from "@/lib/api/context";
import { cx, dateTime, int } from "@/lib/format";
import styles from "./Footer.module.css";

export function Footer() {
  const { connection, health, base } = useApi();
  return (
    <footer className={styles.footer}>
      <Guilloche seed={1935} shape="band" className={styles.band} />
      <div className={cx("wrap", styles.inner)}>
        <div className={styles.about}>
          <p className={styles.mark}>
            <span className="deva" lang="hi">
              नियम
            </span>
          </p>
          <p className={styles.note}>
            Niyam is a retrieval system over published Reserve Bank of India regulations. It is not legal advice and it is not
            affiliated with the RBI. Read the cited source before you rely on an answer.
          </p>
        </div>
        <nav className={styles.links} aria-label="Footer">
          <Link href="/ask" className="link">Ask</Link>
          <Link href="/evals" className="link">Evals</Link>
          <Link href="/corpus" className="link">Corpus</Link>
          <Link href="/how" className="link">How it works</Link>
        </nav>
        <dl className={styles.meta}>
          <div>
            <dt>Record</dt>
            <dd>{health ? `${int(health.documents)} documents · ${int(health.chunks)} chunks` : "—"}</dd>
          </div>
          <div>
            <dt>Index built</dt>
            <dd>{health ? dateTime(health.index_built_at) : "—"}</dd>
          </div>
          <div>
            <dt>Models</dt>
            <dd>{health ? `${health.models.embedding} · ${health.models.reranker} · ${health.models.llm}` : "—"}</dd>
          </div>
          <div>
            <dt>Source</dt>
            <dd>{connection === "live" ? base : connection === "sample" ? "Sample data (placeholder fixtures)" : "Locating API"}</dd>
          </div>
        </dl>
      </div>
    </footer>
  );
}
