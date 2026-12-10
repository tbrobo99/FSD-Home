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
const now = Date.parse("2026-12-06T12:00:00Z");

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

function loadApprovalStorage(ctx) {
  const values = new Map();

  ctx.sessionStorage = {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key)
  };

  const start = source.indexOf(
    "const APPROVAL_LOCK_STORAGE_KEY"
  );
  const end = source.indexOf(
    "let refreshSequence", start
  );

  assert.ok(start >= 0 && end > start);
  vm.runInContext(source.slice(start, end), ctx);
}

function loadApprovalStatus(ctx) {
  ctx.performance = require("node:perf_hooks").performance;
  const start = source.indexOf("const APPROVAL_STATUS_MAX_AGE_MS");
  const end = source.indexOf("const MAX_APPROVAL_RESULTS", start);

  assert.ok(start >= 0 && end > start);

  vm.runInContext(source.slice(start, end), ctx);

  vm.runInContext(`
    approvalStatusHealthy = true;
    lastApprovalStatusAt = performance.now();
    approvalServerTimeMs = Date.now() - new Date().getTimezoneOffset() * 60000;
    approvalClockAt = performance.now();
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
  loadApprovalStorage(ctx);
  ctx.approvalApi = (...args) => ctx.api(...args);
  vm.runInContext(source.slice(source.indexOf("function approvalDeadline("), source.indexOf("\nconst T = {")), ctx);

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
    approvalDeadline: deadline,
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
    approvalInFlight: new Set(),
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
        return { now: "2026-12-08T12:00:00" };
      }
      return { audit: [] };
    }
  });

  loadApprovalStatus(ctx);
  loadApprovalStorage(ctx);
  ctx.approvalApi = (...args) => ctx.api(...args);

  const start = source.indexOf("async function refresh()");
  const end = source.indexOf(
    "/* ---------------- events", start
  );

  assert.ok(start >= 0 && end > start);
  vm.runInContext(source.slice(start, end), ctx);

  const connectionStart = source.indexOf(
    "function invalidateApprovalConnection("
  );
  const connectionEnd = source.indexOf(
    "window.addEventListener", connectionStart
  );

  assert.ok(connectionStart >= 0 && connectionEnd > connectionStart);
  vm.runInContext(
    source.slice(connectionStart, connectionEnd), ctx
  );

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
    "lastApprovalStatusAt = performance.now() - 11000",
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

// Compact approval UI: grouping and display data.
function createCompactHarness() {
  const ctx = vm.createContext({
    actName: (kind) => ({
      stop_dryer: "Stop the dryer",
      preheat_cooktop: "Preheat the cooktop",
      pause_washer: "Pause the wash"
    })[kind] || kind
  });

  const uiStart = source.indexOf("const APPROVAL_UI =");
  const uiEnd = source.indexOf("const SAVE_KIND", uiStart);

  assert.ok(uiStart >= 0 && uiEnd > uiStart);
  vm.runInContext(source.slice(uiStart, uiEnd), ctx);

  const start = source.indexOf("function groupApprovals(");
  const end = source.indexOf("function approvalCardHtml(", start);

  assert.ok(start >= 0 && end > start);
  vm.runInContext(source.slice(start, end), ctx);

  return ctx;
}

const compact = createCompactHarness();

test("compact UI groups approvals with the same risk", () => {
  const groups = compact.groupApprovals([
    { id: "a", risk_kind: "thermal" },
    { id: "b", risk_kind: "thermal" }
  ]);

  assert.equal(groups.length, 1);
  assert.equal(groups[0].approvals.length, 2);
});

test("compact UI separates different risk types", () => {
  const groups = compact.groupApprovals([
    { id: "a", risk_kind: "thermal" },
    { id: "b", risk_kind: "energy" },
    { id: "c", risk_kind: "thermal" }
  ]);

  assert.equal(groups.length, 2);
  assert.equal(groups[0].kind, "thermal");
  assert.equal(groups[1].kind, "energy");
  assert.equal(groups[0].approvals[1].id, "c");
});

test("compact UI handles missing risk type", () => {
  const groups = compact.groupApprovals([{ id: "a" }]);
  assert.equal(groups[0].kind, "unknown");
});

test("compact UI handles an empty approval list", () => {
  assert.equal(compact.groupApprovals([]).length, 0);
});

test("compact UI accepts valid risk scores", () => {
  for (const score of [0, 30, 50, 83.5, 100]) {
    assert.equal(compact.validApprovalScore(score), score);
  }
});

test("compact UI rejects invalid risk scores", () => {
  for (const score of [
    null, undefined, -1, 101, NaN, Infinity, "83"
  ]) {
    assert.equal(compact.validApprovalScore(score), null);
  }
});

test("dryer approval includes manual restart warning", () => {
  const data = compact.approvalCardData({
    action_kind: "stop_dryer"
  });

  assert.equal(data.approve, "Stop dryer");
  assert.equal(data.icon, "dryer");
  assert.match(data.warning, /restart/i);
});

test("cooktop approval includes heating safety warning", () => {
  const data = compact.approvalCardData({
    action_kind: "preheat_cooktop"
  });

  assert.equal(data.approve, "Turn on cooktop");
  assert.match(data.warning, /heating starts now/i);
  assert.match(data.warning, /ensure safety/i);
  assert.match(data.warning, /stay nearby/i);
});

test("washer approval includes manual restart warning", () => {
  const data = compact.approvalCardData({
    action_kind: "pause_washer"
  });

  assert.equal(data.approve, "Pause wash");
  assert.match(data.warning, /restart/i);
});

test("compact UI preserves backend recommendation evidence", () => {
  const data = compact.approvalCardData({
    action_kind: "stop_dryer",
    risk_score: 83.5,
    actions: [{
      device_name: "Balcony Dryer",
      reason: "Kitchen temperature is 28.0°C"
    }]
  });

  assert.equal(data.device, "Balcony Dryer");
  assert.equal(data.reason, "Kitchen temperature is 28.0°C");
  assert.equal(data.score, 83.5);
});

test("compact UI does not invent missing evidence", () => {
  const data = compact.approvalCardData({
    action_kind: "stop_dryer"
  });

  assert.equal(data.reason, "");
  assert.equal(data.score, null);
});

test("compact UI handles unknown action types", () => {
  const data = compact.approvalCardData({
    action_kind: "unknown_action",
    question: "Review this request?"
  });

  assert.equal(data.title, "Review this request?");
  assert.equal(data.approve, "Approve");
  assert.equal(data.icon, "default");
});

// Compact approval HTML rendering.
const htmlStart = source.indexOf("function approvalCardHtml(");
const htmlEnd = source.indexOf(
  "function updateApprovalRiskContext(", htmlStart
);

assert.ok(htmlStart >= 0 && htmlEnd > htmlStart);

compact.esc = (value) => String(value).replace(
  /[&<>"']/g,
  (c) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;"
  })[c]
);

compact.ico = (id) => `<svg><use href="#${id}"/></svg>`;

compact.t = (key) => key === "rk" ? {
  thermal: "The kitchen is getting too hot",
  energy: "The house is drawing a lot of power"
} : key;

vm.runInContext(
  source.slice(htmlStart, htmlEnd), compact
);

test("approval HTML preserves individual approval ID", () => {
  const html = compact.approvalCardHtml({
    id: "approval_a",
    action_kind: "stop_dryer"
  });

  assert.match(html, /data-approval-id="approval_a"/);
  assert.equal(
    (html.match(/data-id="approval_a"/g) || []).length,
    2
  );
});

test("approval HTML contains separate answer buttons", () => {
  const html = compact.approvalCardHtml({
    id: "approval_a",
    action_kind: "stop_dryer"
  });

  assert.match(html, /data-answer="yes"/);
  assert.match(html, /data-answer="no"/);
  assert.match(html, /Decline/);
  assert.match(html, /Stop dryer/);
});

test("approval HTML keeps safety warning outside details", () => {
  const html = compact.approvalCardHtml({
    id: "approval_a",
    action_kind: "preheat_cooktop"
  });

  const warningIndex = html.indexOf(
    "Heating starts now. Ensure safety and stay nearby."
  );
  const detailsIndex = html.indexOf("<details");

  assert.ok(warningIndex >= 0);
  assert.ok(detailsIndex >= 0);
  assert.ok(warningIndex < detailsIndex);
});

test("approval HTML includes expandable evidence", () => {
  const html = compact.approvalCardHtml({
    id: "approval_a",
    action_kind: "stop_dryer",
    risk_score: 83,
    actions: [{ reason: "Kitchen at 28°C" }]
  });

  assert.match(html, /<details/);
  assert.match(html, /aria-label="Why\? Stop the dryer"/);
  assert.match(html, /Kitchen at 28°C/);
  assert.match(html, /Risk score when proposed: 83\/100/);
});

test("approval HTML escapes recommendation evidence", () => {
  const html = compact.approvalCardHtml({
    id: "approval_a",
    action_kind: "stop_dryer",
    actions: [{ reason: "<script>alert(1)</script>" }]
  });

  assert.ok(!html.includes("<script>"));
  assert.match(html, /&lt;script&gt;/);
});

test("approval HTML displays missing evidence safely", () => {
  const html = compact.approvalCardHtml({
    id: "approval_a",
    action_kind: "pause_washer"
  });

  assert.match(html, /evidence is unavailable/);
  assert.ok(!html.includes("Risk score when proposed"));
});

test("approval HTML uses the correct device icon", () => {
  for (const [action, icon] of [
    ["stop_dryer", "i-dryer"],
    ["preheat_cooktop", "i-cooktop"],
    ["pause_washer", "i-washer"]
  ]) {
    const html = compact.approvalCardHtml({
      id: "approval_a",
      action_kind: action
    });

    assert.ok(html.includes(`href="#${icon}"`));
  }
});

test("approval group HTML preserves separate requests", () => {
  const html = compact.approvalGroupHtml({
    kind: "thermal",
    approvals: [
      { id: "a", action_kind: "stop_dryer" },
      { id: "b", action_kind: "preheat_cooktop" }
    ]
  });

  assert.match(html, /data-risk-score="thermal"/);
  assert.match(html, /2 requests/);
  assert.match(html, /data-approval-id="a"/);
  assert.match(html, /data-approval-id="b"/);
});

// Compact approval UI: live risk context.
function createRiskContextHarness(risks, fresh = true) {
  function element(dataset = {}) {
    return {
      dataset,
      textContent: "",
      className: "",
      children: [],
      attributes: {},
      setAttribute(name, value) {
        this.attributes[name] = value;
      },
      replaceChildren(...children) {
        this.children = children;
      }
    };
  }

  const kinds = ["thermal", "energy"];

  const scores = kinds.map(
    kind => element({ riskScore: kind })
  );

  const contexts = kinds.map(
    kind => element({ riskContext: kind })
  );

  const sheet = {
    querySelectorAll(selector) {
      if (selector === "[data-risk-score]") return scores;
      if (selector === "[data-risk-context]") return contexts;
      return [];
    }
  };

  const ctx = vm.createContext({
    pro: {
      risks,
      appliances: { dryer: { power: true } }
    },
    approvalStatusFresh: () => fresh,
    validApprovalScore: compact.validApprovalScore,
    document: {
      createElement: () => element()
    }
  });

  const start = source.indexOf(
    "function updateApprovalRiskContext("
  );
  const end = source.indexOf(
    "function renderSheet()", start
  );

  assert.ok(start >= 0 && end > start);
  vm.runInContext(source.slice(start, end), ctx);

  function update() {
    ctx.updateApprovalRiskContext(
      sheet,
      kinds.map(kind => ({ kind }))
    );
  }

  update();

  return { ctx, scores, contexts, update };
}

test("live context displays current risk scores", () => {
  const h = createRiskContextHarness({
    thermal: { score: 83.4 },
    energy: { score: 42 }
  });

  assert.equal(h.scores[0].textContent, "83");
  assert.equal(h.scores[1].textContent, "42");
});

test("live context uses correct risk levels", () => {
  const h = createRiskContextHarness({
    thermal: { score: 83 },
    energy: { score: 42 }
  });

  assert.equal(h.scores[0].dataset.level, "danger");
  assert.equal(h.scores[1].dataset.level, "warn");
});

test("live context handles low risk scores", () => {
  const h = createRiskContextHarness({
    thermal: { score: 15 }
  });

  assert.equal(h.scores[0].dataset.level, "calm");
});

test("live context hides stale risk information", () => {
  const h = createRiskContextHarness({
    thermal: {
      score: 83,
      drivers: { kitchen_temp: 28 }
    }
  }, false);

  assert.equal(h.scores[0].textContent, "--");
  assert.equal(h.scores[0].dataset.level, "unknown");
  assert.equal(h.contexts[0].children.length, 1);
});

test("live context does not invent missing scores", () => {
  const h = createRiskContextHarness({});

  assert.equal(h.scores[0].textContent, "--");
  assert.equal(h.scores[1].textContent, "--");
});

test("live context separates thermal and energy drivers", () => {
  const h = createRiskContextHarness({
    thermal: {
      score: 83,
      drivers: {
        kitchen_temp: 28,
        cooking_scheduled_in_min: 20
      }
    },
    energy: {
      score: 65,
      drivers: { total_load_w: 3200 }
    }
  });

  const thermal = h.contexts[0].children
    .map(x => x.textContent).join(" ");

  const energy = h.contexts[1].children
    .map(x => x.textContent).join(" ");

  assert.match(thermal, /Kitchen 28.0/);
  assert.match(thermal, /Dryer running/);
  assert.match(thermal, /Cooking in 20 min/);
  assert.match(energy, /3.2 kW now/);

  assert.ok(!energy.includes("Dryer running"));
  assert.ok(!thermal.includes("3.2 kW now"));
});

test("live context updates when risk scores change", () => {
  const h = createRiskContextHarness({
    thermal: { score: 83 }
  });

  h.ctx.pro.risks.thermal.score = 25;
  h.update();

  assert.equal(h.scores[0].textContent, "25");
  assert.equal(h.scores[0].dataset.level, "calm");
});

test("live context includes accessible risk score labels", () => {
  const h = createRiskContextHarness({
    thermal: { score: 83 }
  });

  assert.equal(
    h.scores[0].attributes["aria-label"],
    "Current risk score 83 out of 100. High risk."
  );
});

// Accessibility: risk levels and action labels.

test("accessibility displays high risk as text", () => {
  const h = createRiskContextHarness({
    thermal: { score: 83 }
  });

  assert.match(
    h.contexts[0].children[0].textContent,
    /High/
  );
});

test("accessibility displays moderate risk as text", () => {
  const h = createRiskContextHarness({
    thermal: { score: 42 }
  });

  assert.match(
    h.contexts[0].children[0].textContent,
    /Moderate/
  );
});

test("accessibility displays low risk as text", () => {
  const h = createRiskContextHarness({
    thermal: { score: 15 }
  });

  assert.match(
    h.contexts[0].children[0].textContent,
    /Low/
  );
});

test("accessibility identifies unavailable risk information", () => {
  const h = createRiskContextHarness({
    thermal: { score: 83 }
  }, false);

  assert.equal(
    h.contexts[0].children[0].textContent,
    "Current risk unavailable"
  );

  assert.equal(
    h.scores[0].attributes["aria-label"],
    "Current risk score unavailable"
  );
});

test("accessibility preserves risk level thresholds", () => {
  for (const [score, level, label] of [
    [0, "calm", "Low"],
    [29, "calm", "Low"],
    [30, "warn", "Moderate"],
    [49, "warn", "Moderate"],
    [50, "danger", "High"],
    [100, "danger", "High"]
  ]) {
    const h = createRiskContextHarness({
      thermal: { score }
    });

    assert.equal(h.scores[0].dataset.level, level);

    assert.ok(
      h.contexts[0].children[0].textContent.includes(label)
    );
  }
});

test("accessibility provides action-specific button labels", () => {
  const html = compact.approvalCardHtml({
    id: "approval_a",
    action_kind: "stop_dryer",
    actions: [
      { device_name: "Balcony Dryer" }
    ]
  });

  assert.match(
    html,
    /aria-label="Decline: Stop the dryer"/
  );

  assert.match(
    html,
    /aria-label="Stop dryer — Balcony Dryer"/
  );

  assert.match(
    html,
    /aria-label="Why\? Stop the dryer"/
  );
});

test("accessibility distinguishes individual approval actions", () => {
  const html = compact.approvalGroupHtml({
    kind: "thermal",
    approvals: [
      { id: "a", action_kind: "stop_dryer" },
      { id: "b", action_kind: "preheat_cooktop" }
    ]
  });

  assert.match(
    html,
    /aria-label="Decline: Stop the dryer"/
  );

  assert.match(
    html,
    /aria-label="Decline: Preheat the cooktop"/
  );

  assert.match(
    html,
    /aria-label="Why\? Stop the dryer"/
  );

  assert.match(
    html,
    /aria-label="Why\? Preheat the cooktop"/
  );
});

// Accessibility: keyboard focus management.

function createApprovalFocusHarness() {
  const document = {
    activeElement: null,
    querySelector(selector) {
      return selector === ".tabbar button.on"
        ? currentTab : null;
    }
  };

  function focusable(properties = {}) {
    return {
      disabled: false,
      dataset: {},
      ...properties,
      focus() {
        document.activeElement = this;
      }
    };
  }

  const currentTab = focusable();
  const outside = focusable();
  const toggle = focusable({
    id: "approvalPanelToggle"
  });

  function createRow(id) {
    const row = {
      dataset: { approvalId: id }
    };

    function control(type, answer) {
      return focusable({
        dataset: { answer },
        closest(selector) {
          return selector === "[data-approval-id]"
            ? row : null;
        },
        matches(selector) {
          return selector === type;
        }
      });
    }

    row.yes = control("button[data-answer]", "yes");
    row.no = control("button[data-answer]", "no");
    row.details = control("summary");

    row.querySelectorAll = selector =>
      selector === "button[data-answer]"
        ? [row.no, row.yes] : [];

    row.querySelector = selector =>
      selector === "summary" ? row.details : null;

    return row;
  }

  const first = createRow("approval_a");
  const second = createRow("approval_b");
  const rows = [first, second];

  const sheet = focusable({
    hidden: false,

    contains(element) {
      return element === this ||
        element === toggle ||
        rows.some(row =>
          [row.yes, row.no, row.details].includes(element)
        );
    },

    querySelectorAll(selector) {
      return selector === "[data-approval-id]"
        ? rows : [];
    },

    querySelector(selector) {
      return selector === "#approvalPanelToggle"
        ? toggle : null;
    },

    closest() {
      return null;
    }
  });

  const ctx = vm.createContext({
    document,
    approvalPanelCollapsed: false
  });

  const start = source.indexOf(
    "function captureApprovalFocus("
  );

  const end = source.indexOf(
    "const approvalAnnouncementStates", start
  );

  assert.ok(start >= 0 && end > start);

  vm.runInContext(source.slice(start, end), ctx);

  return {
    ctx, document, sheet, rows,
    first, second, outside, currentTab, toggle,
    createRow
  };
}

test("focus capture ignores elements outside approval sheet", () => {
  const h = createApprovalFocusHarness();

  h.outside.focus();

  const saved = h.ctx.captureApprovalFocus(h.sheet);

  assert.equal(saved, null);

  h.ctx.restoreApprovalFocus(h.sheet, saved);

  assert.equal(h.document.activeElement, h.outside);
});

test("focus capture identifies the exact approval action", () => {
  const h = createApprovalFocusHarness();

  h.first.yes.focus();

  const saved = h.ctx.captureApprovalFocus(h.sheet);

  assert.equal(saved.type, "answer");
  assert.equal(saved.id, "approval_a");
  assert.equal(saved.answer, "yes");
});

test("focus restores the same action after card replacement", () => {
  const h = createApprovalFocusHarness();

  h.first.yes.focus();

  const saved = h.ctx.captureApprovalFocus(h.sheet);

  const replacement = h.createRow("approval_a");
  h.rows[0] = replacement;

  h.outside.focus();

  h.ctx.restoreApprovalFocus(h.sheet, saved);

  assert.equal(
    h.document.activeElement,
    replacement.yes
  );
});

test("focus restores the decline button without selecting approve", () => {
  const h = createApprovalFocusHarness();

  h.first.no.focus();

  const saved = h.ctx.captureApprovalFocus(h.sheet);

  h.outside.focus();

  h.ctx.restoreApprovalFocus(h.sheet, saved);

  assert.equal(h.document.activeElement, h.first.no);
});

test("focus restores the recommendation details control", () => {
  const h = createApprovalFocusHarness();

  h.first.details.focus();

  const saved = h.ctx.captureApprovalFocus(h.sheet);

  h.outside.focus();

  h.ctx.restoreApprovalFocus(h.sheet, saved);

  assert.equal(
    h.document.activeElement,
    h.first.details
  );
});

test("focus falls back to toggle when approval button is disabled", () => {
  const h = createApprovalFocusHarness();

  h.first.yes.focus();

  const saved = h.ctx.captureApprovalFocus(h.sheet);

  h.first.yes.disabled = true;

  h.ctx.restoreApprovalFocus(h.sheet, saved);

  assert.equal(h.document.activeElement, h.toggle);
});

test("focus never selects another approval when a request disappears", () => {
  const h = createApprovalFocusHarness();

  h.first.yes.focus();

  const saved = h.ctx.captureApprovalFocus(h.sheet);

  h.rows.shift();

  h.ctx.restoreApprovalFocus(h.sheet, saved);

  assert.equal(h.document.activeElement, h.toggle);

  assert.notEqual(
    h.document.activeElement,
    h.second.yes
  );
});

test("focus returns to current tab when approval sheet closes", () => {
  const h = createApprovalFocusHarness();

  h.first.yes.focus();

  const saved = h.ctx.captureApprovalFocus(h.sheet);

  h.sheet.hidden = true;
  h.rows.length = 0;

  h.ctx.restoreApprovalFocus(h.sheet, saved);

  assert.equal(
    h.document.activeElement,
    h.currentTab
  );
});

// Accessibility: approval state announcements.

function createAnnouncementHarness() {
  const messages = [];
  let currentText = "";

  const region = {
    get textContent() {
      return currentText;
    },
    set textContent(value) {
      currentText = value;
      messages.push(value);
    }
  };

  const labels = {
    askProcessing: "Processing your answer...",
    askConnectionLost: "Connection unavailable.",
    askStatusStale: "Approval status is outdated.",
    askExpired: "This request has expired.",
    askInvalid: "Invalid approval deadline.",
    askUncertain: "Could not verify your answer."
  };

  const ctx = vm.createContext({
    document: {
      getElementById(id) {
        return id === "approvalAnnouncements"
          ? region : null;
      }
    },
    approvalCardData: compact.approvalCardData,
    t: key => labels[key] || key
  });

  const start = source.indexOf(
    "const approvalAnnouncementStates"
  );

  const end = source.indexOf(
    "function renderSheet()", start
  );

  assert.ok(start >= 0 && end > start);

  vm.runInContext(source.slice(start, end), ctx);

  const dryer = {
    id: "approval_a",
    action_kind: "stop_dryer"
  };

  const cooktop = {
    id: "approval_b",
    action_kind: "preheat_cooktop"
  };

  function update(list, states) {
    ctx.updateApprovalAnnouncements(
      list, new Map(states)
    );
  }

  return {
    region, messages, dryer, cooktop, update
  };
}

test("announcements identify new approval requests", () => {
  const h = createAnnouncementHarness();

  h.update([h.dryer], [
    ["approval_a", "active"]
  ]);

  assert.match(
    h.region.textContent,
    /Stop the dryer: Approval required/
  );
});

test("announcements do not repeat during countdown updates", () => {
  const h = createAnnouncementHarness();

  for (let i = 0; i < 10; i++) {
    h.update([h.dryer], [
      ["approval_a", "active"]
    ]);
  }

  assert.equal(h.messages.length, 1);
});

test("announcements report approval processing once", () => {
  const h = createAnnouncementHarness();

  h.update([h.dryer], [
    ["approval_a", "active"]
  ]);

  for (let i = 0; i < 5; i++) {
    h.update([h.dryer], [
      ["approval_a", "askProcessing"]
    ]);
  }

  assert.equal(h.messages.length, 2);

  assert.match(
    h.region.textContent,
    /Processing your answer/
  );
});

test("announcements report connection loss and recovery", () => {
  const h = createAnnouncementHarness();

  h.update([h.dryer], [
    ["approval_a", "active"]
  ]);

  h.update([h.dryer], [
    ["approval_a", "askConnectionLost"]
  ]);

  assert.match(
    h.region.textContent,
    /Connection unavailable/
  );

  h.update([h.dryer], [
    ["approval_a", "active"]
  ]);

  assert.match(
    h.region.textContent,
    /Approval status restored/
  );

  assert.equal(h.messages.length, 3);
});

test("announcements report stale status and recovery", () => {
  const h = createAnnouncementHarness();

  h.update([h.dryer], [
    ["approval_a", "askStatusStale"]
  ]);

  assert.match(
    h.region.textContent,
    /Approval status is outdated/
  );

  h.update([h.dryer], [
    ["approval_a", "active"]
  ]);

  assert.match(
    h.region.textContent,
    /Approval status restored/
  );
});

test("announcements report unavailable approval states", () => {
  for (const [state, expected] of [
    ["askExpired", /request has expired/],
    ["askInvalid", /Invalid approval deadline/],
    ["askUncertain", /Could not verify your answer/]
  ]) {
    const h = createAnnouncementHarness();

    h.update([h.dryer], [
      ["approval_a", state]
    ]);

    assert.match(
      h.region.textContent, expected
    );
  }
});

test("announcements distinguish simultaneous approval requests", () => {
  const h = createAnnouncementHarness();

  h.update([h.dryer, h.cooktop], [
    ["approval_a", "active"],
    ["approval_b", "active"]
  ]);

  assert.match(
    h.region.textContent,
    /Stop the dryer: Approval required/
  );

  assert.match(
    h.region.textContent,
    /Preheat the cooktop: Approval required/
  );
});

test("announcements reset after pending requests are removed", () => {
  const h = createAnnouncementHarness();

  h.update([h.dryer], [
    ["approval_a", "active"]
  ]);

  h.update([], []);

  assert.equal(h.region.textContent, "");

  h.update([h.dryer], [
    ["approval_a", "active"]
  ]);

  assert.match(
    h.region.textContent,
    /Stop the dryer: Approval required/
  );
});

test("Approval clock advances using monotonic elapsed time", () => {
  const ctx = vm.createContext({});
  loadApprovalStatus(ctx);
  ctx.approvalApi = (...args) => ctx.api(...args);

  vm.runInContext(`
    approvalServerTimeMs = 100000;
    approvalClockAt = 5000;
  `, ctx);

  assert.equal(ctx.approvalServerNow(8000), 103000);
});

test("Approval clock rejects missing server time", () => {
  const ctx = vm.createContext({});
  loadApprovalStatus(ctx);
  ctx.approvalApi = (...args) => ctx.api(...args);

  vm.runInContext(`
    approvalServerTimeMs = null;
  `, ctx);

  assert.ok(Number.isNaN(ctx.approvalServerNow()));
});

test("Approval clock rejects missing clock anchor", () => {
  const ctx = vm.createContext({});
  loadApprovalStatus(ctx);
  ctx.approvalApi = (...args) => ctx.api(...args);

  vm.runInContext(`
    approvalClockAt = null;
  `, ctx);

  assert.ok(Number.isNaN(ctx.approvalServerNow()));
});

test("Approval clock rejects negative elapsed time", () => {
  const ctx = vm.createContext({});
  loadApprovalStatus(ctx);
  ctx.approvalApi = (...args) => ctx.api(...args);

  vm.runInContext(`
    approvalServerTimeMs = 100000;
    approvalClockAt = 5000;
  `, ctx);

  assert.ok(Number.isNaN(ctx.approvalServerNow(4000)));
});

test("Offline browser blocks approval despite fresh status", () => {
  const ctx = vm.createContext({
    navigator: { onLine: false }
  });
  loadApprovalStatus(ctx);
  ctx.approvalApi = (...args) => ctx.api(...args);

  assert.equal(ctx.approvalStatusFresh(), false);
});

test("Reconnection alone does not restore approval eligibility", () => {
  const ctx = vm.createContext({
    navigator: { onLine: true }
  });
  loadApprovalStatus(ctx);
  ctx.approvalApi = (...args) => ctx.api(...args);

  vm.runInContext(`
    approvalStatusHealthy = false;
    lastApprovalStatusAt = null;
  `, ctx);

  assert.equal(ctx.approvalStatusFresh(), false);
});

test("Offline invalidation clears approval clock and status", () => {
  const ctx = vm.createContext({
    refreshSequence: 5,
    lastAppliedRefresh: 3,
    renderSheet: () => {}
  });
  loadApprovalStatus(ctx);
  ctx.approvalApi = (...args) => ctx.api(...args);

  const start = source.indexOf(
    "function invalidateApprovalConnection("
  );
  const end = source.indexOf(
    "window.addEventListener", start
  );

  assert.ok(start >= 0 && end > start);
  vm.runInContext(source.slice(start, end), ctx);

  ctx.invalidateApprovalConnection();

  assert.equal(ctx.approvalStatusFresh(), false);
  assert.ok(Number.isNaN(ctx.approvalServerNow()));
  assert.equal(ctx.refreshSequence, 6);
  assert.equal(ctx.lastAppliedRefresh, 6);
});

function createApprovalTimeoutHarness(apiHandler) {
  let timeoutCallback;
  const delays = [];
  const cleared = [];

  const ctx = vm.createContext({
    AbortController,
    api: apiHandler,
    setTimeout: (callback, delay) => {
      timeoutCallback = callback;
      delays.push(delay);
      return 1;
    },
    clearTimeout: id => cleared.push(id)
  });

  const start = source.indexOf(
    "const APPROVAL_REQUEST_TIMEOUT_MS"
  );
  const end = source.indexOf(
    "function toast(", start
  );

  assert.ok(start >= 0 && end > start);
  vm.runInContext(source.slice(start, end), ctx);

  return {
    ctx, delays, cleared,
    timeout: () => timeoutCallback()
  };
}

test("Approval API clears timer after successful response", async () => {
  const h = createApprovalTimeoutHarness(
    async () => ({ ok: true })
  );

  const result = await h.ctx.approvalApi("/test");

  assert.equal(result.ok, true);
  assert.deepEqual(h.delays, [10000]);
  assert.deepEqual(h.cleared, [1]);
});

test("Approval API aborts timed-out request without retry", async () => {
  let calls = 0;
  let signal;

  const h = createApprovalTimeoutHarness(
    (url, options) => {
      calls++;
      signal = options.signal;

      return new Promise((resolve, reject) => {
        signal.addEventListener("abort", () => {
          reject(new Error("Request aborted"));
        });
      });
    }
  );

  const pending = h.ctx.approvalApi("/test");
  const rejected = assert.rejects(
    pending, /Request aborted/
  );

  h.timeout();
  await rejected;

  assert.equal(signal.aborted, true);
  assert.equal(calls, 1);
  assert.deepEqual(h.cleared, [1]);
});

test("Approval API clears timer after network failure", async () => {
  const h = createApprovalTimeoutHarness(
    async () => {
      throw new Error("Network failure");
    }
  );

  await assert.rejects(
    h.ctx.approvalApi("/test"), /Network failure/
  );

  assert.deepEqual(h.cleared, [1]);
});

// Collapsible top approval panel.

function createApprovalPanelHarness() {
  const ctx = vm.createContext({
    approvalStatusHealthy: true,
    approvalStatusFresh: () => true,
    approvalDeadline: a => a.deadline,
    t: key => key
  });

  const start = source.indexOf(
    "let approvalPanelCollapsed = false;"
  );
  const end = source.indexOf(
    "function renderSheet()", start
  );

  assert.ok(start >= 0 && end > start);
  vm.runInContext(source.slice(start, end), ctx);

  return {
    ctx,
    sync: list => ctx.syncApprovalPanelState(list),
    collapse: () => vm.runInContext(
      "approvalPanelCollapsed = true", ctx
    ),
    collapsed: () => vm.runInContext(
      "approvalPanelCollapsed", ctx
    )
  };
}

test("approval panel initially expands for a new request", () => {
  const h = createApprovalPanelHarness();
  h.sync([{ id: "a" }]);
  assert.equal(h.collapsed(), false);
});

test("approval panel stays collapsed across refreshes", () => {
  const h = createApprovalPanelHarness();
  h.sync([{ id: "a" }]);
  h.collapse();
  h.sync([{ id: "a" }]);
  h.sync([{ id: "a" }]);
  assert.equal(h.collapsed(), true);
});

test("new approval automatically expands the panel", () => {
  const h = createApprovalPanelHarness();
  h.sync([{ id: "a" }]);
  h.collapse();
  h.sync([{ id: "a" }, { id: "b" }]);
  assert.equal(h.collapsed(), false);
});

test("removing one request preserves collapsed state", () => {
  const h = createApprovalPanelHarness();
  h.sync([{ id: "a" }, { id: "b" }]);
  h.collapse();
  h.sync([{ id: "b" }]);
  assert.equal(h.collapsed(), true);
});

test("empty approval queue resets collapsed state", () => {
  const h = createApprovalPanelHarness();
  h.sync([{ id: "a" }]);
  h.collapse();
  h.sync([]);
  assert.equal(h.collapsed(), false);
});

test("approval summary displays nearest expiry", () => {
  const h = createApprovalPanelHarness();
  const result = h.ctx.approvalPanelSummary([
    { deadline: { state: "active", seconds: 272 } },
    { deadline: { state: "active", seconds: 305 } }
  ]);
  assert.equal(result, "Next expiry in 4:32");
});

test("approval summary warns when status is stale", () => {
  const h = createApprovalPanelHarness();
  h.ctx.approvalStatusFresh = () => false;
  assert.equal(
    h.ctx.approvalPanelSummary([]),
    "askStatusStale"
  );
});

test("approval summary warns when connection is lost", () => {
  const h = createApprovalPanelHarness();
  h.ctx.approvalStatusFresh = () => false;
  h.ctx.approvalStatusHealthy = false;
  assert.equal(
    h.ctx.approvalPanelSummary([]),
    "askConnectionLost"
  );
});

test("approval summary warns about invalid deadlines", () => {
  const h = createApprovalPanelHarness();
  assert.equal(
    h.ctx.approvalPanelSummary([
      { deadline: { state: "invalid" } }
    ]),
    "askInvalid"
  );
});

test("approval summary warns about expired requests", () => {
  const h = createApprovalPanelHarness();
  assert.equal(
    h.ctx.approvalPanelSummary([
      { deadline: { state: "expired" } }
    ]),
    "askExpired"
  );
});

test("focus restores the approval panel toggle", () => {
  const h = createApprovalFocusHarness();
  h.toggle.focus();
  const saved = h.ctx.captureApprovalFocus(h.sheet);
  assert.equal(saved.type, "toggle");
  h.outside.focus();
  h.ctx.restoreApprovalFocus(h.sheet, saved);
  assert.equal(h.document.activeElement, h.toggle);
});

test("collapsed panel restores focus to visible toggle", () => {
  const h = createApprovalFocusHarness();
  h.first.yes.focus();
  const saved = h.ctx.captureApprovalFocus(h.sheet);
  h.ctx.approvalPanelCollapsed = true;
  h.ctx.restoreApprovalFocus(h.sheet, saved);
  assert.equal(h.document.activeElement, h.toggle);
});

// Approval status message priority.

function loadApprovalMessageState() {
  const ctx = vm.createContext({});
  const start = source.indexOf(
    "function approvalMessageState("
  );
  const end = source.indexOf(
    "function renderSheet()", start
  );

  assert.ok(start >= 0 && end > start);
  vm.runInContext(source.slice(start, end), ctx);

  return ctx.approvalMessageState;
}

test("connection loss takes priority over invalid deadline", () => {
  const state = loadApprovalMessageState();
  assert.equal(
    state(false, false, false, false, { state: "invalid" }),
    "askConnectionLost"
  );
});

test("stale status takes priority over invalid deadline", () => {
  const state = loadApprovalMessageState();
  assert.equal(
    state(false, false, false, true, { state: "invalid" }),
    "askStatusStale"
  );
});

test("connection loss takes priority over expired deadline", () => {
  const state = loadApprovalMessageState();
  assert.equal(
    state(false, false, false, false, { state: "expired" }),
    "askConnectionLost"
  );
});

test("fresh connection reports invalid deadline", () => {
  const state = loadApprovalMessageState();
  assert.equal(
    state(false, false, true, true, { state: "invalid" }),
    "askInvalid"
  );
});

test("fresh connection reports expired deadline", () => {
  const state = loadApprovalMessageState();
  assert.equal(
    state(false, false, true, true, { state: "expired" }),
    "askExpired"
  );
});

test("processing message takes priority over connection loss", () => {
  const state = loadApprovalMessageState();
  assert.equal(
    state(true, false, false, false, { state: "invalid" }),
    "askProcessing"
  );
});

test("uncertain result takes priority over connection loss", () => {
  const state = loadApprovalMessageState();
  assert.equal(
    state(false, true, false, false, { state: "invalid" }),
    "askUncertain"
  );
});

test("fresh connection with valid deadline reports active status", () => {
  const state = loadApprovalMessageState();
  assert.equal(
    state(false, false, true, true, { state: "active" }),
    "active"
  );
});

// Network transition safety regression tests.

test("Offline refresh does not start API requests", async () => {
  let calls = 0;

  const h = createRefreshHarness(async () => {
    return { pending_approvals: [] };
  });

  h.navigator = { onLine: false };
  h.approvalApi = async () => {
    calls++;
    return {};
  };

  assert.equal(await h.refresh(), false);
  assert.equal(calls, 0);
  assert.equal(h.approvalStatusFresh(), false);
});

test("Response arriving offline cannot restore approval status", async () => {
  const pending = [];

  const h = createRefreshHarness(
    () => new Promise(resolve => pending.push(resolve))
  );

  h.navigator = { onLine: true };

  const request = h.refresh();

  h.navigator.onLine = false;

  pending[0]({ pending_approvals: [] });

  assert.equal(await request, false);
  assert.equal(h.approvalStatusFresh(), false);
  assert.equal(h.approvalUncertain.has("approval_test"), true);
});

test("Offline response cannot enable approval after reconnection", async () => {
  const pending = [];

  const h = createRefreshHarness(
    () => new Promise(resolve => pending.push(resolve))
  );

  h.navigator = { onLine: true };

  const request = h.refresh();

  h.navigator.onLine = false;

  pending[0]({
    pending_approvals: [activeApproval()]
  });

  await request;

  h.navigator.onLine = true;

  assert.equal(h.approvalStatusFresh(), false);
});

function loadNetworkEvents(h) {
  const handlers = {};

  h.window = {
    addEventListener: (name, handler) => {
      handlers[name] = handler;
    }
  };

  const start = source.indexOf(
    'window.addEventListener("offline"'
  );
  const end = source.indexOf(
    "try {", start
  );

  assert.ok(start >= 0 && end > start);
  vm.runInContext(source.slice(start, end), h);

  return handlers;
}

test("Offline event invalidates an outstanding refresh", async () => {
  const pending = [];
  const h = createRefreshHarness(
    () => new Promise(resolve => pending.push(resolve))
  );

  h.navigator = { onLine: true };
  const events = loadNetworkEvents(h);
  const request = h.refresh();

  h.navigator.onLine = false;
  events.offline();

  pending[0]({ pending_approvals: [] });

  assert.equal(await request, false);
  assert.equal(h.approvalStatusFresh(), false);
  assert.equal(h.approvalUncertain.has("approval_test"), true);
});

test("Online event requires a fresh server response", async () => {
  const pending = [];
  const h = createRefreshHarness(
    () => new Promise(resolve => pending.push(resolve))
  );

  h.navigator = { onLine: true };
  const events = loadNetworkEvents(h);

  events.online();

  assert.equal(h.approvalStatusFresh(), false);

  pending[0]({ pending_approvals: [activeApproval()] });
  await new Promise(resolve => setImmediate(resolve));

  assert.equal(h.approvalStatusFresh(), true);
});

test("Repeated reconnection rejects responses from older connections", async () => {
  const pending = [];
  const h = createRefreshHarness(
    () => new Promise(resolve => pending.push(resolve))
  );

  h.navigator = { onLine: true };
  const events = loadNetworkEvents(h);

  const older = h.refresh();

  h.navigator.onLine = false;
  events.offline();

  h.navigator.onLine = true;
  events.online();

  h.navigator.onLine = false;
  events.offline();

  h.navigator.onLine = true;
  events.online();

  pending[0]({ pending_approvals: [] });
  pending[1]({ pending_approvals: [] });

  assert.equal(await older, false);
  await new Promise(resolve => setImmediate(resolve));

  assert.equal(h.approvalStatusFresh(), false);
  assert.equal(h.approvalUncertain.has("approval_test"), true);

  pending[2]({ pending_approvals: [activeApproval()] });
  await new Promise(resolve => setImmediate(resolve));

  assert.equal(h.approvalStatusFresh(), true);
  assert.equal(h.approvalUncertain.has("approval_test"), true);
});

// Approval deadline boundary regression tests.

test("Approval is active one millisecond before deadline", () => {
  const result = deadline({
    expires_at: "2026-12-06T12:00:00"
  }, now - 1);

  assert.equal(result.state, "active");
  assert.equal(result.seconds, 1);
});

test("Approval is expired one millisecond after deadline", () => {
  const result = deadline({
    expires_at: "2026-12-06T12:00:00"
  }, now + 1);

  assert.equal(result.state, "expired");
});

test("Click at exact deadline sends no approval request", async () => {
  const h = createClickHarness({
    id: "approval_test",
    expires_at: "2026-12-06T12:00:00"
  }, async () => ({ ok: true }));

  h.ctx.performance = { now: () => 5000 };

  vm.runInContext(`
    approvalStatusHealthy = true;
    lastApprovalStatusAt = 5000;
    approvalServerTimeMs = ${now};
    approvalClockAt = 5000;
  `, h.ctx);

  await h.click("yes");

  assert.equal(h.calls.length, 0);
  assert.ok(h.messages.includes("askExpired"));
});

// Approval timeout integration regression test.

test("Timed-out approval remains uncertain and blocks resubmission", async () => {
  const h = createClickHarness(
    activeApproval(),
    (url, options) => new Promise((resolve, reject) => {
      options.signal.addEventListener("abort", () => {
        reject(new Error("Request aborted"));
      });
    })
  );

  const timeoutHarness = createApprovalTimeoutHarness(
    (...args) => h.ctx.api(...args)
  );

  h.ctx.approvalApi = (...args) =>
    timeoutHarness.ctx.approvalApi(...args);

  const request = h.click("yes");

  assert.equal(h.calls.length, 1);
  assert.equal(
    h.ctx.approvalInFlight.has("approval_test"), true
  );

  timeoutHarness.timeout();
  await request;

  assert.equal(
    h.ctx.approvalInFlight.has("approval_test"), false
  );
  assert.equal(
    h.ctx.approvalUncertain.has("approval_test"), true
  );

  const results = getApprovalResults(h);

  assert.equal(results.length, 1);
  assert.equal(results[0].state, "uncertain");
  assert.ok(h.messages.includes("askUncertain"));
  assert.equal(h.messages.includes("askApproved"), false);

  await h.click("yes");
  await h.click("no");

  assert.equal(h.calls.length, 1);
  assert.deepEqual(timeoutHarness.cleared, [1]);
});

function createReloadHarness(storage) {
  const ctx = vm.createContext({
    approvalInFlight: new Set(),
    approvalUncertain: new Set(),
    sessionStorage: storage
  });

  const start = source.indexOf(
    "const APPROVAL_LOCK_STORAGE_KEY"
  );
  const end = source.indexOf(
    "let refreshSequence", start
  );

  vm.runInContext(source.slice(start, end), ctx);
  return ctx;
}

function createSessionStorage() {
  const values = new Map();

  return {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key)
  };
}

test("In-flight approval lock survives page reload", () => {
  const storage = createSessionStorage();
  const first = createReloadHarness(storage);

  first.approvalInFlight.add("approval_1");
  first.persistApprovalLocks();

  const reloaded = createReloadHarness(storage);

  assert.equal(reloaded.approvalUncertain.has("approval_1"), true);
  assert.equal(reloaded.approvalInFlight.size, 0);
});

test("Uncertain approval lock survives page reload", () => {
  const storage = createSessionStorage();
  const first = createReloadHarness(storage);

  first.approvalUncertain.add("approval_2");
  first.persistApprovalLocks();

  const reloaded = createReloadHarness(storage);

  assert.equal(reloaded.approvalUncertain.has("approval_2"), true);
});

test("Resolved approval lock is removed from storage", () => {
  const storage = createSessionStorage();
  const first = createReloadHarness(storage);

  first.approvalUncertain.add("approval_3");
  first.persistApprovalLocks();

  first.approvalUncertain.delete("approval_3");
  first.persistApprovalLocks();

  const reloaded = createReloadHarness(storage);

  assert.equal(reloaded.approvalUncertain.size, 0);
  assert.equal(storage.getItem("hub.approvalLocks"), null);
});

test("Malformed stored approval locks do not crash UI", () => {
  const storage = createSessionStorage();

  storage.setItem("hub.approvalLocks", "invalid-json");

  const ctx = createReloadHarness(storage);

  assert.equal(ctx.approvalUncertain.size, 0);
});

test("Invalid stored approval IDs are ignored", () => {
  const storage = createSessionStorage();

  storage.setItem(
    "hub.approvalLocks",
    JSON.stringify([null, 123, "", "valid_id"])
  );

  const ctx = createReloadHarness(storage);

  assert.equal(ctx.approvalUncertain.size, 1);
  assert.equal(ctx.approvalUncertain.has("valid_id"), true);
});

test("Storage failure preserves in-memory approval locks", () => {
  const storage = {
    getItem() { throw new Error("Unavailable"); },
    setItem() { throw new Error("Unavailable"); },
    removeItem() { throw new Error("Unavailable"); }
  };

  const ctx = createReloadHarness(storage);

  ctx.approvalInFlight.add("approval_4");

  assert.doesNotThrow(() => ctx.persistApprovalLocks());
  assert.equal(ctx.approvalInFlight.has("approval_4"), true);
});

test("Reloaded approval lock blocks confirm and decline", async () => {
  const storage = createSessionStorage();
  const first = createReloadHarness(storage);
  const approval = activeApproval();

  first.approvalInFlight.add(String(approval.id));
  first.persistApprovalLocks();

  const reloaded = createReloadHarness(storage);
  const h = createClickHarness(approval, async () => ({ ok: true }));

  for (const id of reloaded.approvalUncertain) {
    h.ctx.approvalUncertain.add(id);
  }

  await h.click("yes");
  await h.click("no");

  assert.equal(h.calls.length, 0);
});

test("Restored approval lock survives failed server refresh", async () => {
  const h = createRefreshHarness(async () => {
    throw new Error("network unavailable");
  });

  h.sessionStorage.setItem(
    "hub.approvalLocks",
    JSON.stringify(["approval_test"])
  );

  h.approvalUncertain.clear();
  h.restoreApprovalLocks();

  assert.equal(await h.refresh(), false);
  assert.equal(h.approvalUncertain.has("approval_test"), true);
  assert.notEqual(
    h.sessionStorage.getItem("hub.approvalLocks"), null
  );
});

test("Restored approval remains locked while server reports it pending", async () => {
  const h = createRefreshHarness(async () => ({
    pending_approvals: [activeApproval()]
  }));

  h.sessionStorage.setItem(
    "hub.approvalLocks",
    JSON.stringify(["approval_test"])
  );

  h.approvalUncertain.clear();
  h.restoreApprovalLocks();

  assert.equal(await h.refresh(), true);
  assert.equal(h.approvalUncertain.has("approval_test"), true);
  assert.notEqual(
    h.sessionStorage.getItem("hub.approvalLocks"), null
  );
});

test("Server resolution removes restored approval lock from storage", async () => {
  const h = createRefreshHarness(async () => ({
    pending_approvals: []
  }));

  h.sessionStorage.setItem(
    "hub.approvalLocks",
    JSON.stringify(["approval_test"])
  );

  h.approvalUncertain.clear();
  h.restoreApprovalLocks();

  assert.equal(await h.refresh(), true);
  assert.equal(h.approvalUncertain.size, 0);
  assert.equal(
    h.sessionStorage.getItem("hub.approvalLocks"), null
  );
});
