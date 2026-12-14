# FSD-Home: A Smart Home Agent Built for Energy Saving

**Group: Connector**, CSE406 Software Engineering, Hanyang University (2026 Fall) · LG home appliance project

| Name | Department | University |
|---|---|---|
| Ha Yun Kim | Dept. of Information Systems | Hanyang University |
| Soo Young Song | Dept. of Information Systems | Hanyang University |
| Ruitan Sun | Dept. of Information Systems | Hanyang University |
| Tang Bin | Dept. of Information Systems | Hanyang University |

**🎬 Demo video:**

[![FSD-Home demo video](https://img.youtube.com/vi/PJD2ORzbgiU/0.jpg)](https://youtu.be/PJD2ORzbgiU)

**📄 Final report (IEEE, LaTeX):** [docs/final/Connector_Final_Report.pdf](docs/final/Connector_Final_Report.pdf) ([source](docs/tex/project_final.tex))

**🌐 Live demo:** [FSD-Home Hub](https://fsd-home-demo.duckdns.org/hub/#home)

![tests](https://github.com/tbrobo99/FSD-Home/actions/workflows/tests.yml/badge.svg)

FSD-Home is a proactive smart home system that watches for indoor risks such as mold, kitchen
heat and heat stress, and keeps appliances within the user's energy budget and power limit.
In the default Strict Mode it recommends savings and asks before acting; in Extreme saving it
carries them out itself.

## Links

| Resource | Link |
|---|---|
| Final report | [Connector_Final_Report.pdf](docs/final/Connector_Final_Report.pdf) · [LaTeX source](docs/tex/project_final.tex) |
| Demo video | [YouTube](https://youtu.be/PJD2ORzbgiU) · [FSD-Home_demo.mp4](docs/final/FSD-Home_demo.mp4) |
| Presentation | [FSD-Home_presentation.pptx](docs/final/FSD-Home_presentation.pptx) |
| Live demo | [FSD-Home Hub](https://fsd-home-demo.duckdns.org/hub/#home) |
| Architecture | [System architecture (paper figure)](docs/figures/architecture-v6.png) |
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

For energy decisions, one gate allows a load, blocks it, or delays a movable appliance until
off-peak time, within a monthly kWh budget and a maximum-kW limit. The household chooses between
two modes:

- **Strict Mode (default):** the house only recommends. A delay becomes the question "Run it
  later?", an over-limit start becomes "Make room?", and saving ideas wait for *Yes*. *No* starts
  the appliance now; no answer changes nothing.
- **Extreme saving:** the house acts by itself. The language model picks each chore's start time
  from safe options (off-peak, one at a time, a wash finishing between 07:00 and 23:00), the peak
  limit is 70% of the kW limit, the air conditioner is paused for up to an hour while cooking, and
  cooling is not set below 26 °C. Cooking is never touched.

Safety-critical non-energy actions always require explicit confirmation.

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

![FSD-Home system architecture](docs/figures/architecture-v6.png)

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
| [`app/later.py`](app/later.py) | Strict Mode questions: "Run it later?" and "Make room?" |
| [`app/slotplan.py`](app/slotplan.py), [`app/keeper.py`](app/keeper.py) | Extreme saving: model-picked chore times and holding the kW limit |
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
| **1 · Autonomous scheduling — DELAY** | Load **Peak rate**, then start a washer or dryer. | Strict Mode asks "Run it later?"; *Yes* books an off-peak job under **Booked**, re-checked when it becomes due. With Extreme saving the job is booked without asking. |
| **2 · Budget enforcement — BLOCK** | Set a deliberately tiny monthly budget, then start a load. | The start is refused with estimated and remaining kWh; the same verdict appears in **Recent decisions**. |
| **3 · Proactive optimization** | Load **Peak rate** and watch the approval card. | Strict Mode asks before raising an AC setpoint or pausing the wash; with Extreme saving the house does it and reports it under **Just now**, through the same rules, gate, and audit path. |
| **4 · Maximum load — “not now, later”** | Set a 3 kW limit while the house is busy, then start the dryer. | The Hub names current and projected load and asks to book the dryer instead of crossing the limit. |
| **5 · Load planner** | With the 3 kW limit active, simulate the dryer being started at its own button. | Strict Mode asks "Make room?"; on *Yes*, or with Extreme saving, the planner makes room, delays, stops, or stops-and-books from rule-generated plans; every step and source is recorded. |
| **6 · Extreme saving** | Turn it on, set 3 kW, and load **Peak rate**. | The peak cap becomes 2.1 kW, cooling is eased to 26 °C, the model picks off-peak start times for chores, and cooling is paused while cooking to stay under the limit. |
| **7 · Energy advisor** | In Strict Mode choose **Find saving ideas now**; repeat with Extreme saving. | Strict Mode asks before a safe load-lowering change; Extreme saving carries it out and reports it. |

The environmental paths remain part of the same demonstration: **Wet washer** exercises mold
risk and automatic ventilation; **Dryer + dinner soon** exercises thermal overload and per-action
approval; **Hot night** exercises heat-stress cooling and its safety exclusions. All actions can be
traced from **Home → Just now** to **Activity** and the append-only audit trail.

For reproducibility, the same states are available with `python run.py --scenario NAME`, where
`NAME` is `peak`, `mold`, `oven`, `oven_running`, `heatwave`, or `idle`. The deterministic path
needs no API key or network connection.

## Evaluation

The report's simulated-week experiment replays the same household and requests: without FSD,
in Strict Mode with half or all of the questions answered *Yes*, and with Extreme saving. It calls
the real `budget.can_start()` path rather than a second copy of the decision rules.

![Whole-house load comparison across four runs](docs/figures/v6-eval-week.png)

| Result over the simulated week | No FSD | Strict, 50% yes | Strict, 100% yes | Extreme saving |
|---|---:|---:|---:|---:|
| Minutes above 3 kW | 490 | 277 | 210 | 10 |
| Peak-band energy | – | −16% | −33% | −37% |
| Time-of-use cost | – | −5% | −10% | −11% |
| Total energy (kWh) | 128.2 | 128.2 | 128.2 | 124.7 |
| Chores completed | 19/19 | 19/19 | 19/19 | 19/19 |
| Average wait (min) | 0 | 59 | 142 | 142 |

Strict Mode depends on the answers; the share of *Yes* is an assumption. Chores are booked one
after another after the peak, so they do not create a new peak. In Extreme saving the air
conditioner is paused during cooking; the 10 minutes left are the oven and cooktop together,
which FSD-Home does not control. Shifting a load lowers cost and peak demand but not energy; the
3% energy saving comes mainly from cooling at 26 °C. These are simulation results with the
rule-based defaults, not household meter measurements. Full assumptions and generated data are
in [the evaluation report](docs/eval/week.md).

## Verification

The three checks cover different claims: unit tests exercise implementation and failure paths;
the intent evaluation guards deterministic command routing; and the simulated week reproduces the
energy comparison above.

```bash
python -m unittest discover -s tests -v
python -m eval.run --min 0.95
python -m eval.week
```

The 592-test suite covers the decision gate, approvals, append-only audit trail, scheduling, load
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

## Team Roles

| Role | Member | Responsibilities |
|---|---|---|
| User | Ruitan Sun | Identify user needs, provide feedback, and help ensure the service meets user expectations. |
| Customer | Soo Young Song | Functional safety boundaries, Level 2 approval thresholds, audit log schema. |
| Software Developer | Tang Bin | Agentic loop (`proactive.py`), risk engine (`risk.py`), telemetry generator (`sensors.py`); safety policy and approval queue; conversational agent (`agent.py`, `nlu.py`); web interface. |
| Development Manager | Ha Yun Kim | System architecture; energy budget, load planner, Strict/Extreme modes and savings report (FR-7, FR-8); UI design and accessibility validation; LaTeX report. |

## Scope

FSD-Home is a course prototype using simulated sensors and appliances. Energy, cost, and CO₂
figures are estimates rather than meter readings. Real-device control requires ThinQ credentials
and appliance-specific payload validation. See [`docs/DEPLOY.md`](docs/DEPLOY.md),
[`docs/APP.md`](docs/APP.md), and [`docs/THINQ_SETUP.md`](docs/THINQ_SETUP.md) for optional setup.

MIT License.
