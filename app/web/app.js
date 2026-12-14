"use strict";

/* Senior-first front end. Three rules this file follows:
   1. Every screen answers one question: "is anything wrong, and what do I do?"
   2. The house speaks first. A Tier-2 request takes the top of the screen and
      waits there with two big answers and an honest clock.
   3. Voice is a channel, not the only one: the text box is always there. */

const $ = (sel) => document.querySelector(sel);

const ICON = {
  air_conditioner: "i-ac",
  air_purifier: "i-purifier",
  washer: "i-washer",
  dryer: "i-washer",
  dish_washer: "i-washer",
  refrigerator: "i-fridge",
  water_heater: "i-fridge",
  dehumidifier: "i-purifier",
  range_hood: "i-hood",
  oven: "i-hood",
  cooktop: "i-cooktop",
};

const BACKEND_LABEL = { mock: "Simulator", thinq: "LG ThinQ" };
const MODE_LABEL = { cool: "Cool", heat: "Heat", dry: "Dry", fan: "Fan" };
const MODES = ["cool", "heat", "dry", "fan"];

let snapshot = null;   // /api/snapshot: devices, jobs, mode
let pro = null;        // /api/proactive: risks, approvals, sensor state
let activeRoom = "All";
let currentTab = "home";
let sheetId = null;
let chipsSig = "";
let askSig = null;         // signature of the pending approval queue
let askBusy = false;
let knownAskIds = new Set(); // approvals already present when this page opened
let askInitialised = false;
let auditRows = null;     // /api/audit, FR-6 trail

/* ---------- helpers ---------- */

function esc(value) {
  return String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

async function api(path, opts) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...(opts || {}),
  });
  if (res.status === 401) {
    // Demo password gate: session expired or not signed in.
    location.href = "/login";
    throw new Error("login required");
  }
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

function findDevice(id) {
  return snapshot ? (snapshot.devices || []).find((d) => d.id === id) : null;
}

function fmtWhen(iso) {
  if (!iso) return "—";
  const when = new Date(iso);
  if (isNaN(when)) return iso;
  const now = new Date();
  const time = when.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (when.toDateString() === now.toDateString()) return `today ${time}`;
  const tomorrow = new Date(now);
  tomorrow.setDate(now.getDate() + 1);
  if (when.toDateString() === tomorrow.toDateString()) return `tomorrow ${time}`;
  return `${when.toLocaleDateString([], { month: "short", day: "numeric" })} ${time}`;
}

function cap(text) {
  const s = String(text == null ? "" : text);
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
}

function repeatShort(label) {
  const s = String(label || "").trim();
  if (!/every/i.test(s)) return "once";
  return s.replace(/\s+at\s+\d{1,2}:\d{2}\s*$/, "").trim();
}

/* ---------- voice ---------- */

/* The browser listens (Web Speech API), the text box stays permanent: a
   misheard word is fixed by typing, never by repeating yourself at a machine.
   English first because the course, the demo and the examiner are English;
   Korean is one tap away because the household is not. */
const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
const VOICE_LANGS = ["en-US", "ko-KR"];
const VOICE_PAUSE_MS = 2000;   // a pause this long means "I have finished"
const VOICE_TAIL_QUIET_MS = 900;   // a "final" this long after any audio is a guess
const VOICE_MAX_RESTARTS = 5;      // cap the pause-to-pause restarts per turn
const VOICE_MAX_MS = 15000;        // hard cap: never leave the mic stuck red forever
const IS_MOBILE = /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent || "");
let voiceLang = VOICE_LANGS[0];
let recognition = null;
let listening = false;
let ttsOn = false;
let voiceTimer = null;         // the pause that ends the turn
let voiceWatchdog = null;      // the hard cap that always closes the turn
let voiceRestarts = 0;
let voiceBase = "";            // words finalised before the current session
let voiceSaid = "";            // finalised words so far in this turn
let voiceWarned = false;       // the "I heard nothing" hint, once per turn
let voiceDone = false;         // this listening turn has already been closed
let voiceFinals = 0;           // finalised phrases the engine has handed back
let voiceInterim = "";         // the last thing the engine was still guessing at
let voiceLastHeard = 0;        // when any text last arrived from the engine

function speak(text) {
  if (!ttsOn || !("speechSynthesis" in window)) return;
  const clean = String(text || "").replace(/\s+/g, " ").trim();
  if (!clean) return;
  window.speechSynthesis.cancel();
  const utter = new SpeechSynthesisUtterance(clean);
  utter.lang = voiceLang;
  utter.rate = 0.95;  // the audience is not in a hurry
  window.speechSynthesis.speak(utter);
}

function setListening(on) {
  listening = on;
  const btn = $("#mic");
  if (btn) {
    btn.classList.toggle("listening", on);
    btn.setAttribute("aria-pressed", String(on));
  }
  // Say out loud that the turn is still open. Without this the only signal that
  // the microphone is done is the words appearing in the box, and a pause of a
  // second and a half looks identical to having been cut off.
  const input = $("#input");
  if (input) {
    if (on) input.dataset.ph = input.dataset.ph || input.placeholder;
    input.placeholder = on ? "Listening — pause when you're done" : (input.dataset.ph || "Or type here…");
  }
}

/* The engine hands back each phrase without the space that belonged between
   them: "turn on the living" and "room AC" are two phrases, and gluing them
   with + makes one word out of two. */
function glue(a, b) {
  if (!a) return b || "";
  if (!b) return a;
  if (/[\s-]$/.test(a) || /^[\s,.;:!?]/.test(b)) return a + b;
  return `${a} ${b}`;
}

/* Clear every timer and force the button out of the red state. This runs on
   EVERY exit path — pause, second tap, watchdog, error and the engine's own
   `end` — so a mobile browser that never fires `onend` cannot trap the mic. */
function stopMic() {
  clearTimeout(voiceTimer);
  voiceTimer = null;
  clearTimeout(voiceWatchdog);
  voiceWatchdog = null;
  setListening(false);
  try { if (recognition) recognition.stop(); } catch (_) { /* already stopped */ }
}

