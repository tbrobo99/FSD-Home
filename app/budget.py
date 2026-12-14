"""Monthly energy budget — one gate for every path that can start a device.

FR-8. Three quantities are deliberately kept separate, because mixing them is
how an energy demo becomes a fiction:

* **watts / kilowatts** — instantaneous draw, from `sensors.snapshot()['total_load_w']`.
* **kilowatt-hours** — energy actually used, the time integral of watts. This
  is what a monthly budget is measured against.
* **money** — kWh multiplied by the region tariff (`regions.py`). A price is
  never used as a proxy for energy and energy is never called a price.

`can_start()` is the only place that decides ALLOW / BLOCK / DELAY. It is called
by the proactive loop, the chat command path, the raw control API and the
scheduler. The scheduler calls it again *at execution time*, because a job
queued under a budget that still had room must not run after the budget is
spent.

The timer itself is `scheduler.py`; this module never sleeps and never owns a
thread. A DELAY is a decision plus a job, not a model promise.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from . import db, regions

DEFAULT_BUDGET_KWH = 100.0

# Loads that can sensibly be moved to another time. A device already running
# is never assumed to support pause/resume — `can_start` refuses to DELAY it.
DELAYABLE = frozenset({"washer", "dryer", "dish_washer", "styler"})

# Safe tier: these may never be started autonomously, whatever the budget says.
# This is the hard constraint the pre-authorisation does not remove.
AUTONOMY_FORBIDDEN = frozenset({"cooktop", "oven"})

# Nominal run time used only for an *estimate*. It is labelled as an estimate
# everywhere it is shown; it is not the measured consumption of a real cycle.
NOMINAL_HOURS = {
    "washer": 1.0, "dryer": 1.0, "dish_washer": 1.0,
    "air_conditioner": 1.0, "oven": 0.5, "cooktop": 0.5,
    "refrigerator": 1.0, "dehumidifier": 1.0,
    "air_purifier": 1.0, "range_hood": 0.25, "styler": 1.0,
}

# Booked chores run one after another, this far apart (see free_slot). It is the
# nominal run time of every movable appliance above.
CHORE_SLOT_MINUTES = 60
# How long each kind of appliance can wait. Cooking cannot wait at all and is
# never moved. A wash can, but only to an hour when someone can take the wet
# laundry out: it must end between these hours. Dry clothes, dishes and the
# Styler may sit until morning.
TAKE_OUT_HOURS = (7, 23)
BOOKED_REASON = "energy budget DELAY"      # the rule reason every such job carries

# Max kW cap (instantaneous draw, not kWh). The cap moves chores; it never
# touches cooling, food or air, and it never blocks the proactive engine's
# own risk responses. Off until the user sets a limit.
CAP_EXEMPT = frozenset({"refrigerator", "air_conditioner", "air_purifier", "range_hood"})
CAP_RETRY_MINUTES = 30

# Extreme saving mode (opt-in, on top of Strict Mode). The household asks the
# house to save harder: a tighter kW limit in the peak band, no chore running
# into the peak, cooling not set below 26 °C, and a daily share of the monthly
# budget. Safety is unchanged: the fridge, air cleaning, cooking, cooling
# during heat stress and the dehumidifier during a mold risk are never touched.
EXTREME_PEAK_FACTOR = 0.7
EXTREME_MIN_COOL_C = 26
CAP_MAX_RETRIES = 12          # 12 × 30 min = give up after 6 hours
MAX_KW_RANGE = (0.5, 50.0)

# Latest whole-house draw seen by accrue(), in watts. The 1 Hz loop updates it,
# so a start can be checked against the load the house has right now.
_last_load_w: float | None = None

ALLOW, BLOCK, DELAY = "ALLOW", "BLOCK", "DELAY"

# Decision provenance. Only an actual model reply gets SOURCE_LLM.
SOURCE_LLM = "llm"
SOURCE_FALLBACK = "rules_fallback"
SOURCE_OVERRIDE = "rules_override"
SOURCE_RULES = "rules"
SOURCES = (SOURCE_LLM, SOURCE_FALLBACK, SOURCE_OVERRIDE, SOURCE_RULES)


def period_key(now: datetime | None = None) -> str:
    """Monthly billing key. Changing this string resets the budget cleanly."""
    return (now or datetime.now()).strftime("%Y-%m")


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts)
    except (ValueError, TypeError):
        return None


def configured(cfg: dict | None) -> tuple[float, bool]:
    e = (cfg or {}).get("energy") or {}
    try:
        limit = float(e.get("budget_kwh", DEFAULT_BUDGET_KWH))
    except (TypeError, ValueError):
        limit = DEFAULT_BUDGET_KWH
    return max(0.0, limit), bool(e.get("strict_mode", True))


def _ensure_period(now: datetime, cfg: dict | None) -> dict:
    """Create the row for this month if it is missing; never touch an old one."""
    key = period_key(now)
    limit, strict = configured(cfg)
    with db.conn() as c:
        row = c.execute("SELECT * FROM energy_state WHERE period_key=?", (key,)).fetchone()
        if row is None:
            c.execute(
                "INSERT INTO energy_state (period_key, used_kwh, budget_kwh, strict_mode,"
                " last_accrual_ts, updated_at) VALUES (?,?,?,?,NULL,?)",
                (key, 0.0, limit, int(strict), now.isoformat(timespec="seconds")),
            )
            row = c.execute("SELECT * FROM energy_state WHERE period_key=?", (key,)).fetchone()
        return dict(row)


def accrue(total_load_w: float, now: datetime | None = None,
           cfg: dict | None = None) -> None:
    """Add energy since the last sample: kWh = watts × elapsed_seconds / 3.6e6.

    Called from the 1 Hz loop. Sampling by elapsed time rather than by tick
    count means a paused or throttled process does not under-count, and a call
    made twice in the same second adds nothing.
    """
    global _last_load_w
    now = now or datetime.now()
    _last_load_w = max(0.0, float(total_load_w or 0.0))
    key = period_key(now)
    row = _ensure_period(now, cfg)
    last = _parse(row.get("last_accrual_ts"))
    # A clock jump backwards, or a sample from a previous month, is ignored.
    if last is None or last > now or period_key(last) != key:
        with db.conn() as c:
            c.execute("UPDATE energy_state SET last_accrual_ts=?, updated_at=? WHERE period_key=?",
                      (now.isoformat(timespec="seconds"), now.isoformat(timespec="seconds"), key))
        return
    seconds = max(0.0, (now - last).total_seconds())
    kwh = max(0.0, float(total_load_w or 0.0)) * seconds / 3_600_000.0
    if kwh <= 0:
        return
    with db.conn() as c:
        c.execute(
            "UPDATE energy_state SET used_kwh=used_kwh+?, last_accrual_ts=?, updated_at=?"
            " WHERE period_key=?",
            (kwh, now.isoformat(timespec="seconds"), now.isoformat(timespec="seconds"), key),
        )
        c.execute(
            "INSERT INTO energy_daily (day, used_kwh) VALUES (?, ?)"
            " ON CONFLICT(day) DO UPDATE SET used_kwh=used_kwh+excluded.used_kwh",
            (now.date().isoformat(), kwh),
        )


def state(now: datetime | None = None, cfg: dict | None = None,
          region: str | None = None) -> dict:
    """Snapshot for the dashboard. `power_kw` and `used_kwh` are different units."""
    now = now or datetime.now()
    row = _ensure_period(now, cfg)
    limit = float(row["budget_kwh"])
    used = float(row["used_kwh"])
    remaining = max(0.0, limit - used)
    R = regions.get(region)
    return {
        "period": row["period_key"],
        "budget_kwh": round(limit, 2),
        "used_kwh": round(used, 3),
        "remaining_kwh": round(remaining, 3),
        "used_pct": round(100.0 * used / limit, 1) if limit > 0 else 0.0,
        "strict_mode": bool(row["strict_mode"]),
        "price_per_kwh": R["price"],
        "currency": R["currency"], "symbol": R["symbol"], "decimals": R["decimals"],
        "estimated_cost": round(used * R["price"], R["decimals"]),
        "updated_at": row.get("updated_at"),
        "max_kw": max_kw(cfg),
        "load_kw": None if _last_load_w is None else round(_last_load_w / 1000.0, 2),
        "extreme": extreme(cfg),
        "peak_cap_kw": (round(max_kw(cfg) * EXTREME_PEAK_FACTOR, 2)
                        if extreme(cfg) and max_kw(cfg) else None),
        **pacing(now, cfg),
    }


def extreme(cfg: dict | None = None) -> bool:
    """Is Extreme saving on? A value set in the app wins over config.json."""
    try:
        with db.conn() as c:
            row = c.execute("SELECT value FROM energy_settings WHERE key='extreme'").fetchone()
        if row is not None:
            return row["value"] == "1"
    except Exception:
        pass
    return bool(((cfg or {}).get("energy") or {}).get("extreme", False))


def set_extreme(on: bool, now: datetime | None = None) -> bool:
    now = now or datetime.now()
    with db.conn() as c:
        c.execute(
            "INSERT INTO energy_settings (key, value, updated_at) VALUES ('extreme', ?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            ("1" if on else "0", now.isoformat(timespec="seconds")),
        )
    return bool(on)


def today_used(now: datetime | None = None) -> float:
    now = now or datetime.now()
    try:
        with db.conn() as c:
            row = c.execute("SELECT used_kwh FROM energy_daily WHERE day=?",
                            (now.date().isoformat(),)).fetchone()
        return float(row["used_kwh"]) if row else 0.0
    except Exception:
        return 0.0


def pacing(now: datetime | None = None, cfg: dict | None = None) -> dict:
    """Today's fair share of the monthly budget: what was left when the day
    began, spread evenly over the days left in the month (today included)."""
    now = now or datetime.now()
    row = _ensure_period(now, cfg)
    today = today_used(now)
    before_today = max(0.0, float(row["used_kwh"]) - today)
    nxt = (now.replace(day=28) + timedelta(days=4)).replace(day=1)
    days_left = (nxt.date() - now.date()).days
    allowance = max(0.0, float(row["budget_kwh"]) - before_today) / max(1, days_left)
    return {"today_used_kwh": round(today, 3), "today_allowance_kwh": round(allowance, 3)}


def max_kw(cfg: dict | None = None) -> float | None:
    """The household's instantaneous cap in kW, or None when it is off.

    A value the user set (stored in SQLite) wins over config.json.
    """
    raw = None
    try:
        with db.conn() as c:
            row = c.execute("SELECT value FROM energy_settings WHERE key='max_kw'").fetchone()
        if row is not None:
            raw = row["value"]
        else:
            raw = ((cfg or {}).get("energy") or {}).get("max_kw")
    except Exception:
        raw = ((cfg or {}).get("energy") or {}).get("max_kw")
    try:
        v = float(raw) if raw not in (None, "") else 0.0
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def set_max_kw(kw: float | None, now: datetime | None = None) -> float | None:
    """Set (or clear, with None / 0) the max kW cap. Returns the stored value."""
    now = now or datetime.now()
    value = None
    if kw:
        value = float(kw)
        lo, hi = MAX_KW_RANGE
        if not lo <= value <= hi:
            raise ValueError(f"max_kw must be between {lo:g} and {hi:g}")
    with db.conn() as c:
        c.execute(
            "INSERT INTO energy_settings (key, value, updated_at) VALUES ('max_kw', ?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            ("" if value is None else str(value), now.isoformat(timespec="seconds")),
        )
    return value


def set_budget(kwh: float, strict_mode: bool | None = None,
               now: datetime | None = None) -> dict:
    """Set the monthly budget. The house acts on energy without asking only
    in Extreme saving (`later.asks`); a budget alone authorises nothing."""
    now = now or datetime.now()
    _ensure_period(now, {"energy": {"budget_kwh": kwh,
                                    "strict_mode": strict_mode if strict_mode is not None else True}})
    with db.conn() as c:
        if strict_mode is None:
            c.execute("UPDATE energy_state SET budget_kwh=?, updated_at=? WHERE period_key=?",
                      (float(kwh), now.isoformat(timespec="seconds"), period_key(now)))
        else:
            c.execute("UPDATE energy_state SET budget_kwh=?, strict_mode=?, updated_at=?"
                      " WHERE period_key=?",
                      (float(kwh), int(strict_mode), now.isoformat(timespec="seconds"), period_key(now)))
    return state(now)


def power_w(device: dict | None, actions: list[dict]) -> float:
    """Instantaneous draw change implied by a proposed action, in watts."""
    if not device:
        return 0.0
    dtype = device.get("type", "")
    caps = set()
    for a in actions:
        caps.add(a.get("action"))
    if dtype == "air_conditioner":
        base = 845.0
        temp = next((a.get("value") for a in actions if a.get("action") == "temperature"), None)
        if temp is not None:
            base = max(127.0, 845.0 - (int(temp) - 22) * 40.0)
        return base if ("power" not in caps or any(
            a.get("action") == "power" and a.get("value") for a in actions)) else 0.0
    if dtype == "refrigerator":
        return 100.0
    if dtype == "washer":
        return 500.0
    if dtype == "dryer":
        return 1400.0
    if dtype == "oven":
        return 2200.0
    if dtype == "cooktop":
        return 2000.0
    if dtype == "dish_washer":
        return 1600.0
    if dtype == "dehumidifier":
        return 300.0
    if dtype == "range_hood":
        return 150.0
    if dtype == "air_purifier":
        return 40.0
    if dtype == "styler":
        return 1000.0   # nominal (see sensors.BASE_LOAD_W)
    return 0.0


def estimate_kwh(device: dict | None, actions: list[dict]) -> float:
    """Estimated energy of one proposed start. An estimate, never a measurement."""
    if not device:
        return 0.0
    hours = NOMINAL_HOURS.get(device.get("type", ""), 0.5)
    return round(power_w(device, actions) * hours / 1000.0, 4)


def _offpeak_time(now: datetime, region: dict) -> datetime:
    """Next start of the off-peak band. Falls back to 22:00 local."""
    hours = region.get("peak_hours") or "16-22"
    try:
        end = int(str(hours).split("-")[1])
    except (IndexError, ValueError):
        end = 22
    # Added as hours, so a peak that ends at 24 is midnight and not an error.
    candidate = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(hours=end)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate


def _slot_minutes(dtype: str, against: str) -> int:
    """How long a booked `dtype` keeps the queue before `against` may start.

    A wash keeps the hour after it too: the dryer is asked for the moment it
    ends, and wet laundry should not wait behind another chore."""
    return CHORE_SLOT_MINUTES * (2 if dtype == "washer" and against != "dryer" else 1)


def booked_chores(device_id: str, type_of) -> list[tuple[datetime, str, dict]]:
    """(start, type, job) of every other chore waiting for its time, soonest first."""
    out = []
    for job in db.list_jobs(only_enabled=True):
        if (job["device_id"] == device_id
                or (job.get("rule") or {}).get("reason") != BOOKED_REASON):
            continue
        try:
            out.append((datetime.fromisoformat(job["next_run_at"]), type_of(job["device_id"]), job))
        except (TypeError, ValueError):
            continue
    return sorted(out, key=lambda x: x[0])


def start_ok(t: datetime, dtype: str) -> bool:
    """May a booked `dtype` start at `t`, seen from the people at home?"""
    if dtype != "washer":
        return True
    end = t + timedelta(minutes=CHORE_SLOT_MINUTES)
    return TAKE_OUT_HOURS[0] * 60 <= end.hour * 60 + end.minute <= TAKE_OUT_HOURS[1] * 60


def slot_fits(t: datetime, dtype: str, taken: list[tuple[datetime, str]]) -> bool:
    """Would a `dtype` started at `t` overlap none of the `taken` starts?"""
    return not any(start < t + timedelta(minutes=_slot_minutes(dtype, other))
                   and t < start + timedelta(minutes=_slot_minutes(other, dtype))
                   for start, other in taken)


def free_slot(base: datetime, region: dict, device_id: str, type_of,
              also_taken: list[tuple[datetime, str]] | None = None) -> datetime:
    """First start at or after `base` that overlaps no other booked chore.

    Booking every chore for the moment the peak ends only moves the peak, so
    booked chores run one after another, in the order they were booked. The
    device's own booking is ignored: asking twice keeps the same slot. This
    only spreads the starts; the gate still re-checks each one when it is due.
    `type_of(device_id)` is the appliance type; `also_taken` holds (start, type).
    """
    mine = type_of(device_id)
    taken = list(also_taken or []) + [(s, t) for s, t, _ in booked_chores(device_id, type_of)]
    t = base
    while t < base + timedelta(days=1) and not _in_peak(t, region):
        clash = [start + timedelta(minutes=_slot_minutes(other, mine))
                 for start, other in taken if not slot_fits(t, mine, [(start, other)])]
        if clash:
            t = max(clash)
        elif not start_ok(t, mine):
            t += timedelta(minutes=30)
        else:
            return t
    # Nothing is free before the next peak: start at `base` after all and let
    # the kW limit sort it out when the booking comes due.
    return base


def can_start(adapter, device_id: str, actions: list[dict], *,
              now: datetime | None = None, cfg: dict | None = None,
              region: str | None = None, load_w: float | None = None,
              channel: str = "") -> dict:
    """The single ALLOW / BLOCK / DELAY decision used by all four paths.

    `autonomous=True` means no human is in the loop; the hard safety set still
    applies. DELAY is offered only for a device that is *not yet running* —
    we do not assume a real washer can be paused and resumed.
    """
    now = now or datetime.now()
    dev = adapter.get_device(device_id)
    s = state(now, cfg, region)
    est = estimate_kwh(dev, actions or [])
    R = regions.get(region)
    band = "peak" if _in_peak(now, R) else "offpeak"

    def type_of(i: str) -> str:
        return (adapter.get_device(i) or {}).get("type", "")

    base = {
        "device_id": device_id,
        "device": (dev or {}).get("name") or device_id,
        "power_kw": round(power_w(dev, actions or []) / 1000.0, 3),
        "estimated_kwh": est,
        "remaining_kwh": s["remaining_kwh"],
        "budget_kwh": s["budget_kwh"],
        "used_kwh": s["used_kwh"],
        "band": band,
        "strict_mode": s["strict_mode"],
    }
    if not dev:
        # Device existence is the adapter's concern, not the budget's. A fake
        # adapter in a unit test, or a new backend that only implements apply(),
        # must not be turned into a budget BLOCK. `audit.execute` still rejects
        # a genuinely missing device.
        return {**base, "decision": ALLOW,
                "reason": "budget cannot identify device; deferred to adapter"}
    if not dev.get("online", True):
        return {**base, "decision": ALLOW,
                "reason": "offline; deferred to adapter"}

    # "start" is how the washer's Remote Start button reaches this gate: it
    # launches the pre-selected program on the appliance itself, so it draws
    # the same power as a power-on and must pass the same FR-8 checks. Treating
    # it as "not a starting action" would leave that UI path ungated.
    starts = any(
        (a.get("action") == "power" and a.get("value")) or a.get("action") == "start"
        for a in (actions or [])
    )
    if not starts and not any(a.get("action") == "temperature" for a in (actions or [])):
        return {**base, "decision": ALLOW, "reason": "not a starting action"}

    # Hard safety set: pre-authorisation never extends to heating appliances.
    if dev.get("type") in AUTONOMY_FORBIDDEN:
        return {**base, "decision": BLOCK,
                "reason": f"{dev['type']} is outside autonomous authority"}

    if s["strict_mode"] and est > 0 and est > s["remaining_kwh"]:
        return {**base, "decision": BLOCK,
                "reason": (f"estimated {est:.2f} kWh exceeds "
                           f"{s['remaining_kwh']:.2f} kWh remaining this month")}

    ext = s["strict_mode"] and extreme(cfg)
    # The demonstration's "peak rate" situation sets the band in the simulator;
    # Extreme saving honours it as well as the clock.
    ext_peak = ext and (band == "peak" or _house.get("tariff") == "peak")
    movable_start = (dev.get("type") in DELAYABLE and starts and not _is_running(dev))

    # Extreme saving 1: a daily share of the monthly budget. A chore that would
    # take today past its share waits for tomorrow; nothing else is refused.
    if ext and movable_start and est > 0:
        p = pacing(now, cfg)
        if p["today_used_kwh"] + est > p["today_allowance_kwh"]:
            when = free_slot((now + timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0), R, device_id, type_of)
            return {**base, "decision": DELAY, "label": "DELAY",
                    "reason": (f"Extreme saving: today's share of the budget is "
                               f"{p['today_allowance_kwh']:.1f} kWh and {p['today_used_kwh']:.1f} kWh "
                               f"is used; booked for tomorrow {when:%H:%M}"),
                    "scheduled_at": when.isoformat(timespec="minutes"), "extreme": "pacing"}

    # Max kW cap: would this start push the whole house over the user's limit?
    # The load planner (app/loadplan.py) prepares every honest plan -- make
    # room, delay, refuse, or go over as little as possible -- and the model,
    # or the fixed rule order without one, picks one.
    cap = max_kw(cfg)
    if cap and ext_peak:
        # Extreme saving 2: a tighter limit while electricity is dearest.
        cap = round(cap * EXTREME_PEAK_FACTOR, 2)
    load = _last_load_w if load_w is None else float(load_w)
    if (s["strict_mode"] and cap and starts and load is not None
            and not _is_running(dev)):
        add = power_w(dev, actions or [])
        after_kw = (load + add) / 1000.0
        if after_kw > cap:
            return _plan_over_cap(adapter, dev, add, load, cap, band, now, R,
                                  channel, cfg, {**base, "limit": "max_kw", "max_kw": cap,
                                                 **({"limit_name": "peak limit (Extreme saving)"}
                                                    if cap != max_kw(cfg) else {}),
                                                 "load_kw": round(load / 1000.0, 2),
                                                 "after_kw": round(after_kw, 2)})

    # DELAY only for a not-yet-running, movable load during the peak band.
    if (band == "peak" and dev.get("type") in DELAYABLE and starts
            and not _is_running(dev)):
        when = free_slot(_offpeak_time(now, R), R, device_id, type_of)
        return {**base, "decision": DELAY,
                "reason": f"peak band; moved to off-peak at {when.strftime('%H:%M')}",
                "scheduled_at": when.isoformat(timespec="minutes")}

    # Extreme saving 3: a chore that would still be running when the peak
    # starts is moved past it, not only one started inside it.
    if ext and movable_start and band != "peak" and R.get("peak_hours"):
        try:
            a = int(str(R["peak_hours"]).split("-")[0])
        except (ValueError, IndexError):
            a = None
        if a is not None:
            peak_start = now.replace(hour=a, minute=0, second=0, microsecond=0)
            run_end = now + timedelta(hours=NOMINAL_HOURS.get(dev.get("type", ""), 1.0))
            if now < peak_start < run_end:
                when = free_slot(_offpeak_time(now, R), R, device_id, type_of)
                return {**base, "decision": DELAY, "label": "DELAY",
                        "reason": (f"Extreme saving: it would still be running when the peak "
                                   f"starts at {peak_start:%H:%M}; booked for {when:%H:%M}"),
                        "scheduled_at": when.isoformat(timespec="minutes"), "extreme": "spill"}

    return {**base, "decision": ALLOW, "reason": "within budget"}


def eco_setpoints(dev: dict | None, actions: list[dict]) -> str | None:
    """Extreme saving 4: cooling is not set below 26 °C. Changes `actions` in
    place (every caller then sends the changed command) and says what changed."""
    if not dev or dev.get("type") != "air_conditioner":
        return None
    mode = next((a.get("value") for a in actions if a.get("action") == "mode"), None) \
        or (dev.get("state") or {}).get("mode") or "cool"
    if mode not in ("cool", "auto", "dry"):
        return None
    for a in actions:
        if a.get("action") == "temperature":
            try:
                t = float(a.get("value"))
            except (TypeError, ValueError):
                continue
            if t < EXTREME_MIN_COOL_C:
                a["value"] = EXTREME_MIN_COOL_C
                return (f"Extreme saving: cooling set to {EXTREME_MIN_COOL_C}° "
                        f"instead of {t:g}°.")
    return None


# What the engine last saw: risks above threshold and presence. The planner
# uses it to keep cooling during heat stress and the dehumidifier during mold.
_house = {"firing": set(), "user_home": None, "tariff": None}


def adjust_load(delta_w: float) -> None:
    """Keep the latest load honest between ticks when the planner switches
    something on or off, so a second start in the same second sees it."""
    global _last_load_w
    if _last_load_w is not None:
        _last_load_w = max(0.0, _last_load_w + float(delta_w))


def observe(firing: set[str], user_home: bool | None, tariff: str | None = None) -> None:
    _house["firing"] = set(firing)
    _house["user_home"] = user_home
    _house["tariff"] = tariff


def _plan_over_cap(adapter, dev, add, load, cap, band, now, region, channel, cfg, over):
    from . import loadplan
    try:
        devices = loadplan.devices_with_state(adapter)
    except Exception:
        devices = []
    plans = loadplan.build_plans(dev=dev, add_w=add, load_w=load, cap_kw=cap,
                                 devices=devices, firing=_house["firing"],
                                 user_home=_house["user_home"], band=band, now=now,
                                 region=region, channel=channel,
                                 type_of=lambda i: (adapter.get_device(i) or {}).get("type", ""))
    facts = loadplan.facts_text(dev=dev, add_w=add, load_w=load, cap_kw=cap, band=band,
                                user_home=_house["user_home"], firing=_house["firing"],
                                who={"engine": "the house itself", "scheduler": "a booked job",
                                     "chat": "the household (command)", "tool": "the household (command)",
                                     "manual": "the household (app control)"}.get(channel, channel))
    plan, source, trace = loadplan.choose(cfg, plans, facts, band)
    lim = over.get("limit_name", "limit")
    why = (f"starting it would take the house to {over['after_kw']:.1f} kW, "
           f"over your {cap:g} kW {lim}")
    extra = {"plan": plan["kind"], "plan_text": plan["text"], "source": source, "trace": trace,
             "plan_after_kw": plan["after_kw"]}
    k = plan["kind"]
    if k == loadplan.DELAY:
        return {**over, **extra, "decision": DELAY, "label": "DELAY", "reason": why,
                "scheduled_at": plan["book"]}
    if k == loadplan.STOP:
        return {**over, **extra, "decision": BLOCK, "label": "BLOCK",
                "reason": why + "; switch something off first or raise the limit"}
    note = loadplan.describe(plan, cap, lim)
    if k == loadplan.MAKE_ROOM:
        return {**over, **extra, "decision": ALLOW, "label": "MAKE_ROOM",
                "reason": note, "pre_steps": plan["steps"], "note": note}
    if k == loadplan.OVER:
        return {**over, **extra, "decision": ALLOW, "label": "ALLOW_OVER",
                "reason": note, "pre_steps": plan["steps"], "note": note}
    return {**over, **extra, "decision": ALLOW, "reason": plan["text"]}


def _next_slot(now: datetime, minutes: int) -> datetime:
    """`minutes` from now, rounded up to the next half hour."""
    t = now + timedelta(minutes=minutes)
    t = t.replace(second=0, microsecond=0)
    if t.minute not in (0, 30):
        t += timedelta(minutes=(30 - t.minute % 30))
    return t


def _in_peak(now: datetime, region: dict) -> bool:
    hours = region.get("peak_hours")
    if not hours:
        return False
    try:
        a, b = (int(x) for x in str(hours).split("-")[:2])
    except (ValueError, IndexError):
        return False
    h = now.hour
    return (a <= h < b) if a < b else (h >= a or h < b)


def _is_running(dev: dict) -> bool:
    return bool(dev.get("state", {}).get("power") or
                dev.get("state", {}).get("cycle") == "washing")


def gate(adapter, device_id: str, actions: list[dict], *,
         now: datetime | None = None, cfg: dict | None = None,
         region: str | None = None, channel: str = "device",
         judge: str = SOURCE_RULES, context: dict | None = None,
         prompt: str | None = None, model_input: str | None = None,
         model_output: str | None = None) -> dict:
    """Check the budget, append the decision, then return the verdict.

    A BLOCK here happens *before* `audit.execute`, so `write-before-act` still
    holds for everything that actually reaches an adapter.
    """
    now = now or datetime.now()
    eco = None
    if channel != "engine" and extreme(cfg) and state(now, cfg, region)["strict_mode"]:
        # The house's own risk responses (heat-stress cooling, kitchen
        # pre-cooling) keep their setpoints; household commands are eased.
        try:
            eco = eco_setpoints(adapter.get_device(device_id), actions)
        except Exception:
            eco = None
    v = can_start(adapter, device_id, actions, now=now, cfg=cfg, region=region,
                  channel=channel)
    _ai_slot(adapter, device_id, v, now, cfg, region, channel)
    if v["decision"] == ALLOW and v.get("pre_steps"):
        from . import later
        if later.asks(cfg, now):
            # Outside Extreme saving nothing else is switched off unasked: the
            # start goes ahead and making room for it becomes a question.
            q = later.ask_room(v["device"], v.pop("pre_steps"), v.get("load_kw", 0.0)
                               + v.get("power_kw", 0.0), v.get("max_kw") or max_kw(cfg) or 0.0,
                               now=now)
            v.update(label="ASK", asked=q["id"], note=q["question"], reason=q["question"])
    if eco:
        v["note"] = (eco + " " + v["note"]) if v.get("note") else eco
        v["reason"] = f"{v['reason']}; {eco}"
    trace = v.get("trace") or {}
    record_decision(
        v.get("label", v["decision"]), v.get("source", judge), device_id, v["reason"],
        estimated_kwh=v.get("estimated_kwh"), remaining_kwh=v.get("remaining_kwh"),
        channel=channel, prompt=prompt or trace.get("prompt"),
        model_input=model_input or trace.get("model_input"),
        model_output=model_output or trace.get("model_output"),
    )
    # Make room before the caller starts the requested load. Every change goes
    # through the audit gate; a paused load is booked to finish later.
    if v["decision"] == ALLOW and v.get("pre_steps"):
        from . import loadplan
        v["made_room"] = loadplan.run_steps(adapter, v["pre_steps"],
                                            source=v.get("source", judge))
        adjust_load(-sum(s["saves_w"] for s in v["pre_steps"]))
    if v["decision"] == ALLOW and v.get("limit") == "max_kw":
        adjust_load(v.get("power_kw", 0.0) * 1000.0)
    return v


def _ai_slot(adapter, device_id, v, now, cfg, region, channel) -> None:
    """Extreme saving: let the model choose the time of a delayed chore.

    Only for a delay that will be booked now, and only the time changes: the
    decision to wait is already made. Any failure keeps the rules' slot."""
    from . import llm, slotplan
    try:
        if (v["decision"] != DELAY or not v.get("scheduled_at")
                or channel not in ("chat", "engine", "tool")
                or (v.get("limit") == "max_kw" and v.get("band") != "peak")   # a 30-min retry
                or not (cfg and llm.available(cfg)) or not extreme(cfg)
                or any(j["device_id"] == device_id and
                       (j.get("rule") or {}).get("reason") == BOOKED_REASON
                       for j in db.list_jobs(only_enabled=True))):
            return
        R = regions.get(region)
        old = datetime.fromisoformat(v["scheduled_at"])
        base = _offpeak_time(now, R)
        if v.get("extreme") == "pacing":
            base = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        pick = slotplan.decide(
            cfg, base=base, now=now, region=R, device_id=device_id, name=v["device"],
            type_of=lambda i: (adapter.get_device(i) or {}).get("type", ""),
            by="the house" if channel == "engine" else "the household",
            moves=channel != "tool")             # the tool loop books by itself
    except Exception as exc:
        db.log("slotplan.failed", f"{type(exc).__name__}: {exc}", "error")
        return
    if pick["source"] != SOURCE_LLM:
        return
    at = pick["at"]
    v["reason"] = v["reason"].replace(f"{old:%H:%M}", f"{at:%H:%M}")
    if pick["reason"]:
        v["reason"] += f" ({pick['reason'].rstrip('.')})"
    v.update(scheduled_at=at.isoformat(timespec="minutes"), slot_source=SOURCE_LLM,
             move=pick["move"])


