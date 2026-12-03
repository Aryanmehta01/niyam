import type { AskEvent } from "./types";

/**
 * Reads a `text/event-stream` body from a `fetch` response (so the request can be a POST,
 * which `EventSource` cannot do) and yields the parsed `/api/ask` events.
 *
 * Follows the SSE framing rules that matter here: events end at a blank line, `data:` lines
 * of one event join with "\n", `:` lines are comments (keep-alives), CRLF is accepted, and a
 * chunk boundary may fall anywhere, including inside a multi-byte character.
 */
export async function* readSse(
  body: ReadableStream<Uint8Array>,
  signal?: AbortSignal,
): AsyncGenerator<AskEvent, void, void> {
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  // A chunk can end between the CR and the LF of one line ending; hold the CR until the next chunk.
  let heldCr = false;
  const onAbort = () => void reader.cancel().catch(() => undefined);
  signal?.addEventListener("abort", onAbort, { once: true });

  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      let text: string = (heldCr ? "\r" : "") + decoder.decode(value, { stream: true });
      heldCr = text.endsWith("\r");
      if (heldCr) text = text.slice(0, -1);
      buffer += text.replace(/\r\n?/g, "\n");
      let cut: number;
      while ((cut = buffer.indexOf("\n\n")) !== -1) {
        const frame = buffer.slice(0, cut);
        buffer = buffer.slice(cut + 2);
        const parsed = parseFrame(frame);
        if (parsed) yield parsed;
      }
    }
    buffer += ((heldCr ? "\r" : "") + decoder.decode()).replace(/\r\n?/g, "\n");
    const tail = parseFrame(buffer);
    if (tail) yield tail;
  } finally {
    signal?.removeEventListener("abort", onAbort);
    reader.releaseLock();
  }
}

const KNOWN = new Set(["stage", "context", "token", "final", "error"]);

export function parseFrame(frame: string): AskEvent | null {
  let event = "message";
  const data: string[] = [];
  for (const line of frame.split("\n")) {
    if (!line || line.startsWith(":")) continue;
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") event = value;
    else if (field === "data") data.push(value);
  }
  if (!data.length || !KNOWN.has(event)) return null;
  try {
    return { event, data: JSON.parse(data.join("\n")) } as AskEvent;
  } catch {
    return { event: "error", data: { message: `Malformed ${event} event from the API.` } };
  }
}
