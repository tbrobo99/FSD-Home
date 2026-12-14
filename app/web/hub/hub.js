/* FSD-Home "hub" interface (v4) — device-card home, rooms, energy, menu.
   Figma: page "★ v4 · Hub Screens (English)". No build step, no framework.
   Every device start goes through the agent's command path, so the energy
   gate (budget, max kW, peak band) answers exactly as it does in chat. */
"use strict";

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const ico = (id, cls = "ic") => `<svg class="${cls}" aria-hidden="true"><use href="#${id}"/></svg>`;

const lang = "en";   // the hub interface is English only
let tab = (location.hash || "#home").slice(1);
let room = "all";
let snap = null, pro = null, budget = null, week = null;
let today = null, auditRows = null;
let savePeriod = "week", actFilter = "all";
let region = "KR";
try { region = localStorage.getItem("hub.region") || "KR"; } catch (_) {}
let lastReply = "";
let serverSkewMs = 0;   // server-local clock minus phone clock (deadlines are server-local)
const approvalInFlight = new Set();
const approvalUncertain = new Set();

const APPROVAL_LOCK_STORAGE_KEY = "hub.approvalLocks";

function restoreApprovalLocks() {
  try {
    const saved = JSON.parse(
      sessionStorage.getItem(APPROVAL_LOCK_STORAGE_KEY) || "[]"
    );
    if (!Array.isArray(saved)) return;
    for (const id of saved) {
      if (typeof id === "string" && id.length > 0) {
        approvalUncertain.add(id);
      }
    }
  } catch (_) {
    // Storage may be unavailable or contain invalid data.
  }
}

function persistApprovalLocks() {
  try {
    const ids = [...new Set([
      ...approvalInFlight,
      ...approvalUncertain
    ])];
    if (ids.length) {
      sessionStorage.setItem(
        APPROVAL_LOCK_STORAGE_KEY, JSON.stringify(ids)
      );
    } else {
      sessionStorage.removeItem(APPROVAL_LOCK_STORAGE_KEY);
    }
  } catch (_) {
    // Keep the in-memory safety locks if storage fails.
  }
}

restoreApprovalLocks();
let refreshSequence = 0;
let lastAppliedRefresh = 0;

// Approval data must be recent before accepting an answer.
const APPROVAL_STATUS_MAX_AGE_MS = 10000;
let approvalStatusHealthy = false;
let lastApprovalStatusAt = null;
let approvalServerTimeMs = null;
let approvalClockAt = null;

function approvalServerNow(now = performance.now()) {
  if (Number.isFinite(approvalServerTimeMs) === false ||
      Number.isFinite(approvalClockAt) === false) {
    return NaN;
  }
  const elapsed = now - approvalClockAt;
  return elapsed >= 0 ? approvalServerTimeMs + elapsed : NaN;
}

function approvalStatusFresh(now = performance.now()) {
  if (typeof navigator !== "undefined" && navigator.onLine === false) return false;
  if (!approvalStatusHealthy ||
      !Number.isFinite(lastApprovalStatusAt)) {
    return false;
  }

  const age = now - lastApprovalStatusAt;
  return age >= 0 && age < APPROVAL_STATUS_MAX_AGE_MS;
}


// Session-only approval feedback, separate from the audit trail.
const MAX_APPROVAL_RESULTS = 3;
const approvalResults = [];

function renderApprovalResults() {
  const panel = document.getElementById("approvalResults");
  const list = document.getElementById("approvalResultsList");

  if (!panel || !list) return;

  list.replaceChildren();

  for (const result of approvalResults) {
    const item = document.createElement("div");
    item.className = "approval-result";
    item.dataset.state = result.state;

    const fields = [
      ["approval-result-title", result.title],
      ["approval-result-question", result.question],
      ["approval-result-message", result.message],
      ["approval-result-time", result.time]
    ];

    for (const [className, value] of fields) {
      const element = document.createElement("div");
      element.className = className;
      element.textContent = value;
      item.appendChild(element);
    }

    list.appendChild(item);
  }

  panel.hidden = approvalResults.length === 0;
}

function recordApprovalResult(approval, state, message) {
  const titles = {
    approved: "Approval processed",
    declined: "Request declined",
    blocked: "Action blocked",
    expired: "Request expired",
    uncertain: "Result unverified"
  };

  approvalResults.unshift({
    id: String(approval.id),
    state,
    title: titles[state] || titles.uncertain,
    question: t("q")[approval.action_kind] ||
      approval.question || approval.action_kind ||
      "Approval request",
    message: String(message),
    time: new Date().toLocaleTimeString("en-US")
  });

  approvalResults.length = Math.min(
    approvalResults.length,
    MAX_APPROVAL_RESULTS
  );

  renderApprovalResults();
}

function showApprovalResult(approval, state, message, ms = 6500) {
  toast(message, ms);
  recordApprovalResult(approval, state, message);
}

function clearApprovalResults() {
  approvalResults.length = 0;
  renderApprovalResults();
}

function approvalDeadline(approval, now = approvalServerNow()) {
  const raw = approval && approval.expires_at;

  if (typeof raw !== "string" || !raw.trim()) {
    return { state: "invalid", seconds: 0 };
  }

  const match = raw.match(
    /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,6})?$/
  );

  if (!match) {
    return { state: "invalid", seconds: 0 };
  }

  const [, y, mo, d, h, mi, s] = match.map(Number);
  const leap = y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30,
                31, 31, 30, 31, 30, 31];

  if (y < 1 || mo < 1 || mo > 12 ||
      d < 1 || d > days[mo - 1] ||
      h > 23 || mi > 59 || s > 59) {
    return { state: "invalid", seconds: 0 };
  }

  const deadline = Date.parse(raw + "Z");

  if (!Number.isFinite(deadline) || !Number.isFinite(now)) {
    return { state: "invalid", seconds: 0 };
  }

  const remaining = deadline - now;

  if (remaining <= 0) {
    return { state: "expired", seconds: 0 };
  }

  return {
    state: "active",
    seconds: Math.ceil(remaining / 1000)
  };
}


const T = {
  en: {
    "tab.home": "Home", "tab.devices": "Devices", "tab.energy": "Energy", "tab.activity": "Activity", "tab.menu": "Menu",
    home: "My Home", devices: "Devices", energy: "Energy", activity: "Activity", menu: "Menu",
    justNow: "Just now", quiet: (m) => `Quiet ${m} min`, region: "Country / region",
    savedTitle: "What the house saved", today: "Today", thisWeek: "This week",
    kwhSaved: "kWh saved", offBill: "off the bill", co2Avoided: "kg CO₂ avoided",
    shifted: (k) => `${k} kWh moved off the peak`, moldN: (n) => `Mold prevented ${n}×`,
    noneSaved: "Nothing saved yet in this period.",
    noTou: "No common time-of-use rate here, so moving a load saves no money.",
    saveNote: (p, src, f, csrc) => `Estimate from executed actions · ${p}/kWh (${src}) · ${f} kg CO₂/kWh (${csrc})`,
    timeline: "What the house did", locked: "Can't be edited", fAll: "All", fAsked: "Asked you", fDone: "Done",
    empty: "Nothing recorded yet.",
    calm: "All cozy at home", calmSub: "FSD checks the house every second",
    watch: "Keeping an eye on it", act: "The house is handling it",
    mold: "Mold", thermal: "Kitchen", heat: "Heat", power: "Power",
    map: "Home map", fav: "Favorites", all: "All",
    month: "Electricity this month", now: "Now", limit: "limit", peak: "peak rate", offpeak: "off-peak",
    on: "On", off: "Off", offline: "Offline", scheduled: "scheduled",
    usage: "Used", cost: "Estimated cost", left: "Budget left", maxkw: "Max power limit",
    budgetPh: "Monthly budget (kWh)", setBudget: "Set budget", badBudget: "Enter a number between 0.01 and 100000 kWh",
    maxkwNote: "A washer, dryer or dishwasher that would go over the limit is booked for later instead of started. Cooling, the fridge and air cleaning are never limited.",
    setLimit: "Set limit", limitOff: "No limit", jobs: "Booked", noJobs: "Nothing booked",
    savings: "Saved this week", estimate: "estimate", money: "Money", kwh: "Energy",
    decisions: "Recent decisions", noDecisions: "No decisions yet",
    talk: "Talk to your home", talkPh: "e.g. turn on the dryer", send: "Send",
    language: "Language", demo: "Demo situations", activity: "Activity", classic: "Other screens",
    askNo: "No", askYes: "Yes", askNote: (s) => `No answer in ${s}? Nothing changes.`,
    askProcessing: "Processing your answer...",
    askConnectionLost: "Connection unavailable. Please wait for reconnection.",
    askStatusStale: "Approval status is outdated. Waiting for an update.",
    askApproved: "Approval processed successfully.",
    askDeclined: "Request declined. No action authorized.",
    askBlocked: "Action blocked by a safety check.",
    askBlockedReason: (reason) => `Action blocked: ${reason}`,
    askAuditBlocked: "Action blocked because the audit trail could not be written.",

    askExpired: "This request has expired.",
    askInvalid: "Invalid approval deadline. Approval unavailable.",
    askUncertain: "Could not verify your answer. Check the current status.",
    askChecking: "Checking request status...",
    askRemaining: (s) => `Time remaining: ${s}`,
    askTitle: "Your home needs an answer", spare: (k) => `${k} kW spare`, over: "over the limit",
    sc: { idle: "Normal", mold: "Wet washer", oven: "Dryer + dinner soon", heatwave: "Hot night", peak: "Peak rate" },
    rooms: { "Living Room": "Living room", Kitchen: "Kitchen", Bedroom: "Bedroom", Balcony: "Balcony" },
    cool: "cool", sent: "Sent", failed: "Could not reach the house",
    q: { stop_dryer: "Stop the dryer now?", preheat_cooktop: "Preheat the cooktop?", pause_washer: "Pause the wash until the peak ends?" },
    rk: { thermal: "The kitchen is getting too hot", mold: "The washer is trapping moisture", heat_health: "A room is too hot", energy: "The house is drawing a lot of power" },
    tg: { kitchen: (v) => `Kitchen ${v}°`, dryer: "Dryer running", cook: (m) => `Cooking in ${m} min`, load: (v) => `${v} kW now` },
  },
};
const t = (k) => (T.en[k] !== undefined ? T.en[k] : k);