/* End the listening turn: stop the mic and leave the recognised words in the
   input box for the person to check and edit. Crucially this does NOT send —
   sending is only ever the Send button / Enter / a quick chip, so a misheard
   word can be fixed first. Safe to call twice: only the first call touches
   the text or shows a toast, but every call cleans up the UI. */
function voiceFinish() {
  const first = !voiceDone;
  voiceDone = true;
  stopMic();
  if (!first) return;
  const text = ($("#input").value || voiceSaid).replace(/\s+/g, " ").trim();
  if (text) {
    // Keep the transcript visible and editable; focus the box with the caret
    // at the end so a typo is one keystroke away, not a full re-say.
    const input = $("#input");
    input.value = text;
    input.focus();
    try { input.setSelectionRange(text.length, text.length); } catch (_) { /* ignore */ }
    toast("Tap Send to check and send, or edit first.");
  }
}

/* The pause, not the engine, decides when the sentence is over. Every result
   pushes it back, so a breath in the middle of a sentence costs nothing. The
   watchdog is deliberately NOT pushed back: one tap gets at most 15 seconds. */
function voiceArmPause() {
  clearTimeout(voiceTimer);
  voiceTimer = setTimeout(voiceFinish, VOICE_PAUSE_MS);
}

/* A voice failure must never be silent. On Samsung Internet / some Android
   browsers the SpeechRecognition object is missing, or start() throws before
   the red state is ever set — the old path just returned, so the tap looked
   dead. Put the reason in the permanent reply panel AND the toast. */
function voiceNotice(text) {
  toast(text);
  const reply = $("#replyText");
  if (reply) {
    reply.textContent = text;
    const box = $("#reply");
    if (box) { box.hidden = false; box.classList.remove("pending"); }
  }
}

function startVoice() {
  if (!SpeechRecognition) {
    voiceNotice("Voice is not available in this browser. Open this link in Chrome, or type your command below.");
    return;
  }
  // `voiceWatchdog` is also checked: if a browser got stuck with red on and
  // its state out of sync, the next tap must still close the mic and reset.
  if (listening || voiceWatchdog) { voiceFinish(); return; }
  if (!recognition) {
    recognition = new SpeechRecognition();
    recognition.interimResults = true;
    // Keep the session alive across short pauses so "turn on the living room
    // AC … and set it to 24" arrives as one sentence, on iPhone Safari too.
    // A mid-sentence pause must not end the dictation. The loop is bounded
    // (VOICE_MAX_RESTARTS) and the watchdog caps the whole turn, so this can
    // never become the infinite permission loop it was before.
    recognition.continuous = true;
    recognition.onresult = (event) => {
      if (voiceDone) return;   // a late result after the turn closed is not a new turn
      // Recompute from index 0 rather than from resultIndex: with continuous
      // on, the results list is the whole turn, and rebuilding it is idempotent
      // where appending to it is not.
      const now = Date.now();
      let finalText = "";
      let interim = "";
      let finals = 0;
      for (let i = 0; i < event.results.length; i++) {
        const result = event.results[i];
        if (result.isFinal) {
          finals++;
          finalText = glue(finalText, result[0].transcript);
        } else if (String(result[0].transcript || "").trim()) {
          interim = glue(interim, result[0].transcript);
        }
      }
      if (interim) voiceInterim = interim;

      if (finals > voiceFinals) {
        // Speech is announced before it is confirmed: while a person is
        // talking, the engine keeps handing back interim text, and the final
        // phrase lands as the confirmation of something it was already
        // guessing at. A phrase that arrives with nothing interim behind it,
        // more than a second after the last audio, was not spoken — the engine
        // filled a silence. "turn on living room" came back as "turn on living
        // room they say": the tail was invented, and because every result
        // pushed the pause timer back, a slow speaker's turn never ended on
        // their own schedule.
        const invented = voiceSaid && !voiceInterim &&
                         now - voiceLastHeard > VOICE_TAIL_QUIET_MS;
        if (invented) return;        // drop it; the pause timer keeps running
        voiceFinals = finals;
        voiceInterim = "";
      } else if (!interim) {
        return;                      // nothing new: do not extend the turn
      }

      voiceLastHeard = now;
      voiceSaid = glue(voiceBase, finalText).trim();
      // Live in the box: the user sees what was heard before it is sent, which
      // is the difference between trusting a microphone and guessing at one.
      $("#input").value = glue(voiceSaid, interim).trim();
      voiceArmPause();
    };
    recognition.onerror = (event) => {
      if (voiceDone) return;
      if (event.error === "not-allowed" || event.error === "service-not-allowed") {
        voiceNotice("Microphone access is blocked. Allow it for this site in Chrome's settings, or type your command below.");
      } else if (event.error === "no-speech") {
        // Silence, not a pause: nothing at all was captured this turn. On a
        // laptop this is usually the wrong input device; on a phone it usually
        // means the browser handed the mic over and came back empty.
        if (!voiceWarned && !voiceSaid && !$("#input").value.trim()) {
          voiceWarned = true;
          toast(IS_MOBILE
            ? "I heard nothing — tap the mic again and speak closer."
            : "I heard nothing — check which microphone Windows is using.");
        }
      } else if (event.error !== "aborted") {
        toast("Voice stopped — please type.");
      }
      // Close the turn on EVERY error. Waiting for `onend` here is what left
      // the button stuck red on phones whose recognition engine never sends it.
      voiceFinish();
    };
    recognition.onend = () => {
      if (voiceDone) { stopMic(); return; }
      // The engine ends the session at a pause even with continuous on — this
      // happens on laptop Safari/Chrome and on iPhone Safari. Restart a bounded
      // number of times, banking what was heard, so a mid-sentence pause does
      // not cut the sentence in half. The watchdog is never extended; after
      // VOICE_MAX_RESTARTS (or 15 s) the turn closes for good.
      if (listening && voiceRestarts < VOICE_MAX_RESTARTS) {
        voiceRestarts++;
        setTimeout(() => {
          if (voiceDone || !listening) return;
          voiceBase = voiceSaid;
          voiceFinals = 0;
          voiceInterim = "";
          try { recognition.start(); } catch (_) { voiceFinish(); }
        }, 250);
        return;
      }
      voiceFinish();
    };
  }
  recognition.lang = voiceLang;
  // An unsent transcript is a DRAFT, not garbage. If the engine ended early,
  // or the person tapped the mic again mid-sentence, the words already in the
  // box are kept and the next dictation is appended to them. Only Send (or a
  // deliberate edit) removes them — the mic must never silently erase work.
  const draft = ($("#input").value || "").replace(/\s+/g, " ").trim();
  voiceBase = draft;        // words already finalised and still on the screen
  voiceSaid = "";           // words NEW in this turn; voiceBase holds the draft
  voiceWarned = false;
  voiceDone = false;
  voiceFinals = 0;
  voiceInterim = "";
  voiceLastHeard = Date.now();
  voiceRestarts = 0;
  clearTimeout(voiceTimer);
  clearTimeout(voiceWatchdog);
  voiceTimer = null;
  voiceWatchdog = null;
  $("#input").value = draft;
  if (draft) toast("Keeping your draft — new words are added after it.");
  try {
    recognition.start();
    setListening(true);
    // The hard cap is set ONCE per tap. Nothing — not results, not restarts —
    // pushes it back, so no browser can keep the mic red indefinitely.
    voiceWatchdog = setTimeout(() => {
      if (voiceDone) return;
      toast("Voice timed out — check the box, or tap the mic again.");
      voiceFinish();
    }, VOICE_MAX_MS);
  } catch (err) {
    // A fresh turn whose start() throws was blocked by the browser (Samsung
    // Internet and some Android WebViews do exactly this). Do not fail
    // silently — say so on screen. A second tap never reaches here: that is
    // handled by the `listening || voiceWatchdog` branch above.
    voiceFinish();
    voiceNotice("Voice could not start in this browser. Open this link in Chrome, or type your command below.");
  }
}

