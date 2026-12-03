# FSD-Home

**Full Self-Driving Home Orchestration for Energy Saving**

FSD-Home is an autonomous smart-home agent that monitors simulated household conditions,
controls appliances, and manages energy use within a monthly budget. A shared decision gate is
used by the proactive loop, chat commands, scheduled tasks, and the REST API, so changing the
control path cannot bypass the household's energy or safety rules.

![tests](https://github.com/tbrobo99/FSD-Home/actions/workflows/tests.yml/badge.svg)

## Links

| Resource | Link |
|---|---|
| Live demo | [FSD-Home Hub](https://fsd-home-demo.duckdns.org/hub/#home) |
| Report | [Phase 2 PDF](<docs/archive/phase2/Phase 2 Project_C&D.pdf>) · [latest LaTeX source](docs/project_specifications_final.tex) |
| Architecture | [Full-size diagram](docs/figures/architecture-v5.png) |
| Test plan | [TEST_PLAN.md](docs/TEST_PLAN.md) |
| Evaluation | [Simulated-week results](docs/eval/week.md) |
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

Phones, laptops and the Android app reach the server over HTTPS through Caddy on AWS Lightsail
(DuckDNS name). Each server module is tagged with the functional requirement it implements, and
every device write goes through the write-before-act audit gate into SQLite. Sensor and device
state remain on the deterministic path. The LLM is on in the hosted demo: in Strict mode the AI
advisor suggests and asks first; in Extreme saving it pauses chores itself and reports what it
did. The budget gate and the rules still decide every final action, and with the model off the
rules choose instead. The detailed five-layer diagram used in the report is
[`architecture-v4.png`](docs/figures/architecture-v4.png).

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

## Run locally

The core uses only the Python standard library.

```bash
git clone https://github.com/tbrobo99/FSD-Home.git
cd FSD-Home
python run.py
```

Open `http://127.0.0.1:8848`. On Windows, `start.bat` starts the same server.

Configuration is optional. Copy `config.example.json` to `config.json` to enable an LLM or the
ThinQ adapter. Local configuration, databases, and credentials are ignored by Git.

## Demo

The hosted Hub includes five resettable situations matching its Menu:

1. **Normal** — the default household state;
2. **Wet washer** — mold-risk response;
3. **Dryer + dinner soon** — thermal-overload response;
4. **Hot night** — heat-stress response;
5. **Peak rate** — peak-load and scheduling response.

Extreme saving and the monthly budget are controls on the Energy page, not separate Menu
scenarios.

The same scenarios can be loaded locally from **Menu → Demo situations** or with:

```bash
python run.py --scenario peak
python run.py --scenario mold
python run.py --scenario oven
```

The deterministic system remains usable without an API key or network connection.

## Testing

```bash
python -m unittest discover -s tests -v
python -m eval.run --min 0.95
python -m eval.week
```

The unit suite contains 495 tests covering the decision gate, approvals, audit trail, scheduling,
load planning, energy modes, chat routing, and failure handling. GitHub Actions runs the unit and
intent-evaluation suites on Windows and Linux with Python 3.10, 3.12, and 3.13.

## Repository structure

```text
FSD-Home/
├── app/       # server, agent, policy, adapters, and web interfaces
├── docs/      # current report, diagrams, guides, results, and archive
├── eval/      # reproducible evaluation runners and dataset
├── tests/     # unit and regression tests
├── tools/     # icon generation and optional ThinQ inspection
└── run.py     # local entry point
```

Historical Phase 2 documents and superseded visual assets are retained under `docs/archive/` so
the active documentation stays easy to scan without deleting project history.

## Team

| Name | Organization |
|---|---|
| Ha Yun Kim | Department of Information Systems, Hanyang University |
| SooYoung Song | Department of Information Systems, Hanyang University |
| Ruitan Sun | Department of Information Systems, Hanyang University |
| Tang Bin | Department of Information Systems, Hanyang University |

## Scope

FSD-Home is a course prototype using simulated sensors and appliances. Energy, cost, and CO₂
figures are estimates rather than meter readings. Real-device control requires ThinQ credentials
and appliance-specific payload validation. See [`docs/DEPLOY.md`](docs/DEPLOY.md),
[`docs/APP.md`](docs/APP.md), and [`docs/THINQ_SETUP.md`](docs/THINQ_SETUP.md) for optional setup.

MIT License.