/* What each whitelisted action is called, and how it reads once done. */
const ACTION = {
  advice_ac_warmer: ["Set the cooling warmer", "Cooling set to 26° (saving idea)"],
  advice_ac_off_away: ["Switch the AC off while away", "AC off while nobody is home (saving idea)"],
  advice_dehumidifier_off: ["Switch the dehumidifier off", "Dehumidifier off, no mold risk (saving idea)"],
  advice_pause_and_book: ["Pause a chore until after the peak", "Chore paused until after the peak (saving idea)"],
  extreme_eco_ac: ["Ease the AC to 26° (Extreme saving)", "AC eased to 26° for the peak (Extreme saving)"],
  stop_by_hand_start: ["Switch off a by-hand start", "Switched off to stay under the kW limit"],
  make_room: ["Make room under the kW limit", "Changed to make room under the kW limit"],
  ventilate_washer: ["Air the washer drum", "Washer drum airing"], dehumidifier_on: ["Dehumidifier on", "Dehumidifier on"],
  purifier_on: ["Air purifier on", "Air purifier on"], ventilate_kitchen: ["Range hood on", "Range hood on"],
  precool_kitchen: ["Pre-cool the kitchen", "Kitchen pre-cooling to 24°"], stop_dryer: ["Stop the dryer", "Dryer stopped — restart it whenever you like"],
  preheat_cooktop: ["Preheat the cooktop", "Cooktop preheating for dinner"], cooktop_auto_off: ["Cooktop safety shut-off", "Cooktop switched off for safety"],
  cool_room: ["Cool the room gently", "Room cooling gently to 26°"], eco_ac: ["Raise the AC 2°", "AC raised 2° to save power"],
  pause_washer: ["Pause the wash", "Wash paused — restart it after the peak"],
};
/* Compact Level 2 approval presentation. */
const APPROVAL_UI = {
  eco_ac: {
    icon: "ac",
    approve: "Raise 2°",
    purpose: "Reduce peak-hour power use",
    warning: ""
  },
  stop_dryer: {
    icon: "dryer",
    approve: "Stop dryer",
    purpose: "Reduce heat",
    warning: "Restart the dryer manually."
  },
  preheat_cooktop: {
    icon: "cooktop",
    approve: "Turn on cooktop",
    purpose: "Prepare for cooking",
    warning: "Heating starts now. Ensure safety and stay nearby."
  },
  pause_washer: {
    icon: "washer",
    approve: "Pause wash",
    purpose: "Reduce peak-hour power use",
    warning: "Restart manually after peak hours."
  }
};

const SAVE_KIND = { eco_ac: "AC raised at peak", cooktop_auto_off: "Cooktop auto-off", ventilate_washer: "Washer aired (no tub clean)",
  pause_washer: "Wash moved off peak", stop_dryer: "Dryer paused while cooking" };
const REGIONS = [["KR", "Korea"], ["US", "United States (average)"], ["US-AZ", "Arizona"], ["US-CA", "California"],
  ["US-FL", "Florida"], ["US-NY", "New York"], ["US-TX", "Texas"], ["US-WA", "Washington"], ["GB", "United Kingdom"],
  ["DE", "Germany"], ["FR", "France"], ["ES", "Spain"], ["IT", "Italy"]];
const actName = (k) => (ACTION[k] || [k])[0];

/* Extreme saving: one switch, what it does, and today's share of the budget. */
function extremeCard(e, cap) {
  const on = !!e.extreme;
  const used = Number(e.today_used_kwh || 0), allow = Number(e.today_allowance_kwh || 0);
  const tp = allow > 0 ? Math.min(100, (used / allow) * 100) : 0;
  const peakCap = cap ? `${(cap * 0.7).toFixed(1)} kW at peak (70% of ${cap} kW)` : "70% of your max kW at peak";
  return `<section class="card xs${on ? " on" : ""}">
      <div class="sec"><h2>Extreme saving</h2>
        <button class="switch" type="button" id="extremeToggle" role="switch" aria-checked="${on}" aria-label="Extreme saving"><i></i></button></div>
      <span class="small muted">${on ? "On. The house saves harder:" : "Off. Turn it on to let the house save harder:"}</span>
      <ul class="xs-list"><li>Power limit ${esc(peakCap)}</li><li>No chore left running into the peak</li>
        <li>Cooling not set below 26°</li><li>Chores wait for tomorrow once today’s share is used</li></ul>
      ${on ? `<span class="small muted">Today ${used.toFixed(1)} of ${allow.toFixed(1)} kWh</span>
      <div class="bar ${used > allow ? "over" : tp > 80 ? "warn" : "ok"}"><i style="width:${tp}%"></i></div>` : ""}
      <span class="tiny faint">Never touched: the fridge, air cleaning, cooking, cooling during heat stress, the dehumidifier during a mold risk.</span>
    </section>`;
}
const actDone = (k) => (ACTION[k] || [])[1];
const hhmm = (ts) => String(ts || "").slice(11, 16);
const money = (v, s, digits) => {
  const d = digits != null ? digits : ((s && s.decimals) || 0);
  try { return Number(v || 0).toLocaleString(s && s.locale || "en", { style: "currency", currency: s.currency, currencyDisplay: "narrowSymbol", minimumFractionDigits: d, maximumFractionDigits: d }); }
  catch (_) { return `${(s && s.symbol) || ""}${Number(v || 0).toFixed(d)}`; }
};
const num = (v, d = 1) => Number(v || 0).toLocaleString("en", { maximumFractionDigits: d });
const ICON = { air_conditioner: "i-ac", air_purifier: "i-purifier", range_hood: "i-hood", oven: "i-oven",
  cooktop: "i-cooktop", refrigerator: "i-fridge", washer: "i-washer", dryer: "i-dryer", dehumidifier: "i-dehumid",
  styler: "i-sparkle" };
const ROOMS = ["Living Room", "Kitchen", "Bedroom", "Balcony"];
const FAV = ["ac_living", "washer", "dryer", "purifier"];
const nameOf = (d) => d.name;
const roomOf = (r) => t("rooms")[r] || r;

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, credentials: "same-origin", ...opts });
  if (res.status === 401) { location.href = "/login"; throw new Error("auth"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok && !data.error) data.error = `HTTP ${res.status}`;
  return data;
}

const APPROVAL_REQUEST_TIMEOUT_MS = 10000;