function renderLangButton() {
  const btn = $("#lang");
  const ko = voiceLang.startsWith("ko");
  if (btn) {
    btn.textContent = ko ? "한국어" : "EN";
    btn.title = ko ? "한국어 음성 인식 — 누르면 영어로 전환" : "Voice language: English — tap for Korean";
    btn.setAttribute("aria-label", btn.title);
  }
  // The input hint follows the mic language so the mode is visible without
  // hunting for a tiny chip: people assumed voice was English-only because
  // nothing on screen said otherwise.
  const input = $("#input");
  if (input) {
    input.dataset.ph = ko ? "한국어로 말하거나 입력하세요…" : "Or type here…";
    // Only change the live text when the mic is idle; while listening the
    // "Listening — pause..." hint must stay visible.
    if (!listening) input.placeholder = input.dataset.ph;
  }
}

/* ---------- status: the one thing the house has to say ---------- */

function houseStatus() {
  const pending = (pro && pro.pending_approvals) || [];
  if (pending.length) {
    return { tone: "ask",
             line: pending.length === 1
               ? "The house is waiting for your answer."
               : `The house is waiting for ${pending.length} answers.`,
             detail: "Each question has its own Yes / No — silence changes nothing." };
  }
  const active = (pro && pro.active) || {};
  if (active.mold) {
    return { tone: "ok", line: "The washer is being aired.",
             detail: `Mold risk ${Math.round(active.mold.score)}/100 — handled on its own.` };
  }
  if (active.thermal) {
    return { tone: "ok", line: "The kitchen exhaust is on.",
             detail: `Thermal overload ${Math.round(active.thermal.score)}/100 — heat is being cleared.` };
  }
  return { tone: "ok", line: "Everything is fine.", detail: "No risks to deal with." };
}

function renderStatus() {
  const s = houseStatus();
  $("#status").dataset.tone = s.tone;
  $("#statusLine").textContent = s.line;
  $("#statusDetail").textContent = s.detail;
}

/* ---------- the ask: one card per Level-2 action (FR-4) ---------- */

function renderAsk() {
  const list = (pro && pro.pending_approvals) || [];
  const box = $("#askQueue");
  const sig = list.map((a) => a.id).join("|");
  if (sig !== askSig) {
    const newAsk = list.find((ap) => !knownAskIds.has(ap.id));
    askSig = sig;
    box.innerHTML = list.map((ap, i) => {
      const kind = ap.action_kind || (ap.actions && ap.actions[0] && ap.actions[0].kind) || "action";
      return `
        <div class="ask" data-ask="${esc(ap.id)}">
          <p class="ask-kicker">The house is asking
            <span class="ask-index">${i + 1} of ${list.length}</span></p>
          <p class="ask-question">${esc(ap.question || ap.summary || "")}</p>
          <div class="ask-answers">
            <button class="answer yes" data-answer="yes" data-id="${esc(ap.id)}">
              <svg viewBox="0 0 24 24"><use href="#i-check"/></svg>
              <span>Yes<small>네</small></span>
            </button>
            <button class="answer no" data-answer="no" data-id="${esc(ap.id)}">
              <svg viewBox="0 0 24 24"><use href="#i-x"/></svg>
              <span>No<small>아니요</small></span>
            </button>
          </div>
          <p class="ask-clock" data-clock="${esc(ap.id)}"></p>
        </div>`;
    }).join("");
    // Existing cards stay silent on reload. New cards are read only when the
    // resident has explicitly enabled Read aloud.
    if (newAsk && askInitialised) speak(newAsk.question || newAsk.summary);
    list.forEach((ap) => knownAskIds.add(ap.id));
    askInitialised = true;
  }
  for (const ap of list) {
    const el = box.querySelector(`[data-clock="${ap.id}"]`);
    if (!el) continue;
    const left = Math.max(0, (new Date(ap.expires_at).getTime() - Date.now()) / 1000);
    el.textContent = left > 0
      ? `Answer within ${Math.floor(left / 60)}:${String(Math.floor(left % 60)).padStart(2, "0")} — no answer changes nothing.`
      : "Time is up — nothing was changed.";
  }
}

/* ---------- the append-only trail (FR-6) ---------- */

