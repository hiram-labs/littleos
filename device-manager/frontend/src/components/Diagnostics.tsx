import { useEffect, useState } from "react";
import { api, getToken } from "../api/client";

interface Props {
  base: string;
  serial: string | null;
}

type Detail = {
  serial: string;
  state: string;
  properties?: Record<string, string>;
  battery?: Record<string, unknown>;
  storage?: Record<string, unknown>;
  bootloader?: Record<string, unknown>;
};

export function Diagnostics({ base, serial }: Props) {
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [screenshot, setScreenshot] = useState<string | null>(null);

  useEffect(() => {
    if (!serial) return;
    api<Detail>(base, `/api/v1/devices/${serial}`)
      .then((data) => {
        setDetail(data);
        setError(null);
      })
      .catch((exc: unknown) =>
        setError(exc instanceof Error ? exc.message : String(exc)),
      );
  }, [base, serial]);

  async function capture() {
    if (!serial) return;
    try {
      const result = await api<{ id: string; url: string }>(
        base,
        `/api/v1/devices/${serial}/screenshot`,
        { method: "POST", body: "{}" },
      );
      const response = await fetch(`${base}${result.url}`, {
        headers: { "X-LittleOS-Token": getToken() },
      });
      if (!response.ok) throw new Error(`${response.status}`);
      const blob = await response.blob();
      setScreenshot(URL.createObjectURL(blob));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    }
  }

  if (!serial) return <p className="muted">Select a device first.</p>;

  return (
    <section>
      <h2>Diagnostics — {serial}</h2>
      {error && <p className="error">{error}</p>}
      <button onClick={capture}>Capture screenshot</button>
      {screenshot && <img className="screenshot" src={screenshot} alt="device screenshot" />}
      {detail && (
        <>
          <h3>Battery</h3>
          <pre>{JSON.stringify(detail.battery, null, 2)}</pre>
          <h3>Storage</h3>
          <pre>{JSON.stringify(detail.storage, null, 2)}</pre>
          <h3>Bootloader</h3>
          <pre>{JSON.stringify(detail.bootloader, null, 2)}</pre>
          <h3>Properties</h3>
          <pre>{JSON.stringify(detail.properties, null, 2)}</pre>
        </>
      )}
    </section>
  );
}
