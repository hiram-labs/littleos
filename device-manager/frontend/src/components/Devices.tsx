import { Device } from "../api/client";

interface Props {
  devices: Device[];
  selected: string | null;
  onSelect: (serial: string) => void;
  onRefresh: () => void;
}

export function Devices({ devices, selected, onSelect, onRefresh }: Props) {
  return (
    <section>
      <div className="row">
        <h2>Connected devices</h2>
        <button onClick={onRefresh}>Refresh</button>
      </div>
      {devices.length === 0 && <p className="muted">No devices detected.</p>}
      <table>
        <thead>
          <tr>
            <th>Serial</th>
            <th>State</th>
            <th>Transport</th>
            <th>Model</th>
            <th>Codename</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {devices.map((device) => (
            <tr key={device.serial} className={selected === device.serial ? "selected" : ""}>
              <td>{device.serial}</td>
              <td>{device.state}</td>
              <td>{device.transport}</td>
              <td>{device.model ?? "—"}</td>
              <td>{device.codename ?? "—"}</td>
              <td>
                <button
                  disabled={!device.operable}
                  onClick={() => onSelect(device.serial)}
                >
                  Select
                </button>
                {device.note && <span className="muted"> {device.note}</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
