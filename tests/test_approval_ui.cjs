const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

const source = fs.readFileSync(
  path.join(__dirname, "../app/web/hub/hub.js"),
  "utf8"
);

const start = source.indexOf("function approvalDeadline(");
const end = source.indexOf("\nconst T = {", start);

assert.ok(start >= 0 && end > start);

const context = vm.createContext({
  serverSkewMs: 0
});

vm.runInContext(source.slice(start, end), context);

const deadline = context.approvalDeadline;
const now = Date.parse("2026-12-06T12:00:00");

test("Valid approval has 300 seconds remaining", () => {
  const result = deadline({
    expires_at: "2026-12-06T12:05:00"
  }, now);

  assert.equal(result.state, "active");
  assert.equal(result.seconds, 300);
});

test("Expired approval is blocked", () => {
  assert.equal(deadline({
    expires_at: "2026-12-06T11:59:59"
  }, now).state, "expired");
});

test("Exact deadline is expired", () => {
  assert.equal(deadline({
    expires_at: "2026-12-06T12:00:00"
  }, now).state, "expired");
});

test("Missing deadline is invalid", () => {
  assert.equal(deadline({}, now).state, "invalid");
});

test("Empty deadline is invalid", () => {
  assert.equal(deadline({
    expires_at: ""
  }, now).state, "invalid");
});

test("Malformed deadline is invalid", () => {
  assert.equal(deadline({
    expires_at: "not-a-date"
  }, now).state, "invalid");
});

test("Impossible calendar date is invalid", () => {
  assert.equal(deadline({
    expires_at: "2027-02-30T12:00:00"
  }, now).state, "invalid");
});

test("Invalid hour is rejected", () => {
  assert.equal(deadline({
    expires_at: "2026-12-06T25:00:00"
  }, now).state, "invalid");
});

test("Python microsecond format is accepted", () => {
  assert.equal(deadline({
    expires_at: "2026-12-06T12:05:00.123456"
  }, now).state, "active");
});

test("Numeric deadline is rejected", () => {
  assert.equal(deadline({
    expires_at: 123456789
  }, now).state, "invalid");
});

function loadApprovalStatus(ctx) {
  const start = source.indexOf("const APPROVAL_STATUS_MAX_AGE_MS");
  const end = source.indexOf("const MAX_APPROVAL_RESULTS", start);

  assert.ok(start >= 0 && end > start);

  vm.runInContext(source.slice(start, end), ctx);

  vm.runInContext(`
    approvalStatusHealthy = true;
    lastApprovalStatusAt = Date.now();
  `, ctx);
}

function createClickHarness(approval, apiHandler) {
  const handlers = {};
  const calls = [];
  const messages = [];

  const ctx = vm.createContext({
    document: {
      addEventListener: (name, handler) => {
        handlers[name] = handler;
      }
    },
    pro: { pending_approvals: [approval] },
    approvalInFlight: new Set(),
    approvalUncertain: new Set(),
    approvalDeadline: deadline,
    renderSheet: () => {},
    refresh: async () => true,
    t: (key) => key,
    toast: (message) => messages.push(message),
    api: async (url, options) => {
      calls.push({ url, options });
      return apiHandler(url, options);
    }
  });

  loadApprovalStatus(ctx);

  const resultStart = source.indexOf("const MAX_APPROVAL_RESULTS");
  const resultEnd = source.indexOf(
    "function approvalDeadline(", resultStart
  );

  assert.ok(resultStart >= 0 && resultEnd > resultStart);

  ctx.document.getElementById = () => null;
  ctx.t = key => key === "q" ? {} : key;

  vm.runInContext(
    source.slice(resultStart, resultEnd), ctx
  );

  const start = source.indexOf(
    'document.addEventListener("click"'
  );
  const end = source.indexOf(
    'window.addEventListener("hashchange"', start
  );

  assert.ok(start >= 0 && end > start);

  vm.runInContext(source.slice(start, end), ctx);

  const click = (answer, id = approval.id) =>
    handlers.click({
      target: {
        closest: () => ({
          dataset: { answer, id }
        })
      }
    });

  return { ctx, calls, messages, click };
}

