# Connecting a real LG appliance (ThinQ Connect)

The simulator is the default backend. This guide is for the optional step of
controlling one real appliance — the washing machine — through the official
LG ThinQ Open API. Nothing here is required for the submitted project; the
paper's NFR-2 validates the system without physical hardware. It is a bonus
that lets us show a real device answer the same decision layer.

## 0. What we need from the appliance owner (three things only)

| # | Item | How they get it | What we do with it |
|---|------|-----------------|--------------------|
| 1 | **Personal Access Token (PAT)** | **Easiest:** `https://connect-pat.lgthinq.com` — log in with the LG ThinQ account (one-time code / QR), then create a token. Alternative (more steps): `smartsolution.developer.lge.com` → Cloud Developer → Docs → ThinQ Connect → generate PAT | Put in `config.json` → `thinq.access_token` |
| 2 | **Country code** for their LG account | Their LG account region, e.g. `KR`, `US`, `DE` | Put in `config.json` → `thinq.country_code` (default is `US`; a wrong region makes every call fail) |
| 3 | **The machine online, bound, AND with Remote Control ON** | LG ThinQ app: connect the washer to Wi-Fi, confirm it is listed and `online: true`. Open the device's ⚙ settings and turn on **Remote Control** (`원격제어`) — if the app shows `원격제어 꺼짐` / "Remote control off", the Open API can read the device but **cannot control it**. | We discover its `device_id` ourselves with the `devices` command below |

They do **not** need to install anything or touch our code. Three values are
the whole dependency.

### Message to send the appliance owner (copy/paste)

> For the demo I only need 3 things from you — no install, no code:
> 1. Open **https://connect-pat.lgthinq.com**, log in with your LG ThinQ
>    account (one-time code or QR), and create a Personal Access Token.
>    Paste the token here (private message, not the group chat).
> 2. Tell me your LG account country code (e.g. KR / US / DE).
> 3. Confirm the washer is on Wi-Fi and visible in the LG ThinQ app.
>
> That's it — we handle the rest. If the PAT page gives you any trouble,
> send a screenshot and I'll talk you through it.

If they cannot get the PAT, do not chase it: NFR-2 validates the system with
the simulator (see section 6). The real appliance is a bonus, not a blocker.

## 1. One-time setup on this machine (already done here)

```bash
py -3.11 -m pip install thinqconnect    # verified: v1.0.14
```

`thinqconnect >= 1.0` needs an `aiohttp.ClientSession` as the first argument
to `ThinQApi(...)`. Both `app/devices/thinq.py` and `tools/thinq_check.py`
were updated in this repo to create and pass it. If you use another checkout,
re-apply that fix before pasting a token.

## 2. The safe order once the three values arrive

Run these **in order**, with `dry_run` still `true` and `device_backend` still
`mock` in `config.json`:

```bash
# 1) authentication + region check
python tools/thinq_check.py ping

# 2) list devices -> copy the washer's deviceId and deviceType
python tools/thinq_check.py devices

# 3) dump that model's real capability profile
python tools/thinq_check.py profile <device_id>

# 4) (optional) inspect the live state payload
python tools/thinq_check.py status <device_id>
```

`ping` failure checklist (the tool prints this too):
1. `country_code` matches the LG account region
2. PAT has not expired and has no stray whitespace
3. ThinQ personal API is available in that country

## 3. Calibrate before any real control

`app/devices/thinq.py` → `_build_control_payload()` currently sends:

- air conditioner: `operation.airConOperation.power`, `temperature.targetTemperature`,
  `airConJobMode.currentJobMode`, `airFlow.windStrength`
- **every other device, including washer/dryer: only `operation.power`**

That is deliberately conservative. A wash/dry cycle is not the same as a
power switch, and field names differ per model. Before setting `dry_run=false`:

1. Read the `profile` output from step 2.3 and find the real keys for power /
   start / stop on this exact model (e.g. `operation`, `washerJobState`, …).
2. Align `_build_control_payload()` for `washer` / `dryer` with those keys.
3. Keep `dry_run=true` and watch the logged payload from `apply()`; it reports
   the exact dict it would send without touching hardware.
4. Only then set `thinq.dry_run=false`, and do the first real control with a
   person standing next to the machine.

**Never skip step 3.** A wrong field name can send a wrong command to hardware.

## 4. What works and what does not, honestly

Our decision layer produces these laundry actions:

| Action | Real-machine support today |
|--------|----------------------------|
| `stop_dryer` (power off) | Achievable with the generic `operation.power = POWER_OFF` — the one safe real control |
| `pause_washer` / `ventilate_washer` | **Not implemented** in the ThinQ adapter; the simulator supports them, a real washer needs model-specific keys from the profile |

State reads are also partial: `_normalize_state()` maps `power`, `mode`,
`target_temp`, `current_temp`, `fan`. A washer's `state`, `remaining_min` and
drum humidity come back as `None`, so the mold-risk (MRI) path cannot use real
washer telemetry without extra mapping. For the demo this is fine — but say
"simulated risk signal" when asked, not "measured from the machine".

## 5. Switch the backend (last step, after calibration)

In `config.json`:

```json
{
  "device_backend": "thinq",
  "thinq": {
    "access_token": "<PAT>",
    "country_code": "KR",
    "client_id": "<auto-generated on first check>",
    "dry_run": false
  }
}
```

Then `python run.py` and confirm the device list shows the real washer and
the house reacts through the same `budget.can_start()` gate as every other
control path. Keep a copy of the mock config to switch back for recording.

## 6. Fast path if the appliance is not available

Use the simulator and press the dryer's own button directly:
`POST /api/demo/press` with `{"device_id":"dryer","on":true}`.
It exercises the same load-planner → budget → audit chain and records
"Moved to later: over the kW limit" in the Activity tab.
The paper's NFR-2 explicitly allows this: no physical appliance is required.