function renderAudit() {
  const box = $("#auditLog");
  if (!box) return;
  const rows = auditRows || [];
  if (!rows.length) {
    box.innerHTML = '<p class="audit-empty">No recorded events yet.</p>';
    return;
  }
  box.innerHTML = rows.slice(0, 8).map((r) => {
    const meta = [r.action_kind,
                  r.approval_id ? `approval ${r.approval_id}` : "",
                  r.device_id, r.detail].filter(Boolean).join(" · ");
    return `<div class="audit-row">
      <span class="audit-time">${esc(String(r.ts || "").slice(11, 19))}</span>
      <span class="audit-event">${esc(r.event_type)}</span>
      <span class="audit-status">${esc(r.execution_status || r.approval_status || "")}</span>
      <span class="audit-meta">${esc(meta)}</span>
    </div>`;
  }).join("");
}

async function answer(yes, id) {
  if (askBusy || !id) return;
  askBusy = true;
  try {
    const res = await api(
      `/api/approvals/${encodeURIComponent(id)}/${yes ? "confirm" : "decline"}`,
      { method: "POST" });
    // The house reports `expired` when the deadline passed while the answer
    // was in flight, and `blocked` with a reason when revalidation refused
    // the action. Saying "Done." in either case would be a lie about devices.
    if (res && res.expired) toast("Too late — nothing was changed.");
    else if (res && res.ok === false) toast(res.reason || res.error || "That request had already closed.");
    else toast(yes ? "Done." : "Nothing changed.");
    await refresh();
    loadMessages().catch(() => {});
  } catch (err) {
    toast(`Could not reach the house: ${err.message}`);
  } finally {
    askBusy = false;
  }
}

/* ---------- rooms ---------- */

const ROOM_ORDER = ["Living Room", "Kitchen", "Bedroom", "Balcony"];

function roomStats(devices) {
  const map = new Map();
  const rooms = (pro && pro.rooms) || null;

  // Room-level readings come from the sensor stream when it is there: it knows
  // all four rooms, while the device list only knows rooms that happen to hold
  // an appliance reporting a temperature. Without this the kitchen showed "—%"
  // and the balcony "—°" — the data existed, the card just never asked for it.
  if (rooms) {
    for (const name of ROOM_ORDER) {
      const r = rooms[name] || {};
      map.set(name, {
        name,
        temps: r.temp == null ? [] : [r.temp],
        hums: r.humidity == null ? [] : [r.humidity],
        running: 0,
        total: 0,
      });
    }
  }

  for (const d of devices) {
    const room = d.room || "Other";
    if (!map.has(room)) map.set(room, { name: room, temps: [], hums: [], running: 0, total: 0 });
    const s = map.get(room);
    const st = d.state || {};
    s.total += 1;
    if (st.power) s.running += 1;
    // Only fall back to the device's own sensor when the room stream is absent.
    if (!s.temps.length && st.current_temp != null) s.temps.push(st.current_temp);
    if (!s.temps.length && st.external_temp != null) s.temps.push(st.external_temp);
    if (!s.hums.length && st.humidity != null) s.hums.push(st.humidity);
  }
  return [...map.values()];
}

function renderRooms() {
  const stats = roomStats((snapshot && snapshot.devices) || []);
  $("#rooms").innerHTML = stats.map((s) => {
    const t = s.temps.length
      ? (s.temps.reduce((a, b) => a + b, 0) / s.temps.length).toFixed(1)
      : "—";
    const h = s.hums.length
      ? Math.round(s.hums.reduce((a, b) => a + b, 0) / s.hums.length)
      : "—";
    return `<button class="room${activeRoom === s.name ? " active" : ""}" data-room="${esc(s.name)}">
      <h3>${esc(s.name)}</h3>
      <span class="temp">${t}°</span>
      <span class="meta">
        <svg viewBox="0 0 24 24"><use href="#i-drop"/></svg>${h}%
        <span>·</span>${s.running}/${s.total} on
      </span>
    </button>`;
  }).join("");

  // The horizontal tab strip above the device list uses the same data-room
  // buttons, so clicking either the card or the tab runs the one handler below.
  const names = ["All", ...stats.map((s) => s.name)];
  const tabs = $("#roomTabs");
  if (tabs) {
    tabs.innerHTML = names.map((name) =>
      `<button type="button" role="tab" data-room="${esc(name)}" ` +
      `aria-selected="${activeRoom === name}">${esc(name)}</button>`).join("");
  }
}

/* ---------- devices ---------- */

function cardSub(d) {
  const st = d.state || {};
  const on = !!st.power;
  switch (d.type) {
    case "air_conditioner":
      return on
        ? [MODE_LABEL[st.mode] || st.mode || "On",
           st.target_temp != null ? `${st.target_temp}°C` : ""].filter(Boolean).join(" ")
        : "Off";
    case "air_purifier":
      return on ? `PM2.5 ${st.pm25 == null ? "—" : st.pm25}` : "Off";
    case "washer":
      return on ? `Washing · ${st.remaining_min == null ? "?" : st.remaining_min} min`
                : (st.state === "done" ? "Cycle finished" : "Standby");
    case "refrigerator":
      return `Fridge ${st.fridge_temp == null ? "—" : st.fridge_temp}°C · ` +
             `Kitchen ${st.external_temp == null ? "—" : st.external_temp + "°C"} · ` +
             `compressor ${st.duty_cycle == null ? "—" : Math.round(st.duty_cycle * 100) + "%"}`;
    case "range_hood":
      return on ? `Exhausting · fan ${st.fan || "auto"}` : "Off";
    case "oven":
      return on ? `Heating · ${st.target_temp == null ? "—" : st.target_temp + "°C"}` : "Off";
    default:
      return on ? "On" : "Off";
  }
}

