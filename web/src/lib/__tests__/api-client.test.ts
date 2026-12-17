import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const cookieValues: Record<string, string> = {};
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: (name: string) => (cookieValues[name] ? { value: cookieValues[name] } : undefined) }),
}));

import { apiCall } from "../api-client";

const fetchMock = vi.fn();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  process.env.FOUNDRY_API_URL = "http://api.test:8000/";
  for (const key of Object.keys(cookieValues)) delete cookieValues[key];
});
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

function reply(status: number, body: unknown) {
  fetchMock.mockResolvedValue(new Response(JSON.stringify(body), { status }));
}

describe("apiCall", () => {
  it("forwards only the auth cookies, the dashboard header, the JSON body and the query", async () => {
    cookieValues.user_session = "jwt-value";
    cookieValues.unrelated = "x";
    reply(200, { success: true, data: { a: 1 }, meta: { total: 2 } });

    const result = await apiCall("/things", { method: "POST", body: { n: 1 }, query: { ids: ["a", "b"], skip: undefined } });

    expect(result).toEqual({ ok: true, status: 200, data: { a: 1 }, meta: { total: 2 } });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("http://api.test:8000/api/things?ids=a%2Cb");
    expect(init.headers).toMatchObject({ Cookie: "user_session=jwt-value", "X-Foundry-Client": "dashboard" });
    expect(init.body).toBe('{"n":1}');
  });

  it("turns the error envelope into ok:false", async () => {
    reply(409, { success: false, error: { code: "CONFLICT", message: "nope", details: { agentUuid: "u" } } });
    expect(await apiCall("/x")).toEqual({
      ok: false,
      status: 409,
      code: "CONFLICT",
      message: "nope",
      details: { agentUuid: "u" },
    });
  });

  it("handles a bare-string legacy error and keeps the whole payload as details", async () => {
    reply(409, { success: false, error: "Dependencies not resolved", blocked: true });
    const result = await apiCall("/x");
    expect(result).toMatchObject({ ok: false, status: 409, code: "HTTP_409", message: "Dependencies not resolved" });
    expect(result.ok === false && result.details).toMatchObject({ blocked: true });
  });

  it("reports an unreachable API without throwing", async () => {
    fetchMock.mockRejectedValue(new Error("ECONNREFUSED"));
    expect(await apiCall("/x")).toMatchObject({ ok: false, status: 0, code: "UNREACHABLE" });
  });
});
