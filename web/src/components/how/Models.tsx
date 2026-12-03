"use client";

import { SpecimenTag } from "@/components/system/Specimen";
import { useApi } from "@/lib/api/context";
import { dateTime } from "@/lib/format";
import styles from "./HowPage.module.css";

/** The models in service right now, read from /api/health. Nothing here is written by hand. */
export function Models() {
  const { connection, health } = useApi();
  const pending = connection === "checking";
  const value = (v: string | null | undefined) => (pending ? "…" : v || "not reported");
  const rows: [string, string, string][] = [
    ["Embedding", value(health?.models.embedding), "chunks and questions"],
    ["Reranker", value(health?.models.reranker), "cross-encoder over the fused top 30"],
    ["Language model", value(health?.models.llm), "writes the answer from the context"],
  ];
  return (
    <div className={styles.models}>
      <p className={styles.modelsHead}>
        <span>Current models</span>
        <SpecimenTag />
      </p>
      <dl className={styles.modelList}>
        {rows.map(([role, name, note]) => (
          <div key={role}>
            <dt>{role}</dt>
            <dd>
              <b>{name}</b>
              <span>{note}</span>
            </dd>
          </div>
        ))}
      </dl>
      <p className={styles.modelsFoot}>
        As reported by <code>/api/health</code>
        {health?.index_built_at ? `. Index built ${dateTime(health.index_built_at)}` : ""}
        {health?.version ? `. API ${health.version}` : ""}.
      </p>
    </div>
  );
}
