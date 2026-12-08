import { useState } from "react";
import { getToken, setToken } from "../api/client";

interface Props {
  base: string;
}

export function Settings({ base }: Props) {
  const [token, setTokenValue] = useState(getToken());
  const [status, setStatus] = useState<string | null>(null);

  async function checkHealth() {
    try {
      const response = await fetch(`${base}/api/v1/health`);
      if (!response.ok) throw new Error(`${response.status}`);
      const data = (await response.json()) as { status: string; version: string };
      setStatus(`${data.status} (version ${data.version})`);
    } catch (exc) {
      setStatus(exc instanceof Error ? exc.message : String(exc));
    }
  }

  return (
    <section>
      <h2>Settings</h2>
      <p className="muted">API endpoint: {base}</p>
      <div className="row">
        <button onClick={checkHealth}>Check API status</button>
        {status && <span>{status}</span>}
      </div>
      <div className="row">
        <input
          type="password"
          placeholder="session token (from 'littleos ui start')"
          value={token}
          onChange={(event) => setTokenValue(event.target.value)}
        />
        <button
          onClick={() => {
            setToken(token);
            setStatus("token saved");
          }}
        >
          Save token
        </button>
      </div>
      <p className="muted">
        Log and screenshot retention are configured by the backend
        (device_manager.log_retention_days and screenshot_retention_days).
      </p>
    </section>
  );
}
