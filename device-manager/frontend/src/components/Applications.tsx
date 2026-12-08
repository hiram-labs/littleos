import { useEffect, useState } from "react";
import { api, OperationResult } from "../api/client";

interface Props {
  base: string;
  serial: string | null;
}

export function Applications({ base, serial }: Props) {
  const [packages, setPackages] = useState<string[]>([]);
  const [filter, setFilter] = useState("");
  const [apkPath, setApkPath] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    if (!serial) return;
    try {
      const data = await api<{ packages: string[] }>(
        base,
        `/api/v1/devices/${serial}/packages?filter=${encodeURIComponent(filter)}`,
      );
      setPackages(data.packages);
      setError(null);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    }
  }

  useEffect(() => {
    void load();
  }, [serial, filter]);

  async function run(path: string, body?: Record<string, unknown>) {
    if (!serial) return;
    try {
      const result = await api<OperationResult>(base, path, {
        method: "POST",
        body: JSON.stringify(body ?? {}),
      });
      setMessage(result.message);
      setError(null);
      await load();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    }
  }

  async function uninstall(pkg: string) {
    if (!serial) return;
    try {
      const confirmation = await api<{ token: string }>(base, "/api/v1/confirmations", {
        method: "POST",
        body: JSON.stringify({ serial, action: "uninstall", target: pkg }),
      });
      await run(`/api/v1/devices/${serial}/packages/uninstall`, {
        package: pkg,
        confirmation_token: confirmation.token,
      });
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    }
  }

  if (!serial) return <p className="muted">Select a device first.</p>;

  return (
    <section>
      <h2>Applications on {serial}</h2>
      {message && <p className="ok-text">{message}</p>}
      {error && <p className="error">{error}</p>}
      <div className="row">
        <input
          placeholder="filter packages"
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        />
        <button onClick={load}>Refresh</button>
      </div>
      <div className="row">
        <input
          placeholder="APK path within allowed directories"
          value={apkPath}
          onChange={(event) => setApkPath(event.target.value)}
        />
        <button
          disabled={!apkPath}
          onClick={() =>
            run(`/api/v1/devices/${serial}/packages/install`, { path: apkPath })
          }
        >
          Install APK
        </button>
      </div>
      <table>
        <thead>
          <tr>
            <th>Package</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          {packages.map((pkg) => (
            <tr key={pkg}>
              <td>{pkg}</td>
              <td className="actions">
                <button onClick={() => run(`/api/v1/devices/${serial}/packages/${pkg}/launch`)}>
                  Launch
                </button>
                <button onClick={() => run(`/api/v1/devices/${serial}/packages/${pkg}/stop`)}>
                  Stop
                </button>
                <button className="danger" onClick={() => uninstall(pkg)}>
                  Uninstall
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
