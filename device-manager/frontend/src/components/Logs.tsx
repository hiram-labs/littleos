import { useEffect, useRef, useState } from "react";
import { getToken } from "../api/client";

interface Props {
  base: string;
  serial: string | null;
}

export function Logs({ base, serial }: Props) {
  const [packageName, setPackageName] = useState("");
  const [lines, setLines] = useState<string[]>([]);
  const [paused, setPaused] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null);
  const pausedRef = useRef(paused);
  pausedRef.current = paused;

  useEffect(() => {
    if (!serial) return;
    const abort = new AbortController();
    controller.current = abort;

    async function stream() {
      const query = packageName ? `?package=${encodeURIComponent(packageName)}` : "";
      try {
        const response = await fetch(
          `${base}/api/v1/devices/${serial}/logs${query}`,
          {
            headers: { "X-LittleOS-Token": getToken() },
            signal: abort.signal,
          },
        );
        if (!response.ok || !response.body) {
          throw new Error(`${response.status} ${response.statusText}`);
        }
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const events = buffer.split("\n\n");
          buffer = events.pop() ?? "";
          const next: string[] = [];
          for (const event of events) {
            const line = event.replace(/^data: /, "");
            if (line) next.push(line);
          }
          if (next.length && !pausedRef.current) {
            setLines((previous) => [...previous.slice(-2000), ...next]);
          }
        }
      } catch (exc) {
        if (!abort.signal.aborted) {
          setError(exc instanceof Error ? exc.message : String(exc));
        }
      }
    }

    void stream();
    return () => abort.abort();
  }, [base, serial, packageName]);

  if (!serial) return <p className="muted">Select a device first.</p>;

  return (
    <section>
      <h2>Logs — {serial}</h2>
      {error && <p className="error">{error}</p>}
      <div className="row">
        <input
          placeholder="package filter (optional)"
          value={packageName}
          onChange={(event) => setPackageName(event.target.value)}
        />
        <button onClick={() => setPaused((value) => !value)}>
          {paused ? "Resume" : "Pause"}
        </button>
        <button onClick={() => setLines([])}>Clear</button>
        <button
          onClick={() => {
            const blob = new Blob([lines.join("\n")], { type: "text/plain" });
            const url = URL.createObjectURL(blob);
            const anchor = document.createElement("a");
            anchor.href = url;
            anchor.download = `logcat-${serial}.txt`;
            anchor.click();
            URL.revokeObjectURL(url);
          }}
        >
          Download
        </button>
      </div>
      <pre className="logs">{lines.join("\n")}</pre>
    </section>
  );
}