function renderDevices() {
  const all = (snapshot && snapshot.devices) || [];
  const list = activeRoom === "All" ? all : all.filter((d) => (d.room || "") === activeRoom);
  $("#deviceHead").textContent = activeRoom === "All" ? "Devices" : `Devices · ${activeRoom}`;
  const box = $("#devices");
  if (!list.length) {
    box.innerHTML = `<p class="empty">Nothing in this room.</p>`;
    return;
  }
  box.innerHTML = list.map((d) => {
    const st = d.state || {};
    const on = !!st.power;
    const icon = ICON[d.type] || "i-ac";
    return `<article class="device${on ? " on" : ""}${d.online === false ? " offline" : ""}"
                     data-open="${esc(d.id)}">
      <svg class="dev-icon" viewBox="0 0 24 24"><use href="#${icon}"/></svg>
      <div class="dev-text">
        <h3>${esc(d.name)}</h3>
        <p>${esc(cardSub(d))}</p>
      </div>
      <button class="pwr" data-power="${esc(d.id)}" data-on="${on ? 1 : 0}"
              aria-label="${on ? "Turn off" : "Turn on"} ${esc(d.name)}">
        <svg viewBox="0 0 24 24"><use href="#i-power"/></svg>
      </button>
    </article>`;
  }).join("");
}

/* ---------- quick actions ---------- */

const SCENES = [
  { key: "off", icon: "i-power", label: "All off",
    say: (room) => room === "All" ? "turn off everything in the living room"
                                  : `turn off everything in the ${room}` },
  { key: "cool", icon: "i-temp", label: "Cool 24°",
    say: (room) => room === "All"
      ? "turn on the living room AC and set it to 24 degrees"
      : `turn on the ${room} AC and set it to 24 degrees` },
  { key: "stuffy", icon: "i-drop", label: "It's stuffy",
    // Name the room. Without it the agent answers "Which room?" — a question
    // the button gives no way to answer, which is a dead end, not a dialog.
    say: (room) => room === "All" ? "it's stuffy in the living room"
                                  : `it's stuffy in the ${room}` },
];

function renderQuick() {
  $("#quick").innerHTML = SCENES.map((s) =>
    `<button data-scene="${s.key}">
      <svg viewBox="0 0 24 24"><use href="#${s.icon}"/></svg>
      <span>${esc(s.label)}</span>
    </button>`).join("");
}

/* ---------- schedule ---------- */

function renderJobs() {
  const jobs = (snapshot && snapshot.jobs) || [];
  const box = $("#jobs");
  if (!jobs.length) {
    box.innerHTML = `<p class="empty">Nothing scheduled.<br>Ask the assistant to set something.</p>`;
    return;
  }
  box.innerHTML = jobs.map((j) => `
    <div class="job${j.enabled ? "" : " disabled"}">
      <div class="job-main">
        <strong>${esc(cap(j.summary || j.device_name || "Scheduled task"))}</strong>
        <span>${esc(repeatShort(j.repeat_label) || "once")} ·
          ${j.enabled ? "next " + esc(fmtWhen(j.next_run_at)) : "disabled"}</span>
      </div>
      <button class="del" data-del="${esc(j.id)}" aria-label="Delete task">×</button>
    </div>`).join("");
}

/* ---------- chat ---------- */

function liveBuild() {
  return (snapshot && snapshot.build) || "";
}

/* ---------- chat scrolling ----------
   The transcript is its own scroll container now (see .chat in style.css).
   Nothing here touches the document: on a phone the browser scrolls the
   nearest scrollable ancestor to reveal a focused field, and the field lives
   in the talk bar, so scrolling the page was what made the transcript jump. */
function chatBox() { return $("#chat"); }

function nearBottom(el, slack = 60) {
  return el.scrollHeight - el.scrollTop - el.clientHeight <= slack;
}

function scrollChatToEnd(force = false) {
  const el = chatBox();
  if (!el) return;
  // Never yank someone who scrolled up to re-read a message.
  if (!force && !nearBottom(el)) return;
  el.scrollTop = el.scrollHeight;
}

function addMsg(role, text, message, opts = {}) {
  const el = document.createElement("div");
  el.className = `msg ${role}`;
  el.textContent = text;
  const tag = tagFor(message);
  if (tag) {
    const stamp = document.createElement("span");
    stamp.className = "stamp";
    stamp.textContent = tag;
    el.appendChild(stamp);
  }
  const trace = (message && message.payload && message.payload.trace) || [];
  if (trace.length) {
    const det = document.createElement("details");
    det.className = "trace";
    const sum = document.createElement("summary");
    const calls = trace.filter((s) => s.tool !== "offer").length;
    sum.textContent = (message.payload && message.payload.adopted)
      ? `took the rules' reading · ${calls} ${calls === 1 ? "step" : "steps"}`
      : `declined the reading · ${calls} ${calls === 1 ? "step" : "steps"}`;
    det.appendChild(sum);
    const ol = document.createElement("ol");
    trace.forEach((s) => {
      const li = document.createElement("li");
      li.textContent = s.result || s.tool;
      if (s.tool === "offer") li.className = "offer";
      ol.appendChild(li);
    });
    det.appendChild(ol);
    el.appendChild(det);
  }
  chatBox().appendChild(el);
  scrollChatToEnd(opts.force);

  // Transcript rebuilds are silent; live replies follow Read aloud.
  if (!opts.silent) speak(text);
  return el;
}

function tagFor(msg) {
  if (!msg) return null;
  const rows = [];
  const when = msg.ts || msg.created_at;
  if (when) {
    const t = new Date(when);
    rows.push(isNaN(t) ? String(when).slice(11, 16) : t.toTimeString().slice(0, 5));
  }
  // A reply written by a build that no longer runs is a historical answer;
  // marking it is the difference between reading a transcript and trusting it.
  // Only a message that carries a build can be called stale: an optimistic user
  // bubble has no payload, and stamping it "older build" a second after it was
  // typed is a false alarm — the one thing a diagnostic must never do.
  const b = (msg.payload || {}).build;
  // Build hashes are helpful in a developer console, but a care recipient
  // should never have to decide whether a perfectly ordinary answer is safe
  // to read. Version information stays available in the local development
  // tools, not in the conversation.
  return rows.length ? rows.join(" · ") : null;
}