function activeApproval() {
  return {
    id: "approval_test",
    expires_at: "2099-12-06T12:05:00"
  };
}

test("Valid approval sends one confirm request", async () => {
  const h = createClickHarness(
    activeApproval(), async () => ({ ok: true })
  );
  await h.click("yes");

  assert.equal(h.calls.length, 1);
  assert.match(h.calls[0].url, /\/confirm$/);
  assert.ok(h.messages.includes("askApproved"));
});

test("Valid decline sends one decline request", async () => {
  const h = createClickHarness(
    activeApproval(), async () => ({ ok: true })
  );
  await h.click("no");

  assert.equal(h.calls.length, 1);
  assert.match(h.calls[0].url, /\/decline$/);
  assert.ok(h.messages.includes("askDeclined"));
});

test("Repeated approval clicks send only one request", async () => {
  let finish;
  const h = createClickHarness(
    activeApproval(),
    () => new Promise(resolve => { finish = resolve; })
  );

  const first = h.click("yes");
  await h.click("yes");

  assert.equal(h.calls.length, 1);
  finish({ ok: true });
  await first;
});

test("Decline is blocked while approval is processing", async () => {
  let finish;
  const h = createClickHarness(
    activeApproval(),
    () => new Promise(resolve => { finish = resolve; })
  );

  const first = h.click("yes");
  await h.click("no");

  assert.equal(h.calls.length, 1);
  finish({ ok: true });
  await first;
});

test("Expired approval sends no request", async () => {
  const h = createClickHarness({
    id: "approval_test",
    expires_at: "2000-01-01T00:00:00"
  }, async () => ({ ok: true }));

  await h.click("yes");

  assert.equal(h.calls.length, 0);
  assert.ok(h.messages.includes("askExpired"));
});

test("Invalid deadline sends no request", async () => {
  const h = createClickHarness({
    id: "approval_test",
    expires_at: "invalid"
  }, async () => ({ ok: true }));

  await h.click("yes");

  assert.equal(h.calls.length, 0);
  assert.ok(h.messages.includes("askInvalid"));
});

test("Network failure prevents automatic resubmission", async () => {
  const h = createClickHarness(
    activeApproval(),
    async () => { throw new Error("network"); }
  );

  await h.click("yes");
  await h.click("yes");
  await h.click("no");

  assert.equal(h.calls.length, 1);
  assert.equal(
    h.ctx.approvalUncertain.has("approval_test"), true
  );
  assert.ok(h.messages.includes("askUncertain"));
});

function createRefreshHarness(handler) {
  const ctx = vm.createContext({
    region: "KR",
    tab: "home",
    snap: null,
    pro: {
      pending_approvals: [activeApproval()]
    },
    budget: null,
    week: null,
    today: null,
    auditRows: [],
    serverSkewMs: 0,
    refreshSequence: 0,
    lastAppliedRefresh: 0,
    approvalUncertain: new Set(["approval_test"]),
    render: () => {},
    renderSheet: () => {},
    toast: () => {},
    t: key => key,
    api: async (url) => {
      if (url === "/api/proactive") {
        return handler();
      }
      if (url === "/api/snapshot") {
        return {};
      }
      return { audit: [] };
    }
  });

  loadApprovalStatus(ctx);

  const start = source.indexOf("async function refresh()");
  const end = source.indexOf(
    "/* ---------------- events", start
  );

  assert.ok(start >= 0 && end > start);
  vm.runInContext(source.slice(start, end), ctx);

  return ctx;
}

test("Failed refresh preserves uncertain approval lock", async () => {
  const h = createRefreshHarness(async () => {
    throw new Error("network");
  });

  assert.equal(await h.refresh(), false);
  assert.equal(h.approvalUncertain.has("approval_test"), true);
  assert.equal(h.pro.pending_approvals.length, 1);
});

test("Malformed server response preserves approval lock", async () => {
  const h = createRefreshHarness(async () => ({
    error: "server error"
  }));

  assert.equal(await h.refresh(), false);
  assert.equal(h.approvalUncertain.has("approval_test"), true);
});

