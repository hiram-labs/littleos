import { describe, expect, it } from "vitest";
import { apiUrl } from "./client";

describe("apiUrl", () => {
  it("joins base and path without duplicate slashes", () => {
    expect(apiUrl("http://127.0.0.1:8765/", "/api/v1/health")).toBe(
      "http://127.0.0.1:8765/api/v1/health",
    );
  });

  it("preserves a base without trailing slash", () => {
    expect(apiUrl("http://127.0.0.1:8765", "/api/v1/devices")).toBe(
      "http://127.0.0.1:8765/api/v1/devices",
    );
  });
});