function renderChips() {
  const devices = (snapshot && snapshot.devices) || [];
  const primary = devices.find((d) => d.type === "air_conditioner") || devices[0];
  if (!primary) return;
  const name = primary.name;
  const room = primary.room || "";
  const on = !!(primary.state || {}).power;

  const chips = [
    [`Turn ${on ? "off" : "on"} the ${name}`, on ? "Turn off" : "Turn on"],
    [`Set the ${name} to 24 degrees`, "24°C"],
    ["It's stuffy in here", "It's stuffy"],
    ["What scheduled tasks do I have?", "Schedules"],
    ["What can you help me with?", "How can you help?"],
  ];
  if (room) chips.push([`Turn off everything in the ${room}`, "Whole room"]);

  const sig = chips.map((c) => c[0]).join("|");
  if (sig === chipsSig) return;
  chipsSig = sig;
  $("#chips").innerHTML = chips
    .map(([say, label]) => `<button data-say="${esc(say)}">${esc(label)}</button>`)
    .join("");
}

async function send(text) {
  const trimmed = (text || "").trim();
  if (!trimmed) return;
  // Sending closes the current dictation turn. Otherwise a final speech
  // result can arrive after the input is cleared below and put the already
  // sent transcript back into the composer.
  if (listening || voiceWatchdog) {
    voiceDone = true;
    stopMic();
  }
  await switchTab("assistant");
  addMsg("user", trimmed, { ts: new Date().toISOString() }, { force: true });
  $("#input").value = "";
  // The agent tier takes 4–8 s on a real model. Silence for that long reads as
  // a dead app, so say something immediately and replace it when the answer
  // lands. Built by hand rather than through addMsg: a placeholder should not
  // be read aloud.
  const pending = document.createElement("div");
  pending.className = "msg assistant pending";
  pending.textContent = "Working on it…";
  chatBox().appendChild(pending);
  scrollChatToEnd(true);
  try {
    const data = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({ text: trimmed }),
    });
    pending.remove();
    addMsg("assistant", data.reply || "…", { ts: new Date().toISOString(), payload: data });
    showReply(data.reply || "", false);
    await refresh();
    return data.reply || "";
  } catch (err) {
    pending.remove();
    addMsg("system", `Request failed: ${err.message}`);
    return "";
  }
}

let chatSig = "";

async function loadMessages(force = false) {
  const data = await api("/api/messages");
  const list = data.messages || [];
  // Rebuilding the transcript for an unchanged list is not free: it resets the
  // scroll position, and with read-aloud on it re-reads every message. Compare
  // a signature first and leave the DOM alone when nothing has arrived.
  const sig = list
    .map((m, i) => `${i}:${m.role}:${(m.content || "").length}:${(m.content || "").slice(0, 24)}`)
    .join("|");
  if (!force && sig === chatSig && chatBox().children.length) return;
  chatSig = sig;
  const box = chatBox();
  box.innerHTML = "";
  for (const m of list) addMsg(m.role, m.content, m, { silent: true });
  if (!list.length) {
    addMsg("system", "Say something, or tap a suggestion below.", null, { silent: true });
  }
  requestAnimationFrame(() => scrollChatToEnd(true));
}

/* ---------- decision mode ---------- */

async function setMode(mode) {
  try {
    const data = await api("/api/mode", { method: "POST", body: JSON.stringify({ mode }) });
    if (data.snapshot) {
      snapshot = data.snapshot;
      renderAll();
    }
  } catch (err) {
    toast(`Failed: ${err.message}`);
  }
}

function renderMode() {
  const mode = (snapshot && snapshot.mode) || "cascade";
  document.querySelectorAll("[data-agent-mode]").forEach((b) => {
    const on = b.dataset.agentMode === mode;
    b.classList.toggle("active", on);
    b.setAttribute("aria-pressed", String(on));
  });
}

/* ---------- toast ---------- */

let toastTimer = null;

function toast(text) {
  const el = $("#toast");
  el.textContent = text;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 2600);
}

/* ---------- the house's last answer ---------- */

/* Kept on screen until the next one. The old path showed a reply as a toast for
   2.6 s and cut it to its first line — the answer to "it's stuffy" arrived,
   was shown in 15 px type, and was gone before anyone could read it. */
function showReply(text, readAloud = true) {
  const clean = String(text || "").trim();
  if (!clean) return;
  $("#replyText").textContent = clean;
  $("#reply").hidden = false;
  $("#reply").classList.remove("pending");
  if (readAloud) speak(clean);
}

/* Something on screen the moment the button is pressed. A 5-second wait with
   no visible change is indistinguishable from a broken app. */
function showPending(label) {
  $("#replyText").textContent = label || "Working on it…";
  $("#reply").hidden = false;
  $("#reply").classList.add("pending");
}

async function runScene(scene) {
  const phrase = scene.say(activeRoom);
  showPending();
  try {
    const data = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({ text: phrase }),
    });
    if (data.snapshot) {
      snapshot = data.snapshot;
      renderAll();
    }
    showReply(data.reply || "Done.");
  } catch (err) {
    showReply("Sorry — I could not reach the house just now.");
    toast(`Could not reach the house: ${err.message}`);
  }
}

/* ---------- device sheet ---------- */

function renderSheet() {
  const device = findDevice(sheetId);
  if (!device) return closeSheet();

  const st = device.state || {};
  const on = !!st.power;
  const caps = device.capabilities || [];
  const sub = [device.room || device.type_label, cap(device.brief)].filter(Boolean).join(" · ");

  let body = `<h2>${esc(device.name)}</h2><p class="sub">${esc(sub)}</p>`;

  if (caps.includes("temperature")) {
    const target = st.target_temp == null ? 26 : st.target_temp;
    body += `<div class="stepper">
      <button data-step="-1" ${on ? "" : "disabled"}>−</button>
      <span class="target">${target}°C</span>
      <button data-step="1" ${on ? "" : "disabled"}>+</button>
    </div>`;
  }
  if (caps.includes("mode")) {
    body += `<div class="pills">${MODES.map((mode) =>
      `<button data-mode="${mode}" class="${st.mode === mode ? "active" : ""}">${MODE_LABEL[mode]}</button>`
    ).join("")}</div>`;
  }
  body += `<button class="sheet-power${on ? " on" : ""}" data-sheet-power="${on ? 0 : 1}">
    ${on ? "Turn off" : "Turn on"}</button>`;

  $("#sheetBody").innerHTML = body;
}

