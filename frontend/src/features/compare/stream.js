export const COMPARE_STREAM = "application/x-ndjson";

export async function readComparison(stream, onStage) {
  if (!stream?.getReader) throw new Error("Missing comparison stream");
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let pending = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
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