async function approvalApi(path, opts = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), APPROVAL_REQUEST_TIMEOUT_MS);
  try {
    return await api(path, { ...opts, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

function toast(msg, ms = 4200) {
  const el = $("#toast"); el.textContent = msg; el.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => { el.hidden = true; }, ms);
}

/* ---------------- derived state */
const WASHER_OFF_STATES = ["POWER_OFF", "SLEEP", "INITIAL"];
function washerIsOn(s) {
  const r = s && s.run_state;
  if (r) return WASHER_OFF_STATES.indexOf(r) === -1;
  return !!(s && s.power);
}
const WASHER_LABELS = { POWER_OFF: "Off", SLEEP: "Sleeping", INITIAL: "Ready", RESERVED: "Reserved", RUNNING: "Running", RINSE_HOLD: "Rinse hold", PAUSED: "Paused" };
const washerLabel = (r) => WASHER_LABELS[r] || (r ? String(r).toLowerCase() : "Off");
const deviceLabel = (id) => {
  const d = ((snap && snap.devices) || []).find((x) => x.id === id);
  return d ? nameOf(d) : "Device";
};
const jobFor = (id) => ((snap && snap.jobs) || []).find((j) => j.enabled && j.device_id === id && j.next_run_at);
function devStatus(d) {
  const s = d.state || {};
  if (d.online === false) return [t("offline"), ""];
  const job = jobFor(d.id);
  const realWasher = d.real_lg === true && d.type === "washer";
  const isOn = realWasher ? washerIsOn(s) : !!s.power;
  if (!isOn && job) return [`${String(job.next_run_at).slice(11, 16)} ${t("scheduled")}`, "sched"];
  if (!isOn) {
    if (d.type === "washer" && s.run_state) return [washerLabel(s.run_state), ""];
    if (d.type === "washer" && s.state && s.state !== "standby") return [s.state, ""];
    return [t("off"), ""];
  }
  if (d.type === "air_conditioner") return [`${t("on")} · ${t("cool")} ${s.target_temp}°`, ""];
  if (d.type === "refrigerator") return [`${s.fridge_temp}°C`, ""];
  if (d.type === "washer" && s.run_state) return [`${t("on")} · ${washerLabel(s.run_state)}`, ""];
  if (d.type === "washer" && s.state) return [`${t("on")} · ${s.state}`, ""];
  return [t("on"), ""];
}
function riskLevel(score) { return score >= 50 ? "danger" : score >= 30 ? "warn" : ""; }

/* ---------------- render pieces */
function devCard(d) {
  const real = d.real_lg === true || !!(d.state && d.state.real_lg);
  const isWasher = d.type === "washer";
  const realWasher = real && isWasher;
  const s = d.state || {};
  const rcOn = s.remote_control === true;
  const runState = s.run_state;
  const on = realWasher ? washerIsOn(s) : !!s.power;
  const [st, cls] = devStatus(d);
  const badge = real
    ? `<span style="display:inline-block;margin:4px 0 2px;padding:2px 7px;border-radius:10px;background:#eef4ff;color:#2b5fbf;font-size:10px;font-weight:600;letter-spacing:.2px">Real LG ThinQ · Dry-run preview</span>`
    : "";
  const stamp = (real && s.last_updated)
    ? `<span style="display:block;font-size:10px;color:#89909a;margin-top:2px">Last updated ${esc(String(s.last_updated).slice(11, 16))}${s.stale ? " · cached" : ""}</span>` : "";
  // A real washer only accepts control while Remote Control is ON.
  // Keep both controls visibly disabled until a fresh read confirms RC=ON.
  const blocked = d.online === false || (realWasher && !rcOn);
  const ctlDisabled = blocked ? "disabled" : "";
  const ariaDis = blocked ? ' aria-disabled="true"' : "";
  const greyBtn = blocked
    ? "background:#eceff3;color:#a4acb8;border-color:#dde2e8;cursor:not-allowed;opacity:.6;"
    : "";
  const rcLine = realWasher
    ? `<span style="display:block;font-size:10px;margin-top:3px;color:${rcOn ? "#1a7f37" : "#b26a00"}">Remote Control: ${rcOn ? "ON" : "OFF"}</span>`
    : "";
  const rcNote = (realWasher && !rcOn)
    ? `<div style="margin:6px 0 2px;padding:7px 8px;border-radius:8px;background:#fff4e5;color:#8a4b00;font-size:11px;line-height:1.35">Remote Control is OFF on this washer. Press and hold the physical Remote Control button for 3 seconds, then refresh this page to enable the controls.</div>`
    : "";
  const runLine = (realWasher && runState)
    ? `<span style="display:block;font-size:10px;color:#89909a;margin-top:2px">Cycle: ${esc(runState)}</span>` : "";
  const lockedTitle = "Enable Remote Control on the physical washer first";
  const startTitle = (realWasher && !rcOn) ? lockedTitle : "Start the wash program";
  const startBtn = realWasher
    ? `<button class="btn" type="button" data-start="${esc(d.id)}" style="margin-top:6px;padding:5px 10px;font-size:11px;${greyBtn}" ${ctlDisabled}${ariaDis} title="${startTitle}">Start wash program</button>` : "";
  const pwrTitle = (realWasher && !rcOn) ? ` title="${lockedTitle}"` : "";
  return `<div class="dev ${on ? "on" : ""}">
    <div class="dev-top"><span class="dev-ic">${ico(ICON[d.type] || "i-devices")}</span>
      <button class="pwr" type="button" data-power="${esc(d.id)}" aria-pressed="${on}" aria-label="${esc(nameOf(d))} ${on ? t("off") : t("on")}" style="${greyBtn}" ${ctlDisabled}${ariaDis}${pwrTitle}>${ico("i-power")}</button></div>
    <b>${esc(nameOf(d))}</b>${badge}<span class="st ${cls}">${esc(st)}</span>${rcLine}${runLine}${rcNote}${startBtn}${stamp}</div>`;
}
function energyMini() {
  const e = (pro && pro.energy) || (budget || {});
  const pct = Math.min(100, e.used_pct || 0);
  const load = ((snap && snap.total_load_w) || 0) / 1000;
  const band = (snap && snap.tariff) === "peak" ? t("peak") : t("offpeak");
  const cap = e.max_kw ? ` · ${t("limit")} ${e.max_kw} kW` : "";
  return `<button class="card" type="button" data-go="energy" style="text-align:left">
    <div class="sec"><h2>${t("month")}</h2><span class="small muted"><b>${e.used_kwh ?? "–"}</b> / ${e.budget_kwh ?? "–"} kWh</span></div>
    <div class="bar ${(e.used_pct || 0) > 100 ? "over" : pct > 80 ? "warn" : ""}"><i style="width:${pct}%"></i></div>
    <span class="small muted">${t("now")} ${load.toFixed(1)} kW${cap} · ${band}${e.extreme ? " · Extreme saving" : ""}</span></button>`;
}

function viewHome() {
  const r = (pro && pro.risks) || {};
  const sc = (k) => Math.round((r[k] && r[k].score) || 0);
  const scores = [["mold", sc("mold")], ["thermal", sc("thermal")], ["heat", sc("heat_health")], ["power", sc("energy")]];
  const worst = Math.max(...scores.map((s) => s[1]));
  const head = worst >= 50 ? [t("act"), "danger"] : worst >= 30 ? [t("watch"), "warn"] : [t("calm"), ""];
  const firing = Object.values(r).filter((x) => x && x.firing).sort((a, b) => b.score - a.score)[0];
  const headline = firing ? (t("rk")[firing.kind] || firing.headline) : "";
  const devs = (snap && snap.devices) || [];
  const byRoom = (rm) => devs.filter((d) => d.room === rm);
  const box = { "Living Room": [2, 3, 42, 94], Kitchen: [46, 3, 52, 46], Bedroom: [46, 52, 24, 45], Balcony: [72, 52, 26, 45] };
  const plan = ROOMS.map((rm) => { const [x, y, w, h] = box[rm];
    return `<div class="room" style="left:${x}%;top:${y}%;width:${w}%;height:${h}%"><span>${esc(roomOf(rm))}</span>
      <div class="pins">${byRoom(rm).map((d) => `<i class="pin ${d.state && d.state.power ? "on" : ""}" title="${esc(nameOf(d))}">${ico(ICON[d.type] || "i-devices")}</i>`).join("")}</div></div>`; }).join("");
  const favs = devs.filter((d) => d.real_lg || (d.state && d.state.real_lg));
  if (!favs.length) FAV.map((id) => devs.find((d) => d.id === id)).filter(Boolean).forEach((d) => favs.push(d));
  return `
    <section class="card">
      <div class="status-top"><i class="dot ${head[1]}"></i><div><b>${esc(head[0])}</b><span class="small muted">${esc(headline || t("calmSub"))}</span></div></div>
      <div class="risks">${scores.map(([k, v]) => `<div class="risk ${riskLevel(v)}"><b>${v}</b><span>${t(k)}</span>${quietFor(k) ? `<em class="quiet">${t("quiet")(quietFor(k))}</em>` : ""}</div>`).join("")}</div>
    </section>
    ${laterCard()}
    ${ideasCard()}
    ${justNow()}
    <section class="card"><button class="sec" type="button" data-go="devices"><h2>${t("map")}</h2><span class="faint">${ico("i-right", "ic sm")}</span></button>
      <div class="plan">${plan}</div></section>
    <div class="sec"><h2>${t("fav")}</h2><button type="button" class="muted small" data-go="devices">${t("all")}</button></div>
    <div class="grid">${favs.map(devCard).join("")}</div>
    ${energyMini()}`;
}

/* A risk that asked and got "no" (or no answer) stays quiet for 30 minutes. */
function quietFor(label) {
  const kind = { thermal: "thermal", power: "energy" }[label];
  if (!kind || !pro) return 0;
  const left = (pro.quiet || {})[kind] || 0;
  const asking = (pro.pending_approvals || []).some((a) => a.risk_kind === kind);
  const firing = ((pro.risks || {})[kind] || {}).firing;
  return left > 60 && firing && !asking ? Math.ceil(left / 60) : 0;
}

/* "Run it later?" -- outside Extreme saving the house asks before it puts a
   chore off. Yes books it, No starts it now. */
function laterCard() {
  return ((pro && pro.later) || []).map((q) => `<section class="card ideas later"><div class="sec"><h2>${q.what ? "Make room?" : q.running ? "Over your kW limit" : "Run it later?"}</h2></div>
    <div class="idea"><b>${esc(q.what || q.device)}</b>
      <span class="small muted">${esc(q.why.charAt(0).toUpperCase() + q.why.slice(1))}${q.saves >= 1 ? ` · waiting saves about ${esc(q.symbol)}${Math.round(q.saves).toLocaleString()}` : ""}</span>
      <div class="two"><button class="btn ghost" type="button" data-advice-dismiss="${esc(q.id)}">${q.what ? "No" : q.running ? "No, leave it on" : "No, start now"}</button><button class="btn" type="button" data-advice-accept="${esc(q.id)}">${q.what ? "Yes" : q.time ? `Yes, at ${esc(q.time)}` : "Yes, switch off"}</button></div></div></section>`).join("");
}

/* Saving ideas waiting for an answer (Strict Mode). The AI picked them from
   options the code built; nothing changes until "Yes". */
function ideasCard() {
  const ideas = (pro && pro.advice) || [];
  if (!ideas.length) return "";
  const byAi = ideas.some((i) => i.source === "llm");
  return `<section class="card ideas"><div class="sec"><h2>Saving ideas</h2><span class="tiny faint">${byAi ? "picked by the AI" : "picked by the rules"}</span></div>
    ${ideas.map((i) => `<div class="idea"><b>${esc(i.text.charAt(0).toUpperCase() + i.text.slice(1))}</b>
      ${i.why ? `<span class="small muted">${esc(i.why)}</span>` : ""}
      <span class="tiny faint">${i.kind === "better_time" ? "Same price, a better hour" : `Saves about ${Number(i.saves_kw).toFixed(2)} kW · ${esc(i.symbol || "")}${Number(i.saves_per_hour || 0).toLocaleString()} an hour`}</span>
      <div class="two"><button class="btn ghost" type="button" data-advice-dismiss="${esc(i.id)}">No</button><button class="btn" type="button" data-advice-accept="${esc(i.id)}">Yes</button></div></div>`).join("")}
    <span class="tiny faint">Nothing changes until you say yes. With Extreme saving on, the house does these itself.</span></section>`;
}

/* Executed actions of the last 15 minutes, in plain words. */
function justNow() {
  if (pro && (pro.pending_approvals || []).length) return "";
  const now = Date.now() + serverSkewMs;
  const rows = (auditRows || []).filter((r) => r.event_type === "action.executed" && actDone(r.action_kind)
    && now - Date.parse(r.ts) < 15 * 60 * 1000).slice(0, 3);
  if (!rows.length) return "";
  return `<section class="card"><div class="sec"><h2>${t("justNow")}</h2></div>
    <div class="list">${rows.map((r) => `<div class="item"><span class="item-ic ok">${ico("i-check")}</span>
      <div><b>${esc(actDone(r.action_kind))}</b><span class="small muted">${esc(whoDid(r))} · ${esc(hhmm(r.ts))}</span></div></div>`).join("")}</div></section>`;
}

function viewDevices() {
  const devs = (snap && snap.devices) || [];
  const rooms = room === "all" ? ROOMS : [room];
  return rooms.map((rm) => { const list = devs.filter((d) => d.room === rm); if (!list.length) return "";
    return `<p class="group-title">${esc(roomOf(rm))} · ${list.length}</p><div class="grid">${list.map(devCard).join("")}</div>`; }).join("");
}

function jobWhy(j) {
  if (j.last_result && j.last_result.startsWith("Waiting")) return "Still over the limit, moved again";
  if (/deferral|Delayed/.test(j.source_text || "")) return "Moved by the peak rate or the kW limit";
  return j.summary || j.source_text || "";
}

function viewEnergy() {
  const e = (budget || (pro && pro.energy) || {});
  const pct = Math.min(100, e.used_pct || 0);
  const load = ((snap && snap.total_load_w) || 0) / 1000;
  const cap = e.max_kw;
  const capPct = cap ? Math.min(100, (load / cap) * 100) : 0;
  const sym = e.symbol || "₩";
  const jobs = ((snap && snap.jobs) || []).filter((j) => j.enabled && j.next_run_at);
  const decs = (e.decisions || []).slice(0, 6);
  const w = week || {};
  const fmtMoney = (v) => (v == null ? "–" : `${w.symbol || sym}${Number(v).toLocaleString(undefined, { maximumFractionDigits: w.decimals ?? 0 })}`);
  return `
    <section class="card">
      <span class="small muted">${t("month")}</span>
      <div class="big"><b>${e.used_kwh != null ? Number(e.used_kwh).toFixed(1) : "–"}</b><span class="muted">/ ${e.budget_kwh ?? "–"} kWh</span></div>
      <div class="bar ${(e.used_pct || 0) > 100 ? "over" : pct > 80 ? "warn" : ""}"><i style="width:${pct}%"></i></div>
      <div class="row"><span class="muted">${t("cost")}</span><b>${sym}${Number(e.estimated_cost || 0).toLocaleString()}</b></div>
      <div class="row"><span class="muted">${t("left")}</span><b>${e.remaining_kwh ?? "–"} kWh</b></div>
      <div class="limit"><input id="kwh" type="number" inputmode="decimal" min="0.01" max="100000" step="0.01" placeholder="kWh" value="${e.budget_kwh ?? ""}" aria-label="${t("budgetPh")}">
        <button class="btn" type="button" id="saveBudget">${t("setBudget")}</button></div>
    </section>
    <section class="card">
      <div class="sec"><h2>${t("maxkw")}</h2><b style="color:var(--accent)">${cap ? cap + " kW" : t("limitOff")}</b></div>
      ${cap ? `<div class="bar ${load > cap ? "over" : capPct > 80 ? "warn" : "ok"}"><i style="width:${capPct}%"></i></div>
      <span class="small muted">${t("now")} ${load.toFixed(1)} kW · ${load > cap ? t("over") : t("spare")((cap - load).toFixed(1))}</span>` : ""}
      <span class="tiny faint">${t("maxkwNote")}</span>
      <div class="limit"><input id="maxkw" type="number" inputmode="decimal" min="0.5" max="50" step="0.1" placeholder="kW" value="${cap || ""}" aria-label="${t("maxkw")}">
        <button class="btn" type="button" id="saveCap">${t("setLimit")}</button></div>
    </section>
    ${extremeCard(e, cap)}
    <section class="card"><div class="sec"><h2>AI energy advisor</h2></div>
      <span class="small muted">${e.extreme ? "Extreme saving is on: the AI picks savings and the house carries them out itself, inside your budget and power limit, then tells you." : "The AI looks for savings inside your budget and power limit and asks you before anything changes."}</span>
      <button class="btn" type="button" id="askAdvice">Find saving ideas now</button>
      <span class="tiny faint">It only picks from safe changes the house has listed: cooling a little warmer, the AC off while nobody is home, the dehumidifier off with no mold risk, a chore paused until after the peak.</span></section>
    <section class="card"><div class="sec"><h2>${t("jobs")}</h2></div>
      <div class="list">${jobs.length ? jobs.map((j) => `<div class="item"><span class="item-ic">${ico("i-clock")}</span>
        <div><b>${esc(j.device_name)} · ${esc(String(j.next_run_at).slice(11, 16))}</b>
        <span class="small muted">${esc(jobWhy(j))}</span></div></div>`).join("") : `<span class="empty">${t("noJobs")}</span>`}</div></section>
    <section class="card"><div class="sec"><h2>${t("savings")}</h2><span class="tiny faint">${t("estimate")}</span></div>
      <div class="pills"><div class="pill"><b>${fmtMoney(w.money_saved)}</b><span>${t("money")}</span></div>
        <div class="pill"><b>${w.kwh_saved != null ? (Number(w.kwh_saved) + Number(w.kwh_shifted || 0)).toFixed(1) : "–"} kWh</b><span>${t("kwh")}</span></div>
        <div class="pill"><b>${w.co2_kg != null ? Number(w.co2_kg).toFixed(1) : "–"} kg</b><span>CO₂</span></div></div></section>
    <section class="card"><div class="sec"><h2>${t("decisions")}</h2></div>
      <div class="list">${decs.length ? decs.map((d) => `<div class="small"><span class="tag ${String(d.decision).toLowerCase()}">${esc(d.decision)}</span><b>${esc(deviceLabel(d.device_id))}</b> <span class="faint">${esc(String(d.ts || "").slice(11, 16))} · ${esc(d.source)}</span><div class="muted">${esc(d.reason)}</div></div>`).join("") : `<span class="empty">${t("noDecisions")}</span>`}</div></section>`;
}

function whoDid(r) {
  if (r.channel === "advisor") return r.decision_source === "user" ? "You said yes to a saving idea"
    : r.decision_source === "llm" ? "The AI's idea · did it on its own" : "Did it on its own";
  return r.approval_id ? "You said yes" : r.channel === "safety-interlock" ? "Safety rule"
    : r.channel === "engine" || r.channel === "planner" ? "Did it on its own" : "From the app";
}

function auditItem(r) {
  const act = r.action_kind ? actName(r.action_kind) : deviceLabel(r.device_id);
  const req = r.approval_id ? `request ${String(r.approval_id).slice(0, 6)}` : "";
  switch (r.event_type) {
    case "risk.triggered":
      return ["warn", "i-flame", { mold: "Washer getting damp", heat_health: "Room getting hot", energy: "Power use high" }[r.risk_kind] || "Kitchen getting hot",
        `Score ${Math.round(r.risk_score || 0)} · acts at 50`];
    case "approval.proposed": return ["ask", "i-sparkle", `Asked you: ${act}`, req];
    case "approval.confirmed": return ["ok", "i-check", `You said yes: ${act}`, req];
    case "approval.declined": return ["plain", "i-x", `You said no: ${act}`, req];
    case "approval.expired": return ["plain", "i-clock", `No answer: ${act}`, "Nothing changed"];
    case "action.executed": {
      const who = whoDid(r);
      return ["ok", "i-check", actDone(r.action_kind) || `Done: ${act}`, [who, req].filter(Boolean).join(" · ")];
    }
    case "action.failed": return ["bad", "i-x", `${act || "—"} didn't respond`, r.detail || ""];
    case "action.blocked": return ["plain", "i-x", `Didn't go ahead: ${act}`, r.detail || ""];
    case "energy.decision": return [/^(BLOCK|STOP)/.test(r.detail || "") ? "bad" : /^(DELAY|ALLOW_OVER)/.test(r.detail || "") ? "warn" : "ok", "i-bolt",
      { MAKE_ROOM: "Made room under the kW limit", ALLOW_OVER: "Kept the overshoot small", STOP: "Switched off: over the kW limit",
        STOP_BOOK: "Moved to later: over the kW limit", BLOCK: "Did not start", DELAY: "Booked for later" }[(r.detail || "").split(" ")[0]] || "Energy check",
      // The audit row keeps the model's prompt, input and output (FR-8); the
      // timeline shows only the sentence meant for the household.
      (r.detail || "").replace(/^\S+ \S+?: /, "").replace(/\s*\[prompt=[\s\S]*$/, "")];
    case "device.started_by_hand": return ["plain", "i-power", "Switched on by hand", r.detail || ""];
    case "notification.dryer_restart": return ["plain", "i-check", "Kitchen cooled down", "You can restart the dryer"];
    case "scenario.reset": return ["plain", "i-sparkle", "Demo situation loaded", r.detail || ""];
    case "advice.proposed": return ["ask", "i-sparkle", r.decision_source === "llm" ? "The AI suggested a saving" : "A saving was suggested", (r.detail || "").replace(/^./, (c) => c.toUpperCase())];
    case "advice.dismissed": return ["plain", "i-x", "You said no to a saving idea", (r.detail || "").replace(/^./, (c) => c.toUpperCase())];
    case "advice.stale": return ["plain", "i-x", "Saving idea not carried out", r.detail || ""];
    case "energy.extreme_set": return ["plain", "i-bolt", /on$/.test(r.detail || "") ? "Extreme saving turned on" : "Extreme saving turned off", "Changed in the Energy tab"];
    case "energy.max_kw_set": return ["plain", "i-bolt", "Max power limit changed", (r.detail || "").replace("max kW cap", "now")];
    default: return ["plain", "i-clock", r.event_type, r.detail || ""];
  }
}

function viewActivity() {
  const s = savePeriod === "today" ? today : week;
  let save = "";
  if (s) {
    const max = Math.max(0.001, ...s.actions.map((a) => a.kwh_saved + a.kwh_shifted));
    const extra = [s.kwh_shifted ? t("shifted")(num(s.kwh_shifted)) : "", s.mold_prevented ? t("moldN")(s.mold_prevented) : ""].filter(Boolean);
    const a = s.assumptions || {};
    save = `<section class="card">
      <div class="sec"><h2>${t("savedTitle")}</h2><span class="seg">${[["today", t("today")], ["week", t("thisWeek")]].map(([k, v]) =>
        `<button type="button" data-save="${k}" class="${k === savePeriod ? "on" : ""}" aria-pressed="${k === savePeriod}">${v}</button>`).join("")}</span></div>
      <div class="pills"><div class="pill"><b>${esc(num(s.kwh_saved))}</b><span>${t("kwhSaved")}</span></div>
        <div class="pill"><b>${esc(money(s.money_saved, s))}</b><span>${t("offBill")}</span></div>
        <div class="pill"><b>${esc(num(s.co2_kg, 2))}</b><span>${t("co2Avoided")}</span></div></div>
      ${s.actions.length ? `<div class="bars">${s.actions.map((x) => `<div class="bar-row">
        <span>${esc(SAVE_KIND[x.kind] || x.kind)}${x.count > 1 ? ` ×${x.count}` : ""}</span>
        <div class="bar ${x.kwh_saved ? "ok" : ""}"><i style="width:${Math.round(100 * (x.kwh_saved + x.kwh_shifted) / max)}%"></i></div>
        <b>${esc(num(x.kwh_saved + x.kwh_shifted, 2))} kWh</b></div>`).join("")}</div>` : `<span class="empty">${t("noneSaved")}</span>`}
      ${extra.length ? `<span class="small muted">${esc(extra.join(" · "))}</span>` : ""}
      ${!s.tou && s.kwh_shifted ? `<span class="tiny faint">${t("noTou")}</span>` : ""}
      <span class="tiny faint">${esc(t("saveNote")(money(a.price, s, s.decimals ? 3 : 1), a.tariff_source, num(a.co2_kg_per_kwh, 4), a.co2_source))}</span>
    </section>`;
  }
  // Routine ALLOW checks are in the Energy tab's ledger; the timeline keeps
  // the energy verdicts that changed something (BLOCK, DELAY).
  const rows = (auditRows || []).filter((r) => r.event_type !== "action.intent")
    .filter((r) => r.event_type !== "energy.decision" || /^(BLOCK|DELAY|MAKE_ROOM|ALLOW_OVER|STOP)/.test(r.detail || "")).filter((r) =>
    actFilter === "all" ? true : actFilter === "asked" ? r.event_type.startsWith("approval.") : r.event_type === "action.executed");
  return `${save}
    <section class="card">
      <div class="sec"><h2>${t("timeline")}</h2><span class="lock">${ico("i-lock", "ic xs")}${t("locked")}</span></div>
      <span class="seg">${[["all", t("fAll")], ["asked", t("fAsked")], ["done", t("fDone")]].map(([k, v]) =>
        `<button type="button" data-act="${k}" class="${k === actFilter ? "on" : ""}" aria-pressed="${k === actFilter}">${v}</button>`).join("")}</span>
      <div class="list">${rows.length ? rows.slice(0, 30).map((r) => { const [tone, icn, title, detail] = auditItem(r);
        return `<div class="tl" data-tone="${tone}"><span class="item-ic">${ico(icn)}</span>
          <div><b>${esc(title)}</b>${detail ? `<span class="small muted">${esc(detail)}</span>` : ""}<code>${esc(r.event_type)}</code></div>
          <span class="tiny faint">${esc(hhmm(r.ts))}</span></div>`; }).join("") : `<span class="empty">${t("empty")}</span>`}</div>
    </section>`;
}

function viewMenu() {
  return `
    <section class="card"><div class="sec"><h2>${t("talk")}</h2></div>
      <form class="talk" id="talkForm"><input id="talkInput" autocomplete="off" placeholder="${esc(t("talkPh"))}" aria-label="${esc(t("talk"))}">
        <button class="btn" type="submit">${t("send")}</button></form>
      ${lastReply ? `<div class="reply">${esc(lastReply)}</div>` : ""}</section>
    <section class="card">
      <label class="menu-row" for="regionPick"><span>${t("region")}</span>
        <select id="regionPick" aria-label="${t("region")}">${REGIONS.map(([c, n]) => `<option value="${c}" ${c === region ? "selected" : ""}>${esc(n)}</option>`).join("")}</select></label>
    </section>
    <section class="card"><div class="sec"><h2>${t("demo")}</h2></div>
      ${Object.entries(t("sc")).map(([k, v]) => `<button class="menu-row" type="button" data-scenario="${k}"><span>${esc(v)}</span>${ico("i-right", "ic sm")}</button>`).join("")}
      <button class="menu-row" type="button" data-clearjobs="1"><span>Clear bookings</span>${ico("i-right", "ic sm")}</button></section>`;
}

/* ---------------- ask sheet (Level 2 approvals) */
/* Keep each approval associated with its own risk. */
function groupApprovals(list) {
  const groups = new Map();

  for (const approval of list) {
    const kind = approval.risk_kind || "unknown";

    if (!groups.has(kind)) {
      groups.set(kind, []);
    }

    groups.get(kind).push(approval);
  }

  return Array.from(groups, ([kind, approvals]) => ({
    kind,
    approvals
  }));
}

/* Validate scores before displaying risk information. */
function validApprovalScore(value) {
  return typeof value === "number" &&
    Number.isFinite(value) &&
    value >= 0 && value <= 100
      ? value
      : null;
}

/* Build display data without changing the approval itself. */
function approvalCardData(approval) {
  const kind = approval.action_kind || "";
  const ui = Object.prototype.hasOwnProperty.call(
    APPROVAL_UI, kind
  ) ? APPROVAL_UI[kind] : {};
  const candidate = Array.isArray(approval.actions)
    ? approval.actions[0] || {}
    : {};

  return {
    title: ui.approve
      ? actName(kind)
      : approval.question || approval.summary ||
        "Approval request",
    icon: ui.icon || "default",
    approve: ui.approve || "Approve",
    purpose: ui.purpose || "",
    warning: ui.warning || "",
    device: candidate.device_name || "",
    reason: typeof candidate.reason === "string"
      ? candidate.reason.trim()
      : "",
    score: validApprovalScore(approval.risk_score)
  };
}

/* Render one approval without changing its safety checks. */
function approvalCardHtml(approval) {
  const data = approvalCardData(approval);

  return `<div class="ask compact-ask"
      data-approval-id="${esc(approval.id)}">

    <div class="approval-action-heading">
      <span class="approval-device-icon"
        data-device="${esc(data.icon)}"
        aria-hidden="true">${ico(
          ({
            dryer: "i-dryer",
            cooktop: "i-cooktop",
            washer: "i-washer",
            ac: "i-ac"
          })[data.icon] || "i-devices"
        )}</span>
      <div>
        <b>${esc(data.title)}</b>
        <div class="approval-action-meta">
          ${[data.device, data.purpose]
            .filter(Boolean).map(esc).join(" · ")}
        </div>
      </div>
    </div>

    ${data.warning
      ? `<div class="approval-warning">${esc(data.warning)}</div>`
      : ""}

    <div class="approval-detail-row">
    <details class="approval-details">
      <summary aria-label="Why? ${esc(data.title)}">Why?</summary>
      <p>${esc(data.reason ||
        "Detailed recommendation evidence is unavailable.")}</p>
      ${data.score !== null
        ? `<p>Risk score when proposed: ${esc(data.score)}/100</p>`
        : ""}
    </details>

    <span class="tiny faint ask-status"></span>
    </div>

    <div class="ask-btns">
      <button type="button" data-answer="no"
        aria-label="Decline: ${esc(data.title)}"
        data-id="${esc(approval.id)}">Decline</button>
      <button type="button" class="yes" data-answer="yes"
        aria-label="${esc([data.approve, data.device].filter(Boolean).join(" — "))}"
        data-id="${esc(approval.id)}">${esc(data.approve)}</button>
    </div>
  </div>`;
}

function approvalGroupHtml(group) {
  const title = Object.prototype.hasOwnProperty.call(
    t("rk"), group.kind
  ) ? t("rk")[group.kind] : "Other approval requests";

  const count = group.approvals.length;

  return `<section class="approval-group">
    <div class="approval-group-heading">
      <div class="approval-risk-score"
        data-risk-score="${esc(group.kind)}">--</div>
      <div>
        <h3>${esc(title)}</h3>
        <span class="tiny muted">
          ${count} ${count === 1 ? "request" : "requests"}
        </span>
      </div>
    </div>
    <div class="approval-risk-context"
      data-risk-context="${esc(group.kind)}"></div>
    ${group.approvals.map(approvalCardHtml).join("")}
  </section>`;
}

/* Update live risk information without rebuilding cards. */
function updateApprovalRiskContext(sheet, groups) {
  const fresh = approvalStatusFresh();
  const risks = (pro && pro.risks) || {};

  for (const group of groups) {
    const risk = risks[group.kind] || {};
    const score = fresh
      ? validApprovalScore(risk.score)
      : null;

    const level =
      score === null ? "unknown" :
      score >= 50 ? "danger" :
      score >= 30 ? "warn" : "calm";

    const levelLabel = {
      danger: "High",
      warn: "Moderate",
      calm: "Low",
      unknown: "Unavailable"
    }[level];

    const scoreElement = Array.from(
      sheet.querySelectorAll("[data-risk-score]")
    ).find((el) => el.dataset.riskScore === group.kind);

    if (scoreElement) {
      scoreElement.textContent =
        score === null ? "--" : String(Math.round(score));

      scoreElement.dataset.level = level;

      scoreElement.setAttribute(
        "aria-label",
        score === null
          ? "Current risk score unavailable"
          : `Current risk score ${Math.round(score)} out of 100. ${levelLabel} risk.`
      );
    }

    const contextElement = Array.from(
      sheet.querySelectorAll("[data-risk-context]")
    ).find((el) => el.dataset.riskContext === group.kind);

    if (!contextElement) continue;

    const drivers = risk.drivers || {};
    const tags = [];

    if (fresh && group.kind === "thermal") {
      if (Number.isFinite(drivers.kitchen_temp)) {
        tags.push(`Kitchen ${drivers.kitchen_temp.toFixed(1)}°C`);
      }

      if (((pro.appliances || {}).dryer || {}).power === true) {
        tags.push("Dryer running");
      }

      if (Number.isFinite(drivers.cooking_scheduled_in_min)) {
        tags.push(`Cooking in ${drivers.cooking_scheduled_in_min} min`);
      }
    }

    if (fresh && group.kind === "energy") {
      if (Number.isFinite(drivers.total_load_w)) {
        tags.push(`${(drivers.total_load_w / 1000).toFixed(1)} kW now`);
      }
    }

    const label = document.createElement("span");
    label.className = "approval-context-label";
    label.textContent = score === null
      ? "Current risk unavailable"
      : `Current risk score / 100 · ${levelLabel}`;

    const elements = [label];

    for (const tag of tags) {
      const element = document.createElement("span");
      element.className = "approval-context-tag";
      element.textContent = tag;
      elements.push(element);
    }

    contextElement.replaceChildren(...elements);
  }
}

/* Preserve keyboard focus within the non-modal approval sheet. */
function captureApprovalFocus(sheet) {
  const active = document.activeElement;

  if (!active || !sheet.contains(active)) return null;

  if (active.id === "approvalPanelToggle") {
    return { type: "toggle" };
  }

  const row = active.closest("[data-approval-id]");

  if (!row) return { type: "sheet" };

  return {
    type: active.matches("button[data-answer]")
      ? "answer"
      : active.matches("summary")
        ? "details"
        : "sheet",
    id: row.dataset.approvalId,
    answer: active.dataset.answer
  };
}

function restoreApprovalFocus(sheet, saved) {
  if (!saved) return;

  if (sheet.hidden) {
    const currentTab = document.querySelector(
      ".tabbar button.on"
    );

    if (currentTab) currentTab.focus();
    return;
  }

  const row = Array.from(
    sheet.querySelectorAll("[data-approval-id]")
  ).find((el) => el.dataset.approvalId === saved.id);

  let target = null;

  if (row && saved.type === "answer") {
    target = Array.from(
      row.querySelectorAll("button[data-answer]")
    ).find((button) =>
      button.dataset.answer === saved.answer &&
      !button.disabled
    );
  } else if (row && saved.type === "details") {
    target = row.querySelector("summary");
  }

  const toggle = sheet.querySelector("#approvalPanelToggle");

  if (saved.type === "toggle" || approvalPanelCollapsed) {
    (toggle || sheet).focus();
    return;
  }

  (target || toggle || sheet).focus();
}

/* Announce meaningful approval state changes without reading every countdown tick. */
const approvalAnnouncementStates = new Map();

function updateApprovalAnnouncements(list, states) {
  const region = document.getElementById("approvalAnnouncements");
  if (!region) return;

  const messages = [];
  const pendingIds = new Set(list.map((a) => String(a.id)));

  for (const id of approvalAnnouncementStates.keys()) {
    if (!pendingIds.has(id)) {
      approvalAnnouncementStates.delete(id);
    }
  }

  for (const approval of list) {
    const id = String(approval.id);
    const state = states.get(id);
    const previous = approvalAnnouncementStates.get(id);

    if (!state || state === previous) continue;

    approvalAnnouncementStates.set(id, state);

    const title = approvalCardData(approval).title;

    if (state === "active") {
      if (previous === "askConnectionLost" ||
          previous === "askStatusStale") {
        messages.push(`${title}: Approval status restored.`);
      } else if (!previous) {
        messages.push(`${title}: Approval required.`);
      }
    } else {
      messages.push(`${title}: ${t(state)}`);
    }
  }

  if (messages.length) {
    region.textContent = messages.join(" ");
  } else if (!list.length) {
    region.textContent = "";
  }
}

/* Preserve the user's panel preference between refreshes. */
let approvalPanelCollapsed = false;
let previousApprovalIds = new Set();

function syncApprovalPanelState(list) {
  const ids = new Set(list.map((a) => String(a.id)));

  if (!ids.size ||
      [...ids].some((id) => !previousApprovalIds.has(id))) {
    approvalPanelCollapsed = false;
  }

  previousApprovalIds = ids;
}

function approvalPanelSummary(list) {
  if (!approvalStatusFresh()) {
    return t(approvalStatusHealthy
      ? "askStatusStale"
      : "askConnectionLost");
  }

  const deadlines = list.map((a) => approvalDeadline(a));

  if (deadlines.some((d) => d.state === "invalid")) {
    return t("askInvalid");
  }

  if (deadlines.some((d) => d.state === "expired")) {
    return t("askExpired");
  }

  const active = deadlines.filter((d) => d.state === "active");

  if (!active.length) return "Approval time unavailable";

  const seconds = Math.min(...active.map((d) => d.seconds));
  const mmss = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

  return `Next expiry in ${mmss}`;
}

/* Keep approval messages consistent with connection availability. */
function approvalMessageState(busy, uncertain, fresh, healthy, deadline) {
  if (busy) return "askProcessing";
  if (uncertain) return "askUncertain";
  if (!fresh) {
    return healthy ? "askStatusStale" : "askConnectionLost";
  }
  if (deadline.state === "invalid") return "askInvalid";
  if (deadline.state === "expired") return "askExpired";
  return "active";
}

function renderSheet() {
  const list = (pro && pro.pending_approvals) || [];
  syncApprovalPanelState(list);
  const sheet = $("#sheet"), scrim = $("#scrim");
  const savedFocus = captureApprovalFocus(sheet);
  const announcementStates = new Map();

  if (!list.length) {
    sheet.hidden = scrim.hidden = true;
    sheet.innerHTML = "";
    sheet.dataset.sig = "";
    updateApprovalAnnouncements([], announcementStates);
    restoreApprovalFocus(sheet, savedFocus);
    return;
  }

  const groups = groupApprovals(list);

  const sig = JSON.stringify(list.map((a) => [
    a.id, a.risk_kind, a.action_kind, a.question,
    a.summary, a.expires_at, a.risk_score, a.actions
  ]));

  if (sheet.dataset.sig !== sig) {
    sheet.dataset.sig = sig;

    sheet.innerHTML = `
      <div class="approval-sheet-heading">
        <h2 id="approvalSheetTitle" style="width:100%">
          <button type="button" id="approvalPanelToggle"
                  class="approval-toggle"
                  aria-expanded="true"
                  aria-controls="approvalPanelBody">
            <span class="approval-toggle-text">
              Approval required (${list.length})
              <span class="approval-toggle-summary"
                    id="approvalPanelSummary"></span>
            </span>
            ${ico("i-down")}
          </button>
        </h2>
      </div>
      <div class="approval-panel-body" id="approvalPanelBody">
        ${groups.map(approvalGroupHtml).join("")}
      </div>`;

    sheet.querySelector("#approvalPanelToggle")
      .addEventListener("click", () => {
        approvalPanelCollapsed = !approvalPanelCollapsed;
        renderSheet();
      });
  }

  const toggle = sheet.querySelector("#approvalPanelToggle");
  const panelBody = sheet.querySelector("#approvalPanelBody");
  const panelSummary = sheet.querySelector("#approvalPanelSummary");

  toggle.setAttribute("aria-expanded", String(!approvalPanelCollapsed));
  panelBody.hidden = approvalPanelCollapsed;
  panelSummary.textContent = approvalPanelSummary(list);

  updateApprovalRiskContext(sheet, groups);

  sheet.querySelectorAll("[data-approval-id]").forEach((row) => {
    const a = list.find((item) => String(item.id) === row.dataset.approvalId);
    if (!a) return;

    const deadline = approvalDeadline(a);
    const busy = approvalInFlight.has(String(a.id));
    const uncertain = approvalUncertain.has(String(a.id));
    const fresh = approvalStatusFresh();
    const blocked = busy || uncertain || !fresh || deadline.state !== "active";

    row.querySelectorAll("button[data-answer]").forEach((button) => {
      button.disabled = blocked;
    });

    const status = row.querySelector(".ask-status");

    const announcementState = approvalMessageState(
      busy, uncertain, fresh, approvalStatusHealthy, deadline
    );

    announcementStates.set(
      String(a.id), announcementState
    );

    if (announcementState !== "active") {
      status.textContent = t(announcementState);
    } else {
      const seconds = deadline.seconds;
      const mmss = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
      status.textContent = t("askRemaining")(mmss);
    }
  });

  updateApprovalAnnouncements(list, announcementStates);

  sheet.hidden = scrim.hidden = false;

  const active = document.activeElement;

  if (savedFocus && (
    !sheet.contains(active) ||
    active.disabled
  )) {
    restoreApprovalFocus(sheet, savedFocus);
  }
}

/* ---------------- main render */
function render() {
  document.documentElement.lang = lang;
  document.querySelectorAll("[data-t]").forEach((el) => { el.textContent = t(el.dataset.t); });
  document.querySelectorAll(".tabbar button").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
  $("#titleText").textContent = t(tab);
  const chips = $("#roomChips");
  chips.hidden = tab !== "devices";
  if (tab === "devices") chips.innerHTML = [["all", t("all")], ...ROOMS.map((r) => [r, roomOf(r)])]
    .map(([k, v]) => `<button class="chip ${room === k ? "on" : ""}" type="button" data-room="${esc(k)}">${esc(v)}</button>`).join("");
  const keep = document.activeElement && document.activeElement.id;
  const val = keep && document.activeElement.value;
  if (!(keep === "maxkw" || keep === "kwh" || keep === "talkInput" || keep === "regionPick")) {
    $("#view").innerHTML = tab === "devices" ? viewDevices() : tab === "energy" ? viewEnergy()
      : tab === "activity" ? viewActivity() : tab === "menu" ? viewMenu() : viewHome();
  }
  const pend = ((pro && pro.pending_approvals) || []).length;
  $("#bellBadge").hidden = !pend && !((snap && snap.jobs) || []).some((j) => j.enabled && j.next_run_at);
  renderSheet();
  if (keep && val != null && $("#" + keep)) $("#" + keep).value = val;
}

async function refresh() {
  if (typeof navigator !== "undefined" && navigator.onLine === false) {
    invalidateApprovalConnection();
    return false;
  }

  const sequence = ++refreshSequence;
  const requestedAt = performance.now();
  try {
    const rg = encodeURIComponent(region);
    const [s, p, b, w, d, a] = await Promise.all([
      approvalApi("/api/snapshot"), approvalApi("/api/proactive").catch(() => null),
      tab === "energy" ? approvalApi(`/api/budget?region=${rg}`).catch(() => null) : Promise.resolve(budget),
      tab === "energy" || tab === "activity" ? approvalApi(`/api/savings?period=week&region=${rg}`).catch(() => null) : Promise.resolve(week),
      tab === "activity" ? approvalApi(`/api/savings?period=today&region=${rg}`).catch(() => null) : Promise.resolve(today),
      tab === "home" || tab === "activity" ? approvalApi("/api/audit?limit=60").then((x) => x.audit).catch(() => null) : Promise.resolve(auditRows),
    ]);
    if (sequence <= lastAppliedRefresh) return false;
    if (typeof navigator !== "undefined" && navigator.onLine === false) {
      invalidateApprovalConnection();
      return false;
    }
    lastAppliedRefresh = sequence;

    const serverTimeValid = s && !s.error &&
      approvalDeadline({ expires_at: s.now }, 0).state === 'active';

    const approvalStatusValid = serverTimeValid && p &&
      !p.error && Array.isArray(p.pending_approvals);

    approvalStatusHealthy = Boolean(approvalStatusValid);

    snap = s;
    if (approvalStatusValid) {
      lastApprovalStatusAt = requestedAt;
      approvalServerTimeMs = Date.parse(s.now + "Z") + 1000;
      approvalClockAt = requestedAt;
      pro = p;
      for (const id of approvalUncertain) {
        if (!p.pending_approvals.some((a) => String(a.id) === id)) {
          approvalUncertain.delete(id);
          persistApprovalLocks();
        }
      }
    }
    budget = b; week = w; today = d; auditRows = a;
    if (s && s.now) { const n = Date.parse(s.now); if (!isNaN(n)) serverSkewMs = n - Date.now(); }
    render();
    return Boolean(approvalStatusValid);
  } catch (e) {
    if (sequence >= lastAppliedRefresh) {
      lastAppliedRefresh = sequence;
      approvalStatusHealthy = false;
      renderSheet();
    }

    if (sequence === refreshSequence && e.message !== "auth") {
      toast(t("failed"));
    }
    return false;
  }
}

/* ---------------- events */
function go(name) { tab = ["home", "devices", "energy", "activity", "menu"].includes(name) ? name : "home";
  history.replaceState(null, "", "#" + tab); window.scrollTo(0, 0); render(); refresh(); }

const clearResultsButton = document.getElementById(
  "clearApprovalResults"
);

if (clearResultsButton) {
  clearResultsButton.addEventListener("click", () => {
    clearApprovalResults();
  });
}

document.addEventListener("click", async (ev) => {
  const el = ev.target.closest("button, a"); if (!el) return;
  if (el.dataset.tab) return go(el.dataset.tab);
  if (el.dataset.go) return go(el.dataset.go);
  if (el.dataset.room) { room = el.dataset.room; return render(); }
  if (el.dataset.save) { savePeriod = el.dataset.save; return render(); }
  if (el.dataset.act) { actFilter = el.dataset.act; return render(); }
  if (el.dataset.start) {
    // Remote Start goes through the audited command path: a confirm step in
    // the UI, then /api/control (budget gate + append-only audit) -> adapter.
    const d = snap.devices.find((x) => x.id === el.dataset.start); if (!d) return;
    if (!(d.state && d.state.remote_control === true)) {
      toast("Enable Remote Control on the washer first.", 5000);
      return refresh();
    }
    if (!window.confirm(`Start the wash program on ${d.name}?`)) return;
    el.disabled = true;
    const r = await api("/api/control", { method: "POST",
      body: JSON.stringify({ device_id: d.id, actions: [{ action: "start" }] }) }).catch(() => ({}));
    if (r.error) toast(r.error, 6500);
    else toast(r.reply || `Start command sent`);
    if (r.snapshot) snap = r.snapshot;
    return refresh();
  }
  if (el.dataset.power) {
    // Through the command path, not the raw control API: a start meets the
    // same energy gate as a spoken command and can be booked for later.
    const d = snap.devices.find((x) => x.id === el.dataset.power); if (!d) return;
    if (d.real_lg === true && d.type === "washer" && !(d.state && d.state.remote_control === true)) {
      toast("Enable Remote Control on the washer first.", 5000);
      return refresh();
    }
    const on = !!(d.state && d.state.power);
    el.disabled = true;
    const r = await api("/api/chat", { method: "POST", body: JSON.stringify({ text: `turn ${on ? "off" : "on"} the ${d.name}` }) }).catch(() => ({}));
    if (r.reply) toast(r.reply, 6500);
    if (r.snapshot) snap = r.snapshot;
    return refresh();
  }
  if (el.dataset.answer) {
    const id = String(el.dataset.id);
    const answer = el.dataset.answer;

    if (answer !== "yes" && answer !== "no") return;
    if (approvalInFlight.has(id) || approvalUncertain.has(id)) return;

    // Fail closed when approval information cannot be trusted.
    if (!approvalStatusFresh()) {
      toast(t(approvalStatusHealthy
        ? "askStatusStale"
        : "askConnectionLost"));
      renderSheet();
      return;
    }

    const approval = ((pro && pro.pending_approvals) || [])
      .find((a) => String(a.id) === id);

    if (!approval) {
      toast(t("askUncertain"));
      return refresh();
    }

    const deadline = approvalDeadline(approval);

    if (deadline.state !== "active") {
      toast(t(deadline.state === "expired" ? "askExpired" : "askInvalid"));
      renderSheet();
      return;
    }

    approvalInFlight.add(id);
    persistApprovalLocks();
    renderSheet();

    try {
      const r = await approvalApi(
        `/api/approvals/${encodeURIComponent(id)}/${answer === "yes" ? "confirm" : "decline"}`,
        { method: "POST", body: "{}" }
      );

      if (r && r.expired === true) {
        showApprovalResult(
          approval, "expired", t("askExpired")
        );
      } else if (r && r.audit_blocked === true) {
        showApprovalResult(
          approval, "blocked",
          r.error || t("askAuditBlocked")
        );
      } else if (r && r.blocked === true) {
        showApprovalResult(
          approval, "blocked",
          r.reason
            ? t("askBlockedReason")(r.reason)
            : t("askBlocked")
        );
      } else if (r && r.error) {
        showApprovalResult(
          approval, "uncertain", r.error
        );
      } else if (r && r.ok === true) {
        showApprovalResult(
          approval,
          answer === "yes" ? "approved" : "declined",
          answer === "yes" ? t("askApproved") : t("askDeclined"),
          4200
        );
      } else {
        showApprovalResult(
          approval, "uncertain", t("askUncertain")
        );
      }
    } catch (e) {
      if (e.message !== "auth") {
        showApprovalResult(
          approval, "uncertain", t("askUncertain")
        );
      }
    } finally {
      approvalUncertain.add(id);
      persistApprovalLocks();
      try {
        await refresh();
      } finally {
        approvalInFlight.delete(id);
        persistApprovalLocks();
        renderSheet();
      }
    }

    return;
  }
  if (el.dataset.press) {
    const r = await api("/api/demo/press", { method: "POST", body: JSON.stringify({ device_id: el.dataset.press, on: true }) }).catch(() => ({}));
    toast(r.error || `${r.device} switched on by hand`); return go("home");
  }
  if (el.dataset.clearjobs) {
    // Demo retakes: a loaded situation keeps earlier bookings, so a second
    // "turn on the dryer" would only say "already booked".
    const r = await api("/api/jobs/clear", { method: "POST", body: "{}" }).catch(() => ({}));
    toast(`Cleared ${r.deleted || 0} booking${r.deleted === 1 ? "" : "s"}`); return go("home");
  }
  if (el.dataset.scenario) {
    await api("/api/scenario", { method: "POST", body: JSON.stringify({ name: el.dataset.scenario }) }).catch(() => {});
    toast(t("sc")[el.dataset.scenario]); return go("home");
  }
  if (el.id === "askAdvice") {
    const r = await api("/api/advice/run", { method: "POST", body: "{}" }).catch(() => ({}));
    const done = (r.events || []).filter((x) => x.type === "advice_done").length;
    const waiting = (r.advice || []).length;
    toast(r.error || (done ? `Carried out ${done} saving idea${done === 1 ? "" : "s"}`
      : waiting ? `${waiting} saving idea${waiting === 1 ? "" : "s"} waiting on Home` : "No saving worth making right now"));
    return waiting && !done ? go("home") : refresh();
  }
  if (el.dataset.adviceAccept || el.dataset.adviceDismiss) {
    const id = el.dataset.adviceAccept || el.dataset.adviceDismiss;
    const r = await api(`/api/advice/${id}/${el.dataset.adviceAccept ? "accept" : "dismiss"}`, { method: "POST", body: "{}" }).catch(() => ({}));
    toast(r.error || (el.dataset.adviceAccept ? (r.message || "Done").replace(/^./, (c) => c.toUpperCase()) : r.message || "OK, not now"));
    return refresh();
  }
  if (el.id === "extremeToggle") {
    const on = el.getAttribute("aria-checked") !== "true";
    const r = await api("/api/budget", { method: "POST", body: JSON.stringify({ extreme: on }) }).catch(() => ({}));
    toast(r.error || (r.extreme ? "Extreme saving is on" : "Extreme saving is off"));
    return refresh();
  }
  if (el.id === "saveCap") {
    const v = $("#maxkw").value.trim();
    const r = await api("/api/budget", { method: "POST", body: JSON.stringify({ max_kw: v === "" ? null : Number(v) }) });
    toast(r.error || (r.max_kw ? `${t("maxkw")}: ${r.max_kw} kW` : t("limitOff")));
    $("#maxkw").blur(); return refresh();
  }
  if (el.id === "saveBudget") {
    const v = $("#kwh").value.trim();
    const n = Number(v);
    if (v === "" || !Number.isFinite(n) || n <= 0 || n > 100000) { toast(t("badBudget")); return; }
    const strict = budget && typeof budget.strict_mode === "boolean" ? budget.strict_mode : true;
    const r = await api("/api/budget", { method: "POST", body: JSON.stringify({ budget_kwh: n, strict_mode: strict }) });
    toast(r.error || `${t("budgetPh")}: ${n} kWh`);
    $("#kwh").blur(); return refresh();
  }
});

window.addEventListener("hashchange", () => {
  const h = (location.hash || "#home").slice(1);
  if (h !== tab) go(h);
});

document.addEventListener("change", (ev) => {
  if (ev.target.id !== "regionPick") return;
  region = ev.target.value;
  try { localStorage.setItem("hub.region", region); } catch (_) {}
  week = today = budget = null;
  ev.target.blur(); refresh();
});

document.addEventListener("submit", async (ev) => {
  if (ev.target.id !== "talkForm") return;
  ev.preventDefault();
  const input = $("#talkInput"); const text = input.value.trim(); if (!text) return;
  input.value = ""; input.blur();
  const r = await api("/api/chat", { method: "POST", body: JSON.stringify({ text }) }).catch(() => ({}));
  lastReply = r.reply || r.error || t("failed"); render(); refresh();
});

function invalidateApprovalConnection() {
  approvalStatusHealthy = false;
  lastApprovalStatusAt = null;
  approvalServerTimeMs = null;
  approvalClockAt = null;
  lastAppliedRefresh = ++refreshSequence;
  renderSheet();
}

window.addEventListener("offline", invalidateApprovalConnection);
window.addEventListener("online", () => {
  invalidateApprovalConnection();
  refresh();
});

try {
  const es = new EventSource("/api/events");
  es.onmessage = (e) => { try { const ev = JSON.parse(e.data); if (ev.title) toast(`${ev.title}${ev.body ? " · " + ev.body : ""}`); } catch (_) {} refresh(); };
} catch (_) {}

render();
refresh();
setInterval(refresh, 3000);
setInterval(renderSheet, 1000);