function openSheet(id) {
  if (!findDevice(id)) return;
  sheetId = id;
  renderSheet();
  $("#scrim").hidden = false;
  $("#sheet").hidden = false;
}

function closeSheet() {
  sheetId = null;
  $("#scrim").hidden = true;
  $("#sheet").hidden = true;
}

async function control(deviceId, actions) {
  try {
    const data = await api("/api/control", {
      method: "POST",
      body: JSON.stringify({ device_id: deviceId, actions }),
    });
    if (data.delayed && data.reply) addMsg("system", data.reply);
    if (data.snapshot) {
      snapshot = data.snapshot;
      renderAll();
    }
  } catch (err) {
    addMsg("system", `Control failed: ${err.message}`);
  }
}

/* ---------- render ---------- */

function renderAll() {
  if (!snapshot) return;
  $("#stamp").textContent =
    `${BACKEND_LABEL[snapshot.backend] || snapshot.backend || ""} · ${snapshot.build || ""}`;
  renderStatus();
  renderAsk();
  renderAudit();
  renderRooms();
  renderDevices();
  if (!$("#quick").children.length) renderQuick();
  renderJobs();
  renderChips();
  renderMode();
  if (sheetId) renderSheet();
}

async function refresh() {
  try {
    const [snap, state, trail] = await Promise.all([
      api("/api/snapshot"),
      api("/api/proactive").catch(() => null),
      api("/api/audit?limit=12").catch(() => null),
    ]);
    snapshot = snap;
    pro = state;
    auditRows = trail && trail.audit;
    renderAll();
  } catch (err) {
    /* keep the last good snapshot rather than blanking the screen */
  }
}

/* ---------- FR-8: energy view ---------- */

function escapeHtml(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g,
    (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
}

function renderEnergy(b) {
  if (!b || $("#used") === null) return;
  $("#used").textContent = b.used_kwh;
  $("#budget").textContent = b.budget_kwh + " kWh";
  $("#remaining").textContent = b.remaining_kwh + " kWh";
  $("#cost").textContent = b.symbol + b.estimated_cost;
  $("#power").textContent = ((b.total_load_w || 0) / 1000).toFixed(2) + " kW";
  $("#mode").textContent = b.preauthorised ? "Extreme saving: acts by itself" : "Strict: asks first";
  const pct = Math.min(100, b.used_pct || 0);
  $("#barFill").style.width = pct + "%";
  $("#bar").className = "bar" + (b.used_pct > 100 ? " over" : b.used_pct > 80 ? " warn" : "");
  const field = $("#kwh");
  if (field && document.activeElement !== field) field.value = b.budget_kwh;
  const cap = $("#cap");
  if (cap) cap.textContent = b.max_kw ? b.max_kw + " kW" : "off";
  const capField = $("#maxkw");
  if (capField && document.activeElement !== capField) capField.value = b.max_kw || "";

  const rows = (b.decisions || []).slice(0, 20);
  const box = $("#decisions");
  if (!box) return;
  if (!rows.length) { box.innerHTML = '<div class="empty">No decisions yet.</div>'; return; }
  const label = { llm: "llm", rules_fallback: "rules fallback",
                  rules_override: "rules override", rules: "rules" };
  box.innerHTML = rows.map((d) => {
    const cls = d.source === "llm" ? "llm"
              : d.source === "rules_override" ? "override" : "fallback";
    const bad = d.decision === "BLOCK" ? " block" : "";
    const when = String(d.ts || "").slice(11, 16);
    return '<div class="row"><span><span class="pill ' + cls + bad + '">' +
      escapeHtml(label[d.source] || d.source) + '</span> &nbsp;' +
      escapeHtml(d.decision) + ' · ' + escapeHtml(d.device_id) + '</span>' +
      '<span class="muted">' + when + '</span></div>' +
      '<div class="note" style="margin:2px 0 10px">' + escapeHtml(d.reason) + '</div>';
  }).join("");
}

async function loadEnergy() {
  try {
    const b = await fetch("/api/budget").then((r) => r.json());
    renderEnergy(b);
  } catch (_) { /* the next refresh will retry */ }
}

/* ---------- navigation ---------- */

const TABS = ["home", "schedule", "assistant", "energy"];

async function switchTab(name) {
  if (!TABS.includes(name)) name = "home";
  const changed = name !== currentTab;
  currentTab = name;
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === name);
  });
  for (const key of TABS) {
    const view = $(`#view-${key}`);
    if (view) view.hidden = key !== name;
  }
  if (history.replaceState && location.hash !== `#${name}`) {
    history.replaceState(null, "", `#${name}`);
  }
  // Only when the tab actually changes. send() calls this on every message,
  // and rebuilding the whole transcript each time reset the scroll position
  // and re-read the history aloud. Awaited by send(), so the optimistic
  // bubbles it appends next cannot be wiped by this rebuild.
  if (name === "assistant" && changed) {
    await loadMessages().catch(() => {});
  }
  if (name === "energy") {
    await loadEnergy().catch(() => {});
  }
}

/* ---------- events ---------- */