test("Pending approval remains locked after refresh", async () => {
  const h = createRefreshHarness(async () => ({
    pending_approvals: [activeApproval()]
  }));

  assert.equal(await h.refresh(), true);
  assert.equal(h.approvalUncertain.has("approval_test"), true);
});

test("Resolved approval clears uncertain lock", async () => {
  const h = createRefreshHarness(async () => ({
    pending_approvals: []
  }));

  assert.equal(await h.refresh(), true);
  assert.equal(h.approvalUncertain.has("approval_test"), false);
  assert.equal(h.pro.pending_approvals.length, 0);
});

test("Older response cannot restore resolved approval", async () => {
  const pending = [];

  const h = createRefreshHarness(
    () => new Promise(resolve => pending.push(resolve))
  );

  const older = h.refresh();
  const newer = h.refresh();

  pending[1]({ pending_approvals: [] });
  assert.equal(await newer, true);

  pending[0]({
    pending_approvals: [activeApproval()]
  });

  assert.equal(await older, false);
  assert.equal(h.pro.pending_approvals.length, 0);
});

test("Slow response can apply before newer response arrives", async () => {
  const pending = [];

  const h = createRefreshHarness(
    () => new Promise(resolve => pending.push(resolve))
  );

  const older = h.refresh();
  const newer = h.refresh();

  pending[0]({
    pending_approvals: [activeApproval()]
  });
  assert.equal(await older, true);

  pending[1]({ pending_approvals: [] });
  assert.equal(await newer, true);
  assert.equal(h.pro.pending_approvals.length, 0);
});

test("Initial unverified approval status is blocked", () => {
  const h = createClickHarness(
    activeApproval(), async () => ({ ok: true })
  );

  vm.runInContext(`
    approvalStatusHealthy = false;
    lastApprovalStatusAt = null;
  `, h.ctx);

  assert.equal(h.ctx.approvalStatusFresh(), false);
});

test("Recent healthy approval status is accepted", () => {
  const h = createClickHarness(
    activeApproval(), async () => ({ ok: true })
  );

  assert.equal(h.ctx.approvalStatusFresh(), true);
});

test("Approval status becomes stale at ten seconds", () => {
  const h = createClickHarness(
    activeApproval(), async () => ({ ok: true })
  );

  vm.runInContext("lastApprovalStatusAt = 100000", h.ctx);

  assert.equal(h.ctx.approvalStatusFresh(109999), true);
  assert.equal(h.ctx.approvalStatusFresh(110000), false);
});

test("Disconnected approval sends no confirm request", async () => {
  const h = createClickHarness(
    activeApproval(), async () => ({ ok: true })
  );

  vm.runInContext("approvalStatusHealthy = false", h.ctx);

  await h.click("yes");

  assert.equal(h.calls.length, 0);
  assert.ok(h.messages.includes("askConnectionLost"));
});

test("Disconnected approval sends no decline request", async () => {
  const h = createClickHarness(
    activeApproval(), async () => ({ ok: true })
  );

  vm.runInContext("approvalStatusHealthy = false", h.ctx);

  await h.click("no");

  assert.equal(h.calls.length, 0);
});

test("Stale approval sends no request", async () => {
  const h = createClickHarness(
    activeApproval(), async () => ({ ok: true })
  );

  vm.runInContext(
    "lastApprovalStatusAt = Date.now() - 11000",
    h.ctx
  );

  await h.click("yes");

  assert.equal(h.calls.length, 0);
  assert.ok(h.messages.includes("askStatusStale"));
});

test("Failed refresh invalidates approval status", async () => {
  const h = createRefreshHarness(async () => {
    throw new Error("network");
  });

  assert.equal(await h.refresh(), false);
  assert.equal(h.approvalStatusFresh(), false);
  assert.equal(h.pro.pending_approvals.length, 1);
});

test("Malformed response invalidates approval status", async () => {
  const h = createRefreshHarness(async () => ({
    pending_approvals: null
  }));

  assert.equal(await h.refresh(), false);
  assert.equal(h.approvalStatusFresh(), false);
});

