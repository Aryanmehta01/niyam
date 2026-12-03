"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useApi } from "@/lib/api/context";
import { cx, date, int } from "@/lib/format";
import styles from "./Header.module.css";
import { Wordmark } from "./Wordmark";

const NAV = [
  { href: "/ask", label: "Ask" },
  { href: "/evals", label: "Evals" },
  { href: "/corpus", label: "Corpus" },
  { href: "/how", label: "How it works" },
] as const;

/** One line of microprint across the top edge. It is real metadata from /api/health, not filler. */
function Microprint() {
  const { connection, health } = useApi();
  const parts =
    connection === "checking" || !health
      ? ["Niyam", "Indexed record of Reserve Bank of India regulations"]
      : [
          connection === "sample" ? "Specimen · sample data" : "Niyam",
          `${int(health.documents)} documents`,
          `${int(health.chunks)} chunks`,
          `Index built ${date(health.index_built_at)}`,
          `Embedding ${health.models.embedding}`,
          `Reranker ${health.models.reranker}`,
          `LLM ${health.models.llm}`,
          `API ${health.version}`,
        ];
  const line = parts.join("  ·  ") + "  ·  ";
  return (
    <div className={styles.microprint} aria-hidden>
      <span>{line.repeat(8)}</span>
    </div>
  );
}

function Status() {
  const { connection, health } = useApi();
  if (connection === "checking") {
    return (
      <span className={styles.status} data-state="checking">
        <i />
        Locating API
      </span>
    );
  }
  if (connection === "sample") {
    return (
      <span className={styles.status} data-state="sample">
        <i />
        Sample data
      </span>
    );
  }
  return (
    <span className={styles.status} data-state="live">
      <i />
      Live<span className={styles.statusExtra}> {health ? `· ${int(health.documents)} docs` : ""}</span>
    </span>
  );
}

export function Header() {
  const pathname = usePathname();
  return (
    <header className={styles.header}>
      <Microprint />
      <div className={cx("wrap", styles.bar)}>
        <Wordmark />
        <nav className={styles.nav} aria-label="Primary">
          {NAV.map((item) => {
            const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
            return (
              <Link key={item.href} href={item.href} className={styles.link} aria-current={active ? "page" : undefined}>
                {item.label}
              </Link>
            );
          })}
        </nav>
        <div className={styles.right} role="status">
          <Status />
        </div>
      </div>
    </header>
  );
}