document.addEventListener("click", (event) => {
  const target = event.target;

  if (target.closest("#save")) {
    const field = $("#kwh");
    const kwh = field ? Number(field.value) : 0;
    if (!kwh || kwh <= 0) return;
    fetch("/api/budget", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ budget_kwh: kwh, strict_mode: true }),
    }).then(() => loadEnergy()).catch(() => toast("Could not set the budget"));
    return;
  }

  if (target.closest("#saveCap")) {
    const field = $("#maxkw");
    const raw = field ? field.value.trim() : "";
    fetch("/api/budget", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ max_kw: raw === "" ? null : Number(raw) }),
    }).then((r) => r.json()).then((r) => {
      if (r.error) toast(r.error);
      else toast(r.max_kw ? `Limit set: ${r.max_kw} kW` : "Limit off");
      return loadEnergy();
    }).catch(() => toast("Could not set the limit"));
    return;
  }

  if (target.closest("#alerts")) {
    if (!("Notification" in window)) return;
    Notification.requestPermission().then((p) => {
      syncAlertState();
      if (p === "granted") toast("Alerts on — while this page is open");
    });
    return;
  }

  const answerBtn = target.closest("[data-answer]");
  if (answerBtn) {
    answer(answerBtn.dataset.answer === "yes", answerBtn.dataset.id);
    return;
  }

  const roomBtn = target.closest("[data-room]");
  if (roomBtn) {
    const name = roomBtn.dataset.room;
    activeRoom = activeRoom === name ? "All" : name;
    renderRooms();
    renderDevices();
    return;
  }

  const powerBtn = target.closest("[data-power]");
  if (powerBtn) {
    const on = powerBtn.dataset.on === "1";
    control(powerBtn.dataset.power, [{ action: "power", value: !on }]);
    return;
  }

  const stepBtn = target.closest("[data-step]");
  if (stepBtn && sheetId) {
    const device = findDevice(sheetId);
    const current = (device.state || {}).target_temp;
    const next = (current == null ? 26 : current) + Number(stepBtn.dataset.step);
    control(sheetId, [{ action: "temperature", value: Math.max(16, Math.min(30, next)) }]);
    return;
  }

  const modeBtn = target.closest("[data-mode]");
  if (modeBtn && sheetId) {
    control(sheetId, [{ action: "mode", value: modeBtn.dataset.mode }]);
    return;
  }

  const sheetPower = target.closest("[data-sheet-power]");
  if (sheetPower && sheetId) {
    control(sheetId, [{ action: "power", value: sheetPower.dataset.sheetPower === "1" }]);
    return;
  }

  const agentModeBtn = target.closest("[data-agent-mode]");
  if (agentModeBtn) {
    setMode(agentModeBtn.dataset.agentMode);
    return;
  }

  const sceneBtn = target.closest("[data-scene]");
  if (sceneBtn) {
    const scene = SCENES.find((s) => s.key === sceneBtn.dataset.scene);
    if (scene) runScene(scene);
    return;
  }

  const card = target.closest("[data-open]");
  if (card) {
    openSheet(card.dataset.open);
    return;
  }

  const tab = target.closest("[data-tab]");
  if (tab) {
    switchTab(tab.dataset.tab);
    return;
  }

  const del = target.closest("[data-del]");
  if (del) {
    api(`/api/jobs/${del.dataset.del}`, { method: "DELETE" })
      .then((data) => {
        if (data.snapshot) {
          snapshot = data.snapshot;
          renderAll();
        }
      })
      .catch(() => {});
    return;
  }

  const say = target.closest("[data-say]");
  if (say) {
    send(say.dataset.say);
    return;
  }

  if (target.id === "scrim") closeSheet();
});

$("#composer").addEventListener("submit", (event) => {
  event.preventDefault();
  send($("#input").value);
});

$("#mic").addEventListener("click", startVoice);

$("#lang").addEventListener("click", () => {
  voiceLang = VOICE_LANGS[(VOICE_LANGS.indexOf(voiceLang) + 1) % VOICE_LANGS.length];
  renderLangButton();
  toast(voiceLang.startsWith("ko")
    ? "한국어 음성 인식 — 마이크를 누르고 말하세요"
    : "English voice input — tap the mic and speak");
});

$("#tts").addEventListener("click", () => {
  ttsOn = !ttsOn;
  const btn = $("#tts");
  btn.classList.toggle("active", ttsOn);
  btn.setAttribute("aria-pressed", String(ttsOn));
  if (!ttsOn && "speechSynthesis" in window) window.speechSynthesis.cancel();
  toast(ttsOn ? "Reading replies aloud" : "Reading aloud off");
});

/* ---------- live notifications ---------- */

function notificationSupported() {
  return "Notification" in window && "EventSource" in window;
}

function syncAlertState() {
  const label = $("#alertState");
  const btn = $("#alerts");
  if (!label || !("Notification" in window)) return;
  const p = Notification.permission;
  label.textContent = p === "granted"
    ? "On — you will be notified while a page is open."
    : p === "denied"
      ? "Blocked in browser settings. Nothing to change here."
      : "Off. Enable to see approvals and budget decisions while this page is open.";
  if (btn) btn.hidden = p !== "default";
}

// Kept as a compatibility wrapper: old callers still ask for it, but the
// control now lives in the Energy view, never in the sticky masthead.
function updateNotifyButton() {
  syncAlertState();
}

// The stream carries live events from the proactive loop. Show a system
// notification for each; in-page activity already appears in the log, so a
// notification is a nudge, never the only copy of the information.
function startEventStream() {
  if (!notificationSupported() || Notification.permission !== "granted") return;
  try {
    const es = new EventSource("/api/events");
    es.onmessage = (e) => {
      let ev;
      try { ev = JSON.parse(e.data); } catch (_) { return; }
      if (!ev || !ev.title) return;
      try {
        new Notification(ev.title, {
          body: ev.body || "",
          tag: ev.kind || "home-agent",
        });
      } catch (_) { /* some browsers require a service worker registration */ }
    };
  } catch (_) { /* EventSource unavailable: in-page log still works */ }
}

/* ---------- boot ---------- */

// The enable control lives in the Energy view, never in the sticky masthead.
syncAlertState();
if (notificationSupported()) {
  // Open the event stream when permission was already granted.
  startEventStream();
}

// Demo password gate: show Sign out only when the server actually requires
// a password. A local run has auth disabled and never shows the button.
(async () => {
  try {
    const r = await fetch("/api/auth");
    const info = await r.json();
    if (info.enabled) {
      const btn = $("#signOut");
      if (btn) {
        btn.hidden = false;
        btn.addEventListener("click", async () => {
          await fetch("/api/logout", { method: "POST" }).catch(() => {});
          location.href = "/login";
        });
      }
    }
  } catch (_) { /* offline / no gate: keep local runs clean */ }
})();

refresh();
renderLangButton();
setInterval(refresh, 4000);
setInterval(renderAsk, 1000);   // the clock is the point: it has to move

const startTab = (location.hash || "").replace("#", "");
switchTab(TABS.includes(startTab) ? startTab : "home");

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}
