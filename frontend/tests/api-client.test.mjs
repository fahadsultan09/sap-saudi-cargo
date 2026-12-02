import assert from "node:assert/strict";
import test from "node:test";

test("api client uses cookie sessions without client role headers and deduplicates 401 redirects", async () => {
  const calls = [];
  const redirects = [];

  global.window = {
    location: {
      pathname: "/cases/case-1",
      search: "?back=%2Fworklist",
      hash: "",
      replace: (url) => redirects.push(url),
    },
    addEventListener: () => {},
  };

  global.fetch = async (url, opts) => {
    calls.push({ url, opts });
    if (url.endsWith("/auth/me")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          userId: "faizan",
          name: "Faizan Ahmed",
          email: "faizan@nfoods.com",
          roles: ["AP_PROCESSOR"],
          role: "AP_PROCESSOR",
          roleLabel: "AP Processor",
          authMode: "keycloak",
        }),
      };
    }
    return {
      ok: false,
      status: 401,
      json: async () => ({ detail: "Session expired" }),
    };
  };

  const { apiJson, fetchSession } = await import("../src/lib/api.js");

  const session = await fetchSession();
  assert.equal(session.role, "AP_PROCESSOR");
  assert.equal(session.roleLabel, "AP Processor");
  assert.equal(calls[0].opts.credentials, "include");
  assert.equal(calls[0].opts.headers["X-User-Id"], undefined);
  assert.equal(calls[0].opts.headers["X-User-Role"], undefined);

  // Concurrent 401 responses should only trigger one redirect.
  await Promise.allSettled([
    apiJson("GET", "/api/v1/cases"),
    apiJson("GET", "/api/v1/cases/stats"),
  ]);
  assert.equal(redirects.length, 1);
  assert.ok(redirects[0].startsWith("/auth/login?returnTo="));
});
