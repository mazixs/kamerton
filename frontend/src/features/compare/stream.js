export const COMPARE_STREAM = "application/x-ndjson";
const STREAM_IDLE_MS = 45_000;

export async function readComparison(stream, onStage, abort) {
  if (!stream?.getReader) throw new Error("Missing comparison stream");
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let pending = "";
  try {
    while (true) {
      // Comparison sends a heartbeat every five seconds after the upload finishes.
      const idle = setTimeout(abort, STREAM_IDLE_MS);
      let chunk;
      try {
        chunk = await reader.read();
      } finally {
        clearTimeout(idle);
      }
      const { done, value } = chunk;
      if (done) throw new Error("Comparison ended without a result");
      pending += decoder.decode(value, { stream: true });
      let end = pending.indexOf("\n");
      while (end !== -1) {
        const line = pending.slice(0, end).trim();
        pending = pending.slice(end + 1);
        end = pending.indexOf("\n");
        if (!line) continue;
        const frame = JSON.parse(line);
        if (frame.type === "stage" && (
          frame.phase === "preparing" || (frame.phase === "running" && [0, 1].includes(frame.model_index))
        )) onStage(frame);
        if (frame.type === "result" || frame.type === "error") return frame;
      }
    }
  } finally {
    try { await reader.cancel(); } catch { /* The connection can already be closed. */ }
    reader.releaseLock();
  }
}
