# FSD-Home: Full Self-Driving Home Orchestration for Energy Saving

**An autonomous smart home agent that manages energy consumption, controls devices, and makes decisions based on the user's energy budget.**

A house that watches itself: a once-a-second loop over simulated sensors scores
risk indices, then acts inside a monthly energy budget the user set in advance.
Setting the budget is the pre-authorisation — inside it the agent controls
devices on its own. The budget is a **hard limit by default**: a start or an
increase that does not fit is blocked, and the gate fails closed (a budget that
cannot be read is not a budget with room left). The one exception is an
explicit, audited manual override on the console — an emergency action, not
autonomous behaviour. Non-energy risks keep the original two-level approval
policy.

![tests](https://github.com/tbrobo99/FSD-Home/actions/workflows/tests.yml/badge.svg)

## Motivation & differentiation

This project is not just a monitoring dashboard. Its main contribution is a
unified decision layer across all device control paths. The proactive loop,
chat commands, REST control API, and scheduler all use the same
`budget.can_start()` gate before starting a device or increasing its power load.

| Ordinary energy monitoring | FSD Home agent |
|---|---|
| Shows how much was used | Decides what may start under a monthly kWh budget |
| Gives the user energy information | Converts budget, tariff and device state into ALLOW / BLOCK / DELAY |
| User starts devices and picks times | Agent defers movable loads to off-peak by itself |
| User controls each device manually | Agent acts autonomously inside pre-authorised limits |

The narrow claim is deliberate: the difference is the **closed-loop budget
governance and append-only decision trail**, not a claim that commercial systems
have no automation.

## Live demo

Open the simulator-based cloud demo: **https://fsd-home-demo.duckdns.org/hub/#home**. It runs
on the simulated backend, with the same risk engine, agent, energy budget and audit trail that
drive the whole project.

- **Device-card Hub** — source `app/web/hub/`. The daily-use view: **Home** with the four risk
  scores, a room map and favourite devices; **Devices** by room; **Energy** with the monthly
  budget, the max kW limit, booked starts, weekly savings and the latest gate decisions;
  **Activity** with the savings detail and the plain-language audit trail; **Menu** with chat
  and demo situations. Power buttons go through the agent, so a start meets the same energy
  gate as a spoken command and can be booked for later.
- The LLM path is deployed and enabled in the hosted config; the deterministic rules and budget
  gate remain the final authority in every decision. The local Zhipu / `glm-4-flash` path has
  been tested directly.
- **Paper:** *Proactive Comfort Agent: Full Self-Driving Home Orchestration for Energy Saving* —
  [`docs/Phase 2 Project_C&D.pdf`](<docs/Phase 2 Project_C&D.pdf>) (IEEE conference
  template, deliverables A–D; LaTeX source alongside).

<p>
<img src="docs/figures/v5-uc1-mold.png" width="240" alt="Hub Home: the house is handling a mold risk of 81; purifier and dehumidifier lit on the room map">
<img src="docs/figures/v5-uc2-ask.png" width="240" alt="Hub approval sheet: the kitchen is getting too hot, with one Yes/No card per Level 2 action and a countdown">
<img src="docs/figures/v5-uc13-energy.png" width="240" alt="Hub Energy tab: month's kWh against the budget, the 3 kW limit with the live load, and a booked dryer start">
</p>

### Added after the Phase 2 specification

- **Two more risk indices:** HSI (heat stress, how hot the room feels to the person) and PLI
  (household power load at the peak rate). Like MRI and TOI they score 0–100 and act at 50.
- **Savings report (FR-7):** `GET /api/savings` estimates kWh saved, kWh moved off the peak,
  money and CO₂, only from actions the audit trail records as executed (`app/savings.py`).
- **Energy budget (FR-8):** `GET/POST /api/budget` and `app/budget.py` integrate simulated
  power consumption into cumulative kWh, enforce a monthly cap, and expose one `can_start()` gate used
  by the proactive loop, chat commands, the raw control API and the scheduler. A deferred
  start is queued in SQLite and re-checked when it runs. Decision provenance distinguishes
  a real LLM reply from a rules fallback and a rules override, and stores the actual
  prompt, input and output. All figures are simulator estimates, not meter readings.
- **Max kW limit (FR-8):** `POST /api/budget {"max_kw": 3.0}` limits household power demand, with
  exemptions for essential devices and safety-related actions. A washer, dryer or dishwasher that
  would push the house over it is not started but booked ("Not now … booked for 22:00") and
  checked again when due; other user-started loads are refused; cooling, the fridge and air
  cleaning are never limited. See Scenario 4.
- **Extreme saving mode:** one switch in the Energy tab (`POST /api/budget {"extreme": true}`)
  on top of Strict Mode — a peak-band limit of 70 % of max kW, no chore left running into the
  peak, cooling not set below 26 °C (running ACs eased to 26 °C at the peak), and a daily share
  of the monthly budget. Safety exemptions are unchanged. See Scenario 6.
- **LLM energy advisor:** the model looks for savings inside the household's own kWh and kW
  limits. The rules list the safe, load-lowering changes available now; the model picks up to
  three and explains each. In Strict Mode they are Yes/No questions on Home; with Extreme saving
  the house carries them out itself. See Scenario 7.
- **Simulated-week evaluation:** `python -m eval.week` replays one household for a week with and
  without the gate (`docs/eval/`). See the Evaluation section.
- **Regions:** `GET /api/regions` — Korea, the US average and six states, the UK, Germany,
  France, Spain and Italy, each with its tariff, time-of-use pair and grid emission factor and
  a source (`app/regions.py`). The Hub uses these presets for cost and CO₂ estimates; its
  interface text is English.

---

## Legacy / additional safety features

The original Phase 2 risk and approval behaviour is still active for
**non-energy safety risks**. Energy actions are different: setting the monthly
budget is the pre-authorisation, and `budget.gate()` returns ALLOW / BLOCK /
DELAY before execution. Pre-authorised energy actions do not create Tier-2 approval cards.

| Control policy | Energy actions | Non-energy safety actions |
|---|---|---|
| User authorisation | Setting the monthly budget | Per-action confirmation under the original safety policy |
| Execution | Autonomous inside the budget | May need a Tier-2 approval |
| Budget validation | Required on every path | Applied when the action starts or raises a load |
| Hard safety rules | Required: cooktop / oven / spent budget are blocked | Required |

The older loop is `sensors at 1 Hz → risk evaluation → safety policy → act or ask`.
The original Phase 2 specification included two deterministic risk indices, both scored
0–100 and triggering at 50.0:

- **MRI (Mold Risk Index)** — humidity trapped in a sealed washer drum, scored
  from drum humidity, how long it has been sealed, room temperature and the
  recent humidity trend.
- **TOI (Thermal Overload Index)** — kitchen heat load, scored from appliance
  wattage, kitchen temperature, refrigerator compressor duty cycle and a
  cooking session scheduled within the next 30 minutes.

For these **non-energy** risks, **Level 1** runs automatically and is logged
and reported. Every **Level 2** action is presented as its own approval request;
only an explicit confirmation of that request executes that action.
An optional language model may rank Level 1 candidates, but it cannot add an
action outside the whitelist, approve a Level 2 action, or replace the rules —
if the model is unavailable or returns unusable output, the rules decide.

### Original Phase 2 action whitelist (7 actions)

| Level | Action | Device |
|---|---|---|
| 1 | `ventilate_washer` | Washer drum vent |
| 1 | `dehumidifier_on` | Balcony dehumidifier |
| 1 | `purifier_on` | Living-room purifier |
| 1 | `ventilate_kitchen` | Kitchen range hood |
| 1 | `precool_kitchen` | Kitchen air conditioner |
| 2 | `stop_dryer` | Dryer |
| 2 | `preheat_cooktop` | Cooktop |

Each Level 2 action gets its **own approval request** — its own
`approval_id`, question, Yes / No buttons and deadline. Approving one can never
authorise another. Requests expire after **300 s**; declining one, or letting
it expire, leaves that appliance unchanged and starts a **30-minute** quiet
period for that risk.

Before a confirmed action reaches a device, the engine re-checks the approval,
the live risk, the device state and the safety interlocks against a fresh
sensor snapshot. If they no longer hold, the action is refused with a visible
reason and an `action.blocked` row. Preheating the cooktop is checked against
the meal rather than the risk score (stopping the dryer usually clears the
thermal index on its own): it needs `user_home` and a cooking session still
scheduled within 30 minutes, and it switches itself off if no cooking starts
after the scheduled time or its maximum run time is reached. Stopping the dryer leaves it off: once the risk clears, the
house sends one reminder and the user restarts it by hand — it is never
restarted automatically.

### Append-only safety log

`app/audit.py` is the single gate for every device change. The intent is
written **before** the adapter is called and the outcome immediately after;
if the intent cannot be persisted, nothing moves. `app/db.py` protects
`audit_log` with `BEFORE UPDATE` / `BEFORE DELETE` triggers, so rows cannot be
rewritten or removed by application code. `GET /api/audit` and the on-screen
Safety log show the same rows, linked by `approval_id`.

<img src="docs/screenshot-audit.png" width="460" alt="Append-only safety log showing action.intent, action.executed, action.blocked and dryer restart notification rows">

---

## Dataset & sensor data

All sensing in the course demo is **simulated**. `app/sensors.py` keeps room and
appliance state in memory, samples at **1 Hz**, and exposes one snapshot via
`/api/snapshot`. The UI polls REST every 4 s. The LLM is **not** called on every
sensor tick.

| Field | Unit | Source in code | Used for |
|---|---|---|---|
| `ts` | ISO timestamp | System clock in `sensors.snapshot()` | Risk history, logs and decision time |
| Room temperature | °C | Simulated `rooms` in `sensors.py` | MRI / TOI / comfort checks |
| Humidity | % | Simulated room and washer-drum values | Mold risk |
| Device state | ON/OFF, cycle, door, mode | Device adapter state + simulator `appliances` | Candidate generation; DELAY only if not yet running |
| Instantaneous draw | W | `total_load_w`, computed from simulated device draw | Power load index, live kW, `budget.accrue()` |
| Cumulative energy | kWh | `energy_state.used_kwh`, time integral of watts | Monthly budget check |
| Remaining budget | kWh | `budget_kwh - used_kwh` | ALLOW / BLOCK decision |
| Tariff and price | peak/offpeak, regional currency/kWh | `sensors.tariff` + `app/regions.py` | Move loads to off-peak; cost estimate |
| Decision provenance | source, reason, prompt, input, output | `energy_decisions`, append-only | Energy Dashboard and audit trail |

Nameplate watts in `sensors.py` use real LG model figures as simulation inputs.
They are **not** live meter readings. `budget.accrue()` computes
`kWh = watts × elapsed_seconds / 3,600,000`, so cumulative kWh is derived from
time, not from a tick count.

---

## System Architecture

The diagram below shows the main components and their connections. It is the paper's
Fig. 4: data sources, users, the optional model and the appliances sit outside the system
boundary; inside are five layers (interface, input, decision, execution, storage), and lettered
edges A–G carry the data formats printed under the figure (sensor JSON, calendar file, regional
preset, REST and event messages, model request, adapter action and ThinQ payload, audit row).
Source: `docs/figures/src/architecture-v4.html`.

![System Component Architecture](docs/figures/architecture-v4.png)

**Rules generate candidates; the LLM selects actions; rules and budget validate execution.**
The model is called only when a decision is needed, not on every sensor tick. It is enabled in the
hosted config, but the deterministic rules and budget gate make every final decision. The local
Zhipu path has been tested directly.

**The gate fails closed.** If `budget.gate()` raises — SQLite locked, the energy
row unreadable, the module itself broken — the exception is not treated as
"budget is fine". Anything that starts a device or raises a load is refused and
written to `audit_log` as `budget.gate_failed`, while power-off and
load-reducing actions stay allowed: refusing to switch something off because
the budget is unreadable would be the more dangerous of the two failures.

## LLM decision engine & prompt engineering

`app/proactive.py:_decide()` is the decision point. It runs when a risk has
rule-generated candidates. The model may only choose from those candidates;
it cannot invent an action, approve a Tier-2 request, or touch a device. The
base prompt keeps its original senior-care wording because the requirement was
to extend the working decision engine, not discard it; FR-8 adds the energy
addendum below.

Real prompt, input and output are appended to `energy_decisions` by
`_trace_decision()` and shown in the Energy Dashboard through `/api/budget`.
`source` is one of `llm`, `rules_fallback`, `rules_override`, `rules`; only an
actual model reply counts as `llm`.

### System prompt — exact base text in `app/proactive.py`

```text
You are the decision layer of a proactive smart-home agent for a
household that includes a senior. Sensors have flagged a risk; rules have
proposed candidate actions. Your job is to choose.

Choose only from the candidates, and list them in the order they should run.
You may:
- take some and leave others (a candidate whose device is offline or already in
  the wanted state should be left alone),
- reorder them when the order matters,
- take none, if the evidence says the situation is resolving on its own.

You cannot execute anything yourself.

Answer with the kind names you chose, in order, as JSON only and nothing else:
{"chosen": ["candidate_kind", "..."]}

Use an empty list, {"chosen": []}, when the right answer is to do nothing.
```

### Energy addendum — appended only for `risk.kind == "energy"`

```text
ENERGY BUDGET (when the risk kind is "energy"):
The household pre-authorised autonomous energy control by setting a monthly
kWh budget. You still choose only from the listed candidates; you never invent
an action. For each candidate that would START or raise the load of a device:
  - ALLOW  — the estimated kWh fits the remaining budget.
  - BLOCK  — the estimate would exceed the remaining budget, or the device is
             outside autonomous authority (cooktop, oven).
  - DELAY  — the device is not running yet and is movable (washer, dryer,
             dishwasher) and the band is peak. Name the off-peak time.
  - OPTIMIZE — a reversible setpoint change saves energy without stopping a plan.
Never DELAY a device that is already running: a real appliance may not support
pause and resume. Return the same JSON shape, with each chosen entry as an
object: {"kind": "...", "verdict": "ALLOW|BLOCK|DELAY|OPTIMIZE",
"reason": "one short clause", "scheduled_at": "ISO time if DELAY"}.
A BLOCK verdict you return is honoured; it is never overridden into a start.
```

### Input context built by `_decide()`

```text
Risk: <risk headline>
Drivers: <risk drivers as JSON>
User home: <occupancy.boolean>

Budget: <used_kwh> of <budget_kwh> kWh used, <remaining_kwh> kWh left, strict=<bool>.
Tariff band: <peak|offpeak>; instantaneous draw: <kW> kW.

Candidates:
- kind=<candidate.kind> tier=<1|2> device=<name> does: <label> (why: <reason>)
```

### Output contract and validation

```json
{"chosen": [{"kind": "candidate_kind", "verdict": "ALLOW|BLOCK|DELAY|OPTIMIZE", "reason": "one short clause", "scheduled_at": "ISO time if DELAY"}]}
```

The validation chain is deliberately stricter than the model:

- unknown `kind` values are rejected and written to `audit_log` as `action.blocked`;
- a model `BLOCK` is never turned into a start;
- every start is still checked by `budget.can_start()`;
- an unreachable model, bad JSON or missing `chosen` key falls back to rules;
- the final source and the raw prompt/input/output are recorded, not inferred.

### Energy advisor — exact prompt in `app/advisor.py`

The advisor asks a different question: not *which candidate* for a risk, but *which saving
is worth making now*. The rules first list the options — each one lowers the load and can be
undone, with the power it saves computed in code — and the model picks by id:

```text
You are the energy advisor of a home energy agent. The household chose its own
limits: a monthly energy budget in kWh and a maximum whole-house load in kW. The
house must stay inside them, and the household wants to save energy and money.
The rules have listed the changes that are safe right now. Each one lowers the
load, says exactly what would change and how much power it saves.
Mode: in "strict" mode the household is asked about each change you pick; in
"extreme" mode the house carries out what you pick by itself, so pick only
changes the household would accept without being asked.
Choose the changes worth making now, at most three, best first. Prefer saving
in the peak price band, keeping well inside the limits, and the smallest loss
of comfort. Choose none if nothing is worth it.
Never choose an option that is not listed. You cannot execute anything yourself.
Answer with JSON only and nothing else:
{"choose": ["A1"], "why": {"A1": "one short sentence for the household"}}
```

Unknown ids fall back to a fixed order (`rules_override`); no reply or bad JSON does too
(`rules_fallback`). The reason text is trimmed to 140 characters and shown to the household.

### Intent classification for the long tail

`app/classifier.py` is a second, deliberately smaller LLM use. When the rules
cannot read a message at all, one JSON round trip — no tools, no device ids,
no action schema — labels it `command`, `observation`, `smalltalk`,
`outside_weather` or `clarification`, with the room it names and a confidence.
A confident `command` is handed back to the cascade (tier 2 / tool loop), where
every write still passes the whitelist, the safety checks and the budget gate;
anything else only buys one clarification question or the honest weather reply,
never an action. A statement about temperature is not a command: "today is
cold" and "I am cold" ask a question or name the missing data, and a room that
IS named ("the bedroom is cold") is executed by the rules exactly as before.
With the LLM off, the cascade is unchanged — the rules answer all of these on
their own.

| Directory | File | Module / responsibility |
|---|---|---|
| `app/` | `sensors.py` | 1 Hz simulated room/appliance telemetry and tariff band |
| `app/` | `risk.py` | MRI, TOI, HSI and PLI risk indices |
| `app/` | `policy.py` | Action whitelist, energy candidates and two action levels |
| `app/` | `approval.py` | Tier-2 pending / confirmed / declined / expired requests |
| `app/` | `budget.py` | FR-8: kW/kWh/cost split, monthly budget, ALLOW/BLOCK/DELAY gate, provenance |
| `app/` | `scheduler.py` | SQLite-backed delayed jobs; re-checks budget at execution time |
| `app/` | `regions.py` | Regional price, currency, time-of-use band and CO₂ source |
| `app/` | `savings.py` | FR-7: estimates only from executed audit rows |
| `app/` | `proactive.py` | Observe–decide–act loop, real prompts, revalidation and safeguards |
| `app/` | `agent_loop.py`, `tools.py` | Tool-calling chat path; tool control also passes the budget gate |
| `app/` | `audit.py` | Write-before-act gate and append-only audit events |
| `app/` | `nlu.py`, `ko.py`, `chat.py` | Rule NLU, Korean input and text-only conversation layer |
| `app/` | `classifier.py` | No-tool intent classifier for messages the rules cannot read |
| `app/web/` | `index.html`, `app.js`, `energy.html` | Home / Schedule / Assistant / Energy tabs and Energy Dashboard |
| `app/` | `db.py` | SQLite schedules, messages, `audit_log`, `energy_state`, `energy_decisions` and triggers |
| — | `run.py` | Entry point and demo scenarios |

---

## Quick start

For the current hosted simulator demo, open
<https://fsd-home-demo.duckdns.org/hub/#home>.

To run a local development copy:

Python 3.10 or later. The core has **no third-party runtime dependencies**.

```bash
git clone https://github.com/tbrobo99/FSD-Home.git
cd FSD-Home
python run.py
```

On Windows, `start.bat` also runs the local development server.

## API surface

| Endpoint | Purpose |
|---|---|
| `GET /api/snapshot` | Devices, jobs, tariff band, instantaneous load |
| `GET /api/budget` | Monthly kWh state, cost estimate and recent decision provenance |
| `POST /api/budget` | Set the monthly budget (`budget_kwh`, the pre-authorisation act) and/or the max kW limit (`max_kw`, `null` = off) |
| `POST /api/chat` | Typed command / assistant path |
| `POST /api/control` | Direct device control; still passes `budget.gate()` (hard limit); `override` is the audited exception |
| `GET /api/proactive`, `GET /api/approvals` | Risk state and remaining non-energy Tier-2 requests |
| `GET /api/audit`, `GET /api/savings`, `GET /api/regions` | Append-only log, executed-action savings, regional tariffs |
| `GET /api/events` | Server-sent events for live status |

---

## Two paths for a message

The Assistant page separates talking from acting:

```text
user message
├─ a home command -> rule engine -> whitelist / safety -> budget gate -> audited execute
└─ anything else  -> one short text reply (glm-4-flash, or local wording offline)
```

`app/chat.py` answers greetings, thank-yous, farewells and small talk. It is
given no tools, returns a string rather than an intent, and imports none of
the adapter, approval queue, scheduler or audit writer, so a conversational
reply cannot change a device. Home words (`AC`, `set`, `temperature`, `room`),
out-of-scope topics and the named scenes (`good morning`, `good night`,
`I'm leaving`) always stay on the command path. With the model off or
unreachable, short local wording answers instead, so `hello` still works in
the fully offline demo.

The rule engine no longer guesses a device. An appliance that is not in this
house (`TV`, `toaster`, ...) is named back to the user with a question rather
than silently writing to the device from the previous turn, while `set it to
22` still refers to that device. A temperature question in a room holding
several appliances goes to the air conditioner that reports the room
temperature, not to the first device in the list.

---

## FSD demo scenarios

Start a clean peak-band demo:

```bash
python run.py --no-browser --port 8860 --scenario peak
```

### Scenario 1 — autonomous load scheduling (DELAY)

In the Assistant, type:

```text
turn on the washing machine
```

At peak price the agent does not start the washer. It creates a real scheduler
job for the next off-peak band (22:00 in the Korea preset), reports the reason,
and the scheduler re-checks the budget when the job becomes due.

```bash
curl http://127.0.0.1:8860/api/snapshot
curl http://127.0.0.1:8860/api/budget
```

### Scenario 2 — strict energy budget enforcement (BLOCK)

Set a tiny monthly budget, then try a raw control request. The direct API
bypasses the LLM but not the budget gate:

```bash
curl -X POST http://127.0.0.1:8860/api/budget \
  -H "Content-Type: application/json" \
  -d '{"budget_kwh":0.01,"strict_mode":true}'

curl -X POST http://127.0.0.1:8860/api/control \
  -H "Content-Type: application/json" \
  -d '{"device_id":"dryer","actions":[{"action":"power","value":true}]}'
```

The second request returns `403` with a reason naming the estimated kWh and the
remaining kWh. The budget is enforced by default on every path; the only
exception is `override: true`, an explicit emergency manual action that writes
its bypass and reason to the append-only audit log. It is not autonomous
behaviour, and it is not what the agent does on its own.

### Scenario 3 — autonomous energy optimization (OPTIMIZE)

With `--scenario peak`, the proactive loop sees a high household load and
creates the rule-generated `eco_ac` candidate. The agent may raise the coldest
AC setpoint by 2 °C up to 26 °C. `OPTIMIZE` is the model's verdict label; the
action still passes rules, safety and the budget gate before execution.

```bash
curl http://127.0.0.1:8860/api/audit
curl http://127.0.0.1:8860/api/savings
```

### Scenario 4 — max kW limit ("not now — later")

The monthly budget counts kWh; the max kW limit caps how much the house draws
*at once*. Set it in the Energy tab (**Max kW limit**) or:

```bash
curl -X POST http://127.0.0.1:8860/api/budget \
  -H "Content-Type: application/json" -d '{"max_kw":3.0}'
```

Then ask for a chore while the house is busy:

```text
turn on the dryer
→ Not now. The house is drawing 2.0 kW and Balcony Dryer would take it to 3.4 kW,
  over your 3 kW limit. Booked for 22:00; it will start by itself then if it fits.
```

Rules (`budget.can_start`, Strict Mode only):

| Load | Over the limit |
|---|---|
| Washer, dryer, dishwasher (not yet running) | **DELAY**: off-peak start if in the peak band, otherwise at least 30 min later |
| Other loads a user starts (e.g. dehumidifier) | **BLOCK**: switch something off first or raise the limit |
| Air conditioner, fridge, purifier, range hood | never limited (heat, food, air) |
| The proactive engine's own risk responses | never refused by the limit |

A booked job is checked again when it comes due. If the house is still too
busy it moves another 30 minutes, up to 6 hours, then reports that it did
not start. A booking is never a licence to exceed the limit later.

### Scenario 5 — the load planner (LLM-chosen, rule-checked)

With a max kW limit set, **every** start that would take the house over it — a chat or
voice command, an app power button, a booked job, the house's own action, or someone
pressing the appliance's own button — goes to the load planner (`app/loadplan.py`).
The rules prepare every honest plan, with the whole-house load after each one; the
language model picks one; the code carries it out and the household is told exactly what
changed:

| Plan | What happens |
|---|---|
| make room | raise a running AC 2°, switch off the dehumidifier, or pause a Styler / wash / dryer and finish it later — then start the request |
| delay | don't start it now; book it (off-peak in the peak band, otherwise ≥ 30 min later) |
| stop | refuse it — or switch it back off if it was started by hand |
| stop and book | started by hand: switch it off and book it for later |
| go over as little as possible | for what cannot wait or be refused (cooling): shed what can be shed, allow it, report the overshoot |

Never changed: cooling during a heat-stress risk, the dehumidifier during a mold risk, the
fridge, air cleaning, the range hood and anything cooking. Without a model, or after a bad
answer, a fixed order decides (peak band: delay first; otherwise make room first). Every
choice is in the decision ledger with its source and the real prompt, input and output.

Demo: set the limit to 3 kW, load **Peak rate**, then **Menu → Started by hand → Someone
starts the dryer**. The house switches the dryer back off and books it, and the Activity
tab shows "Moved to later: over the kW limit".

### Scenario 6 — Extreme saving

For a household that wants the house to save harder. Turn on **Extreme saving** in the
Energy tab (or `POST /api/budget {"extreme": true}`); it works on top of Strict Mode:

| Rule | What happens |
|---|---|
| Peak limit | In the peak band (and in the demo's **Peak rate**) the limit is 70 % of max kW: 3 kW → 2.1 kW |
| No chore into the peak | a washer, dryer, dishwasher or Styler whose run would cross the start of the peak is booked past it |
| Cooling ≥ 26 °C | a household command below 26 °C is eased to 26 °C; at the peak, running ACs are eased to 26 °C and the house says so — never during heat stress; heating is untouched |
| Daily share | the budget left when the day began, spread over the days left; a chore past today's share waits for tomorrow |

The fridge, air cleaning, cooking, cooling during heat stress and the dehumidifier during a
mold risk are never touched. Demo: max kW 3, Extreme saving on, **Peak rate** → both ACs are
eased to 26 °C; tap the dryer → "Not now … over your 2.1 kW peak limit (Extreme saving)".

### Scenario 7 — the LLM energy advisor

The model looks for savings, inside the limits the household chose. The rules list what is
safe now — every option lowers the load and can be undone:

| Option | Offered when |
|---|---|
| set cooling to 26 °C | an AC cools below 26 °C, under pressure (see below) |
| switch the AC off | nobody is home (never during heat stress) |
| switch the dehumidifier off | no mold risk, under pressure |
| pause a running chore and book it for after the peak | washer, dryer, dishwasher or Styler running in the peak band |

"Under pressure" means the peak band, the load at 80 % of the limit, or today's share of the
budget 80 % used. The model picks up to three and writes one sentence each; code checks the
ids. The fridge, air cleaning, the range hood, cooking, cooling during heat stress and the
dehumidifier during a mold risk are never offered.

- **Strict Mode:** a *Saving ideas* card on Home ("Set Bedroom AC from 22° to 26° · saves about
  0.16 kW · ₩35 an hour" [No] [Yes]). Nothing changes until Yes; the device is re-checked first;
  No snoozes the idea for an hour.
- **Extreme saving:** the house does it and reports it ("The AI's idea · did it on its own").
  Because every option lowers the load, it can never pass the budget or the kW limit.

It looks at most every 10 minutes, or now: **Energy → Find saving ideas now**
(`POST /api/advice/run`; answers: `POST /api/advice/<id>/accept|dismiss`). Every proposal,
answer and action is recorded (`ADVICE` in `energy_decisions` with the prompt, input and
output; `advice.*` and `channel=advisor` in `audit_log`).

### Evaluation — one simulated week, before and after

`python -m eval.week` runs the same model household for a week four times,
with every FSD start going through the real `budget.can_start()`:

| | No FSD | Peak shift only | Peak shift + 3 kW cap | Extreme saving |
|---|---:|---:|---:|---:|
| Minutes over 3 kW | 490 | 570 | 210 | 210 |
| … caused by cooking / cooling alone | 210 | 210 | 210 | 210 |
| Energy (kWh) | 128.2 | 128.2 | 128.2 | 124.7 |
| kWh in the 16–22 h peak band | 75.0 | 52.4 | 52.4 | 50.0 |
| Time-of-use cost (₩) | 23,916 | 22,068 | 22,068 | 21,394 |
| Chores done | 19 | 19 | 19 | 19 |
| Average wait (min) | 0 | 104 | 142 | 142 |

Peak shifting alone moves every chore to 22:00 and creates a new peak there
(more minutes over 3 kW than doing nothing). The cap staggers them: every
minute still over 3 kW is caused by cooking and cooling, which FSD may not
move. Shifting a load in time saves money and peak load, not energy. Extreme
saving also uses less energy (−3 % kWh, −11 % cost against no FSD), and in this
household that comes from cooling at 26 °C instead of 24 °C (40 W per °C, the
load planner's figure); its daily share is not exercised because the model's
budget is large. Full table and load curves: `docs/eval/week.md`.

![Simulated load curves](docs/eval/week.svg)

### Additional safety scenario 1 — mold risk

```bash
python run.py --scenario mold
```

MRI crosses its threshold; Level 1 actions such as washer ventilation and
dehumidification run automatically, and the interface explains what happened.

### Additional safety scenario 2 — thermal overload

```bash
python run.py --scenario oven
```

TOI detects the upcoming cooking session and concurrent appliance load.
Level 1 cooling or ventilation runs automatically; the two Level 2 actions
appear as **two separate cards**, each with its own `approval_id`. Answering
one leaves the other pending. Because the first Yes can already clear the
risk, a second Yes may be refused by pre-execution revalidation — that is the
fail-safe working, and it is written to the safety log as `action.blocked`.
Declining, ignoring, or answering after the deadline never executes them.

Useful endpoints:

```bash
curl https://fsd-home-demo.duckdns.org/api/proactive
curl https://fsd-home-demo.duckdns.org/api/approvals
curl https://fsd-home-demo.duckdns.org/api/audit
curl https://fsd-home-demo.duckdns.org/api/logs
```

### Fully offline run (recommended for a recorded walkthrough)

Point the model at a dead port and the whole loop still completes on rules:

```bash
# macOS / Linux / Git Bash
LLM_BASE_URL=http://127.0.0.1:9 python run.py --no-browser --scenario oven
```

```powershell
# Windows PowerShell
$env:LLM_BASE_URL="http://127.0.0.1:9"; python run.py --no-browser --scenario oven
```

`/api/logs` then records `proactive.decide_fallback` — the model was
unreachable and the rules took the default — while the approval cards, Level 1
actions and confirmation all behave normally. Set `DATA_DIR` to keep the
database, device states and audit log out of the working tree; a fresh
directory starts from clean device defaults.

---

## Tests

```bash
python -m unittest discover -s tests -v
python -m eval.run
python -m eval.latency
python -m eval.week
```

`docs/TEST_PLAN.md` records the historical test cases with expected / actual /
status. The current `main` was run with Python 3.11 on 2026-12-02:

```text
python -m unittest discover -s tests
Ran 495 tests in 58.9s
OK
```

The unit suite covers the risk indices, the action whitelist, per-action
approvals, pre-execution revalidation, cooktop safeguards, the append-only
audit trail, the monthly kWh budget, the max kW limit and its due-job re-check
(`tests/test_max_kw.py`), the load planner (`tests/test_loadplan.py`), Extreme saving
(`tests/test_extreme.py`), the energy advisor (`tests/test_advisor.py`), kW/kWh/cost separation, DELAY/BLOCK
decisions, scheduler re-checks, the demo password gate, live notifications,
optional preference learning, and the command / conversation split
(`tests/test_chat.py` uses a scripted model to check that a chat request carries
no tools and that no device write or audit action follows a greeting).
`eval.run` is the
intent-parser regression suite; `eval.week` is the simulated-week evaluation. `eval.latency`
measures the local check and the model-backed decision separately; **without
an LLM key only the local check half is measured**. GitHub Actions runs the
unit tests and `eval.run` on Windows and Linux with Python 3.10, 3.12 and 3.13.

---

## Limitations and deployment options

The course demo boundary is explicit: simulated sensors and appliances, no real
meter feed, no LG ThinQ connection and no mobile app. These are boundaries of
the submitted demo, not missing steps in the FSD decision loop.

- **LLM — implemented and enabled on the cloud demo:** copy
  `config.example.json` to `config.json` and fill in the `llm` section. The
  local Zhipu `glm-4-flash` path was tested directly; the hosted config has the
  model enabled, while the rules and budget gate still decide every final action.
  The `chat` section enables plain-text replies for greetings and small talk;
  `chat.enabled: false` uses short local wording. The model never owns sensor
  timing, risk calculation, approval or device safety.
- **Optional LG ThinQ adapter:** `app/devices/thinq.py`, with `dry_run` enabled
  by default. Real-device control needs the optional `thinqconnect` SDK and
  payload calibration per appliance model.
- **Demo password:** set `DEMO_PASSWORD` in the environment to require a
  password on a hosted copy. Local runs have no gate. A signed cookie keeps
  the session for 24 h; rotating the password signs everyone out.
- **Live notifications:** with `Enable alerts` the page shows browser
  notifications for Tier-2 approvals, automatic actions and the dryer
  reminder. They arrive over server-sent events while a page is open.
- **Preference learning:** off by default. When enabled it records repeated
  explicit answers so a future version could ask less often; it never skips a
  Tier-2 approval or changes the safety rules.
- **Scope:** simulated sensors and appliances for the course demonstration;
  local, single-user environment; voice input needs browser speech support,
  typing remains available.

---

## Team

| Name | Organization | Email |
| --- | --- | --- |
| Ha Yun Kim | Department of Information Systems, Hanyang University | hykim1215@hanyang.ac.kr |
| SooYoung Song | Department of Information Systems, Hanyang University | sys1109@hanyang.ac.kr |
| Ruitan Sun | Department of Information Systems, Hanyang University | sunruitan2024@126.com |
| Tang Bin | Department of Information Systems, Hanyang University | tbrobo99@outlook.com |

---

## Project documentation

- `docs/Phase 2 Project_C&D.pdf` (built on Overleaf) and `docs/project_specifications_final.tex` — the paper, *Proactive Comfort Agent: Full
  Self-Driving Home Orchestration for Energy Saving* (IEEE conference template, deliverables A–D:
  requirements, specification, architecture and implementation, use cases); figures in `docs/figures/`
- `docs/eval/` — simulated-week results (`week.md`, `week.svg`, `week.json`)
- `docs/SPECIFICATION.md`, `docs/DECISION-ENGINE-SPEC.md` — technical specification
- `docs/tex/part-a.tex`, `docs/tex/part-b.tex` — earlier IEEE LaTeX drafts
- `docs/DEPLOY.md`, `docs/APP.md` — deployment and phone interface notes

MIT License.