test("Successful refresh restores approval status", async () => {
  let connected = false;

  const h = createRefreshHarness(async () => {
    if (!connected) throw new Error("network");
    return { pending_approvals: [activeApproval()] };
  });

  assert.equal(await h.refresh(), false);
  assert.equal(h.approvalStatusFresh(), false);

  connected = true;

  assert.equal(await h.refresh(), true);
  assert.equal(h.approvalStatusFresh(), true);
  assert.equal(h.approvalUncertain.has("approval_test"), true);
});

test("Older successful response cannot override newer failure", async () => {
  const pending = [];

  const h = createRefreshHarness(
    () => new Promise(resolve => pending.push(resolve))
  );

  const older = h.refresh();
  const newer = h.refresh();

  pending[1]({ error: "connection unavailable" });

  assert.equal(await newer, false);
  assert.equal(h.approvalStatusFresh(), false);

  pending[0]({ pending_approvals: [activeApproval()] });

  assert.equal(await older, false);
  assert.equal(h.approvalStatusFresh(), false);
});

function getApprovalResults(h) {
  return vm.runInContext("approvalResults", h.ctx);
}

test("Successful approval is recorded", async () => {
  const h = createClickHarness(
    activeApproval(), async () => ({ ok: true })
  );

  await h.click("yes");

  const results = getApprovalResults(h);
  assert.equal(results.length, 1);
  assert.equal(results[0].state, "approved");
  assert.equal(results[0].message, "askApproved");
});

test("Successful decline is recorded", async () => {
  const h = createClickHarness(
    activeApproval(), async () => ({ ok: true })
  );

  await h.click("no");

  assert.equal(getApprovalResults(h)[0].state, "declined");
});

test("Safety-blocked action is recorded", async () => {
  const h = createClickHarness(
    activeApproval(),
    async () => ({ ok: false, blocked: true })
  );

  await h.click("yes");

  assert.equal(getApprovalResults(h)[0].state, "blocked");
});

test("Audit-blocked action is recorded", async () => {
  const h = createClickHarness(
    activeApproval(),
    async () => ({
      ok: false,
      audit_blocked: true,
      error: "Audit unavailable"
    })
  );

  await h.click("yes");

  const result = getApprovalResults(h)[0];
  assert.equal(result.state, "blocked");
  assert.equal(result.message, "Audit unavailable");
});

test("Server-reported expiry is recorded", async () => {
  const h = createClickHarness(
    activeApproval(),
    async () => ({ ok: false, expired: true })
  );

  await h.click("yes");

  assert.equal(getApprovalResults(h)[0].state, "expired");
});

test("Network failure is recorded as unverified", async () => {
  const h = createClickHarness(
    activeApproval(),
    async () => { throw new Error("network"); }
  );

  await h.click("yes");

  assert.equal(getApprovalResults(h)[0].state, "uncertain");
});

test("Ambiguous response is not recorded as success", async () => {
  const h = createClickHarness(
    activeApproval(), async () => ({})
  );

  await h.click("yes");

  assert.equal(getApprovalResults(h)[0].state, "uncertain");
});

test("Only three recent approval results are retained", () => {
  const h = createClickHarness(
    activeApproval(), async () => ({ ok: true })
  );

  for (let i = 1; i <= 5; i++) {
    h.ctx.recordApprovalResult(
      { id: String(i), question: "Test request" },
      "approved",
      "Test result"
    );
  }

  const results = getApprovalResults(h);

  assert.equal(results.length, 3);
  assert.equal(results[0].id, "5");
  assert.equal(results[2].id, "3");
});

test("Newest approval result appears first", () => {
  const h = createClickHarness(
    activeApproval(), async () => ({ ok: true })
  );

  h.ctx.recordApprovalResult(
    { id: "first" }, "approved", "First result"
  );

  h.ctx.recordApprovalResult(
    { id: "second" }, "declined", "Second result"
  );

  const results = getApprovalResults(h);

  assert.equal(results[0].id, "second");
  assert.equal(results[1].id, "first");
});

test("Clearing approval results empties the list", () => {
  const h = createClickHarness(
    activeApproval(), async () => ({ ok: true })
  );

  h.ctx.recordApprovalResult(
    activeApproval(), "approved", "Test result"
  );

  assert.equal(getApprovalResults(h).length, 1);

  h.ctx.clearApprovalResults();

  assert.equal(getApprovalResults(h).length, 0);
});