def record_decision(decision: str, source: str, device_id: str, reason: str, *,
                    estimated_kwh: float | None = None,
                    remaining_kwh: float | None = None,
                    channel: str = "device", prompt: str | None = None,
                    model_input: str | None = None, model_output: str | None = None,
                    now: datetime | None = None) -> None:
    """Append provenance to both the append-only audit log and the decision table."""
    now = now or datetime.now()
    ts = now.astimezone().isoformat(timespec="milliseconds")
    if source not in SOURCES:
        source = SOURCE_RULES
    with db.conn() as c:
        c.execute(
            "INSERT INTO energy_decisions (ts, device_id, decision, source, reason,"
            " prompt, model_input, model_output, estimated_kwh, remaining_kwh, channel)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (ts, device_id, decision, source, reason, prompt, model_input, model_output,
             estimated_kwh, remaining_kwh, channel),
        )
    try:
        db.audit_write(
            "energy.decision",
            decision_source=source,
            channel=channel,
            device_id=device_id,
            execution_status=decision.lower(),
            detail=(f"{decision} {device_id}: {reason}"
                    + (f" [prompt={_short(prompt)} input={_short(model_input)}"
                       f" output={_short(model_output)}]" if prompt or model_input or model_output else "")),
        )
    except Exception:
        # The decision table is already durable; a failed secondary write must
        # not abort the housekeeping tick.
        pass


def _short(text: str | None, limit: int = 400) -> str:
    if not text:
        return ""
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + "…"


def decisions(limit: int = 50) -> list[dict]:
    with db.conn() as c:
        rows = c.execute(
            "SELECT * FROM energy_decisions ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def tariff_cost(kwh: float, region: str | None = None,
                now: datetime | None = None) -> float:
    """Money is derived from kWh, never the other way round."""
    R = regions.get(region)
    price = R.get("peak") if (_in_peak(now or datetime.now(), R) and regions.has_tou(R)) \
        else R["price"]
    return round(float(kwh or 0.0) * price, R["decimals"])
