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
