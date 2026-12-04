# FSD-Home

**A Smart Home Agent Built for Energy Saving**

CSE406 Software Engineering · LG home appliance project · **Group G15: Connector**
(Ha Yun Kim, Soo Young Song, Ruitan Sun, Tang Bin)

FSD-Home (Full Self-Driving Home Orchestration) is a proactive smart-home agent. The household
sets a monthly energy budget (kWh) and an optional maximum load (kW) once, and inside those
limits the house manages its appliances on its own. It reads the sensors every second to catch
mold, kitchen heat, heat stress and peak-load risks before they escalate: Level 1 actions run
automatically with a plain-language note, Level 2 actions ask first, and every decision is
written to an append-only audit trail. One decision gate (ALLOW, BLOCK or DELAY) sits in front
of every path that can start an appliance, so no control path can bypass the household's
limits. An opt-in Extreme saving mode saves harder and lets the AI advisor act on its own.

![tests](https://github.com/tbrobo99/FSD-Home/actions/workflows/tests.yml/badge.svg)

## Links

| Resource | Link |
|---|---|
| Live demo | [FSD-Home Hub](https://fsd-home-demo.duckdns.org/hub/#home) |
| Final paper | [FSD-Home paper (PDF)](docs/final/FSD-Home_paper.pdf) · [LaTeX source](docs/tex/project_final.tex) |
| Presentation | [FSD-Home_presentation.pptx](docs/final/FSD-Home_presentation.pptx) (demo video embedded) |
| Demo video | [FSD-Home_demo.mp4](docs/final/FSD-Home_demo.mp4) (3 min) |
| Architecture | [System architecture (paper figure)](docs/figures/architecture-v5.png) |
| Test plan | [TEST_PLAN.md](docs/TEST_PLAN.md) |
| Evaluation | [Simulated-week results](docs/eval/week.md) |
| Earlier milestone | [Phase 2 report (C & D)](<docs/archive/phase2/Phase 2 Project_C&D.pdf>) |
| Documentation | [Documentation index](docs/README.md) |

## Overview

The system samples simulated sensors once per second and evaluates four household risks:

- mold risk from humidity and washer state;
- thermal overload from kitchen temperature and appliance load;
- heat stress from temperature and humidity;
- peak-load pressure from live household power demand.

For energy decisions, the monthly budget acts as pre-authorisation. The agent may allow a load,
block it, or delay a movable appliance until off-peak time. A configurable maximum-kW limit and
Extreme saving mode add demand control and daily pacing. Safety-critical non-energy actions still
require explicit confirmation.

All sensing and appliance behaviour in the course demo are simulated. Optional LG ThinQ support
is available behind a dry-run-first adapter.

## Key features

- **One energy gate:** chat, REST, scheduler, proactive actions, and the Hub use the same budget
  and maximum-load checks.
- **Autonomous load planning:** movable appliances can be deferred, re-checked, and started when
  capacity is available.
- **Fail-safe execution:** a failed or unreadable budget check blocks load-increasing actions while
  still allowing devices to be switched off.
- **Auditable decisions:** intent and outcome are written to an append-only SQLite audit trail.
- **Optional LLM assistance:** the model may rank rule-generated options, but deterministic rules
  validate every final action.
- **Energy reporting:** the Hub shows estimated kWh, cost, CO₂, scheduled loads, and decision
  provenance.
- **Hub interface:** phone and laptop browsers open the same responsive Hub webpage, with device
  cards, energy and activity views, text chat, REST API, and live alerts.

## Architecture

![FSD-Home system architecture](docs/figures/architecture-v5.png)

Modules are grouped by the functional requirement each one implements; this is the same figure
as in the final paper. Sensor and device state remain
on the deterministic path. The optional model is called only when a decision needs ranking or
explanation; it does not own timing, approval, or device safety.

Core modules:

| Module | Responsibility |
|---|---|
| [`app/server.py`](app/server.py) | HTTP server, API, and web assets |
| [`app/proactive.py`](app/proactive.py) | Risk-to-action decision loop |
| [`app/budget.py`](app/budget.py) | Monthly kWh and maximum-kW gate |
| [`app/loadplan.py`](app/loadplan.py) | Load reduction and delayed-start planning |
| [`app/audit.py`](app/audit.py) | Write-before-act audit boundary |
| [`app/devices/`](app/devices/) | Simulator and optional ThinQ adapters |
| [`app/web/hub/`](app/web/hub/) | Main device-card interface |

## FSD demo scenarios

These are presentation flows through the implemented system, not separate mock-ups. The Hub's
five resettable situations (**Normal**, **Wet washer**, **Dryer + dinner soon**, **Hot night**, and
**Peak rate**) load deterministic sensor and appliance states; the normal 1 Hz loop, safety policy,
energy gate, audit trail, scheduler, and device adapter then produce the result.

| Scenario | Presentation action | Evidence to show |
|---|---|---|
| **1 · Autonomous scheduling — DELAY** | Load **Peak rate**, then start a washer or dryer. | The appliance stays off, an off-peak job appears under **Booked**, and the budget is re-checked when it becomes due. |
| **2 · Budget enforcement — BLOCK** | Set a deliberately tiny monthly budget, then start a load. | The start is refused with estimated and remaining kWh; the same verdict appears in **Recent decisions**. |
| **3 · Proactive optimization** | Load **Peak rate** and watch **Just now**. | The house raises an AC setpoint and pauses the wash through the same rules, gate, and audit path. |
| **4 · Maximum load — “not now, later”** | Set a 3 kW limit while the house is busy, then start the dryer. | The Hub names current and projected load and books the dryer instead of crossing the limit. |
| **5 · Load planner** | With the 3 kW limit active, simulate the dryer being started at its own button. | The planner makes room, delays, stops, or stops-and-books from rule-generated plans; every step and source is recorded. |
| **6 · Extreme saving** | Turn it on, set 3 kW, and load **Peak rate**. | The peak cap becomes 2.1 kW, cooling is eased to 26 °C, and movable chores are kept out of the peak band. |
| **7 · Energy advisor** | In Strict Mode choose **Find saving ideas now**; repeat with Extreme saving. | Strict Mode asks before a safe load-lowering change; Extreme saving carries it out and reports it. |

The environmental paths remain part of the same demonstration: **Wet washer** exercises mold
risk and automatic ventilation; **Dryer + dinner soon** exercises thermal overload and per-action
approval; **Hot night** exercises heat-stress cooling and its safety exclusions. All actions can be
traced from **Home → Just now** to **Activity** and the append-only audit trail.

For reproducibility, the same states are available with `python run.py --scenario NAME`, where
`NAME` is `peak`, `mold`, `oven`, `oven_running`, `heatwave`, or `idle`. The deterministic path
needs no API key or network connection.

## Evaluation

The report's simulated-week experiment replays the same household and requests four times:
without FSD, with peak shifting, with a 3 kW limit, and with Extreme saving. It calls the real
`budget.can_start()` path rather than a second copy of the decision rules.

![Whole-house load comparison across four energy modes](docs/figures/v5-eval-week.png)

| Result over the simulated week | No FSD | Peak shift | + 3 kW limit | Extreme saving |
|---|---:|---:|---:|---:|
| Highest load (kW) | 6.0 | 5.5 | 5.5 | 5.4 |
| Minutes above 3 kW | 490 | 570 | 210 | 210 |
| Peak-band energy (kWh) | 75.0 | 52.4 | 52.4 | 50.0 |
| Time-of-use cost (KRW) | 23,916 | 22,068 | 22,068 | 21,394 |
| Total energy (kWh) | 128.2 | 128.2 | 128.2 | 124.7 |
| Chores completed | 19/19 | 19/19 | 19/19 | 19/19 |

Peak shifting alone creates a new 22:00 peak. The 3 kW gate staggers movable chores; the remaining
over-limit minutes come from cooking and cooling, which the policy does not move. Extreme saving
reduces cost by 11% and energy by 3% against the baseline while completing every chore. These are
simulation results, not household meter measurements. Full assumptions and generated data are in
[the evaluation report](docs/eval/week.md).

## Verification

The three checks cover different claims: unit tests exercise implementation and failure paths;
the intent evaluation guards deterministic command routing; and the simulated week reproduces the
energy comparison above.

```bash
python -m unittest discover -s tests -v
python -m eval.run --min 0.95
python -m eval.week
```

The 495-test suite covers the decision gate, approvals, append-only audit trail, scheduling, load
planning, energy modes, chat routing, and fail-closed behaviour. GitHub Actions repeats the unit
and intent-evaluation suites on Windows and Linux with Python 3.10, 3.12, and 3.13.

## Repository structure

```text
FSD-Home/
├── app/       # server, agent, policy, adapters, and web interfaces
├── docs/      # current report, diagrams, guides, results, and archive
├── eval/      # reproducible evaluation runners and dataset
├── tests/     # unit and regression tests
├── tools/     # icon generation and optional ThinQ inspection
├── mobile/    # optional Android packaging; not used by the hosted demo
└── run.py     # Python server entry point
```

Historical Phase 2 documents and superseded visual assets are retained under `docs/archive/`;
all LaTeX sources, including Phase 2, are grouped under `docs/tex/`.

## Team

Group G15: Connector

| Name | Organization |
|---|---|
| Ha Yun Kim | Department of Information Systems, Hanyang University |
| Soo Young Song | Department of Information Systems, Hanyang University |
| Ruitan Sun | Department of Information Systems, Hanyang University |
| Tang Bin | Department of Information Systems, Hanyang University |

## Scope

FSD-Home is a course prototype using simulated sensors and appliances. Energy, cost, and CO₂
figures are estimates rather than meter readings. Real-device control requires ThinQ credentials
and appliance-specific payload validation. See [`docs/DEPLOY.md`](docs/DEPLOY.md),
[`docs/APP.md`](docs/APP.md), and [`docs/THINQ_SETUP.md`](docs/THINQ_SETUP.md) for optional setup.

MIT License.
