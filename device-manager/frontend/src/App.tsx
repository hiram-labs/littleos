import { useEffect, useState } from "react";
import { Device, listDevices } from "./api/client";
import { Devices } from "./components/Devices";
import { Applications } from "./components/Applications";
import { AppDevelopment } from "./components/AppDevelopment";
import { Logs } from "./components/Logs";
import { Diagnostics } from "./components/Diagnostics";
import { Settings } from "./components/Settings";
import "./styles.css";

type View =
  | "devices"
  | "applications"
  | "development"
  | "logs"
  | "diagnostics"
  | "settings";

const VIEWS: { id: View; label: string }[] = [
  { id: "devices", label: "Devices" },
  { id: "applications", label: "Applications" },
  { id: "development", label: "App development" },
  { id: "logs", label: "Logs" },
  { id: "diagnostics", label: "Diagnostics" },
  { id: "settings", label: "Settings" },
];

const DEFAULT_BASE = `http://127.0.0.1:8765`;

export function App() {
  const [view, setView] = useState<View>("devices");
  const [base] = useState<string>(DEFAULT_BASE);
  const [devices, setDevices] = useState<Device[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function refresh() {
    try {
      const found = await listDevices(base);
      setDevices(found);
      setError(null);
      if (selected && !found.some((d) => d.serial === selected)) {
        setSelected(null);
      }
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    }
  }

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), 5000);
    return () => window.clearInterval(timer);
  }, [base]);

  const connection = selected ? devices.find((d) => d.serial === selected) : undefined;

  return (
    <div className="app">
      <header>
        <h1>LittleOS Device Manager</h1>
        <span className={connection?.operable ? "pill ok" : "pill"}>
          {selected
            ? connection
              ? `${connection.serial} (${connection.codename ?? connection.state})`
              : `${selected} — disconnected`
            : "no device selected"}
        </span>
      </header>
      {error && <div className="error" role="alert">{error}</div>}
      <nav>
        {VIEWS.map((item) => (
          <button
            key={item.id}
            className={view === item.id ? "active" : ""}
            onClick={() => setView(item.id)}
          >
            {item.label}
          </button>
        ))}
      </nav>
      <main>
        {view === "devices" && (
          <Devices devices={devices} selected={selected} onSelect={setSelected} onRefresh={refresh} />
        )}
        {view === "applications" && <Applications base={base} serial={selected} />}
        {view === "development" && <AppDevelopment base={base} serial={selected} />}
        {view === "logs" && <Logs base={base} serial={selected} />}
        {view === "diagnostics" && <Diagnostics base={base} serial={selected} />}
        {view === "settings" && <Settings base={base} />}
      </main>
    </div>
  );
}
