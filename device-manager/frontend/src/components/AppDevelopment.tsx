import { useState } from "react";
import { api, OperationResult } from "../api/client";

interface Props {
  base: string;
  serial: string | null;
}

export function AppDevelopment({ base, serial }: Props) {
  const [apk, setApk] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  if (!serial) return <p className="muted">Select a device first.</p>;

  async function install() {
    try {
      const result = await api<OperationResult>(
        base,
        `/api/v1/devices/${serial}/packages/install`,
        { method: "POST", body: JSON.stringify({ path: apk }) },
      );
      setMessage(result.message);
      setError(null);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    }
  }

  return (
    <section>
      <h2>App development</h2>
      <p className="muted">
        Install an APK from a configured application build output. Paths are restricted to
        the configured allowed APK directories; the server rejects arbitrary paths.
      </p>
      {message && <p className="ok-text">{message}</p>}
      {error && <p className="error">{error}</p>}
      <div className="row">
        <input
          placeholder="workspace/apps/myapp/build/outputs/apk/debug/app-debug.apk"
          value={apk}
          onChange={(event) => setApk(event.target.value)}
        />
        <button disabled={!apk} onClick={install}>
          Install build output
        </button>
      </div>
    </section>
  );
}
