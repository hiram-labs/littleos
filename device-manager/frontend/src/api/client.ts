export interface Device {
  serial: string;
  state: string;
  transport: string;
  model?: string | null;
  codename?: string | null;
  operable?: boolean;
  note?: string | null;
}

export interface OperationResult {
  operation_id: string;
  status: string;
  message: string;
  result?: Record<string, unknown>;
}

const TOKEN_KEY = "littleos-device-token";

export function getToken(): string {
  return window.localStorage.getItem(TOKEN_KEY) ?? "";
}

export function setToken(token: string): void {
  window.localStorage.setItem(TOKEN_KEY, token);
}

export function apiUrl(base: string, path: string): string {
  return `${base.replace(/\/$/, "")}${path}`;
}

export async function api<T>(
  base: string,
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-LittleOS-Token": getToken(),
    ...(options.headers as Record<string, string> | undefined),
  };
  const response = await fetch(apiUrl(base, path), { ...options, headers });
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(`${response.status}: ${detail}`);
  }
  return (await response.json()) as T;
}

export async function listDevices(base: string): Promise<Device[]> {
  const data = await api<{ devices: Device[] }>(base, "/api/v1/devices");
  return data.devices;
}
