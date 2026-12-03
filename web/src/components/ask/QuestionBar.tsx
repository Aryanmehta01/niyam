"use client";

import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Glyph } from "@/components/system/Glyph";
import styles from "./QuestionBar.module.css";

interface Props {
  /** The question in the URL. The field follows it, and diverges while the user types. */
  value: string;
  busy: boolean;
  autoFocus?: boolean;
  onAsk: (question: string) => void;
  /** Called with the text as it is typed, for views that react before submission. */
  onDraft?: (text: string) => void;
}

export function QuestionBar({ value, busy, autoFocus, onAsk, onDraft }: Props) {
  const [draft, setDraft] = useState({ from: value, text: value });
  const text = draft.from === value ? draft.text : value;
  const ref = useRef<HTMLTextAreaElement>(null);

  // Grow with the text: a regulation question is often two lines on a phone.
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight}px`;
  }, [text]);

  const submit = (e?: FormEvent) => {
    e?.preventDefault();
    const q = text.trim().replace(/\s+/g, " ");
    if (q) onAsk(q);
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };

  return (
    <form className={styles.bar} onSubmit={submit} role="search" aria-label="Ask a question">
      <label htmlFor="question" className={styles.label}>
        Question
      </label>
      <textarea
        id="question"
        ref={ref}
        className={styles.input}
        rows={1}
        value={text}
        placeholder="Ask about an RBI regulation"
        autoFocus={autoFocus}
        autoComplete="off"
        spellCheck
        enterKeyHint="search"
        maxLength={500}
        onChange={(e) => {
          setDraft({ from: value, text: e.target.value });
          onDraft?.(e.target.value);
        }}
        onKeyDown={onKey}
      />
      <button type="submit" className={styles.go} disabled={!text.trim()} data-busy={busy || undefined}>
        <span>{busy ? "Asking" : "Ask"}</span>
        <Glyph name="enter" size={13} />
      </button>
    </form>
  );
}
