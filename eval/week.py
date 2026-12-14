"""Simulated week, before and after: does Strict Mode actually help?

    python -m eval.week            # writes docs/eval/week.md, week.svg, week.json
    python -m eval.week --ai       # only prints: Extreme saving with the configured
                                   # model choosing each chore's time (app/slotplan.py)

One household, seven days, one-minute steps, the same appliance draws the
simulator uses (budget.power_w). Every controllable start in the FSD runs goes
through the real `budget.can_start()`, and a booked job is re-checked when it
comes due exactly as `scheduler.py` does it. Nothing here is a second copy of
the rules.

Four runs of the *same* week:

  no_fsd      every appliance starts when the household asks for it
  peak_shift  Strict Mode as on main: chores asked for in the peak band wait
              for off-peak, one after another (no kW cap)
  max_kw      Strict Mode plus a 3.0 kW cap: chores that would push the house
              over the cap are booked later and re-checked
  extreme     the same plus Extreme saving: 70 % of the cap in the peak band,
              no chore left running into the peak, cooling at 26 °C instead of
              the household's 24 °C (40 W per °C, the load planner's figure),
              and the AC paused while cooking would take the house over 3 kW;
              the cooling it missed is run afterwards, so no saving is claimed
              for it

What is honest about it, and what is not:

* It is a model household, not metered data. Draws are nameplate figures.
* Cooking, lighting and the fridge run identically in every run; cooling too,
  except in Extreme saving. A peak they cause alone is reported as such.
* Shifting a load in time does not change kWh or CO2 with a single national
  emission factor. Only the cost (time-of-use price) and the peak kW change.
  The report says so instead of claiming CO2 savings it did not make.
* Prices: KEPCO residential time-of-use (Jeju) as in regions.py, peak 16-22 h.
* Extreme saving's daily share of the budget is not exercised: the model
  household's budget is large, so no chore is held back for it.
"""
from __future__ import annotations

import json
import random
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import budget, config, db, keeper, llm, regions, slotplan  # noqa: E402

REGION = "KR"
MAX_KW = 3.0
AC_ASKED_C = 24                                # what the model household asks for
AC_W_PER_C = 40.0                              # same figure as app/loadplan.py
START = datetime(2026, 11, 23, 0, 0)          # a Monday
DAYS = 7
STEP = 1                                       # minutes
SEED = 7
OUT = ROOT / "docs" / "eval"

DEVICES = [
    {"id": "washer", "name": "Washer", "type": "washer", "online": True},
    {"id": "dryer", "name": "Dryer", "type": "dryer", "online": True},
    {"id": "dish_washer", "name": "Dishwasher", "type": "dish_washer", "online": True},
]
CHORE_MIN = {"washer": 60, "dryer": 60, "dish_washer": 60}
ON = [{"action": "power", "value": True}]


class SimAdapter:
    """Enough of the adapter interface for budget.can_start()."""

    backend_name = "sim"

    def __init__(self):
        self.running: dict[str, datetime] = {}

    def get_device(self, device_id):
        d = next((x for x in DEVICES if x["id"] == device_id), None)
        if d is None:
            return None
        return {**d, "state": {"power": device_id in self.running}}


# ------------------------------------------------------------------ household

@dataclass
class Day:
    oven: tuple[int, int] | None            # minute-of-day start, duration
    cooktop: tuple[int, int]
    ac: list[tuple[int, int]]
    washer_ask: int | None
    dish_ask: int


def household(rng: random.Random) -> list[Day]:
    """Seven days of requests, plus a quiet eighth day so that a chore booked
    late on Sunday can still finish inside the measured window."""
    days = []
    for d in range(DAYS):
        weekend = d >= 5
        j = lambda m: m + rng.choice((-20, -10, 0, 10, 20))  # noqa: E731
        days.append(Day(
            oven=(j(18 * 60 + 30), 30) if d in (0, 2, 4, 5) else None,
            cooktop=(j(12 * 60), 25) if weekend else (j(19 * 60), 20),
            ac=[(18 * 60, 300)] + ([(13 * 60, 240)] if weekend else []),
            washer_ask=j(18 * 60 + 40) if d != 3 else None,
            dish_ask=j(20 * 60 + 10),
        ))
    days.append(Day(oven=None, cooktop=(0, 0), ac=[], washer_ask=None, dish_ask=-1))
    return days


def cooling_w(day: Day, minute: int, eco: bool) -> float:
    """The air conditioner as the household asked for it. With `eco` (Extreme
    saving) it runs at 26 °C instead of 24 °C."""
    w = 0.0
    for s, dur in day.ac:
        if s <= minute < s + dur:
            w += full_cooling_w(eco)
    return w


def full_cooling_w(eco: bool) -> float:
    return (budget.power_w({"type": "air_conditioner"}, ON)
            - (AC_W_PER_C * max(0, budget.EXTREME_MIN_COOL_C - AC_ASKED_C) if eco else 0.0))


def base_load_w(day: Day, minute: int) -> float:
    """Loads nobody shifts: fridge, standby, lights and cooking."""
    w = 150.0 + 120.0                                   # fridge average + standby
    if 18 * 60 <= minute < 23 * 60:
        w += 200.0                                      # lights and TV
    for start, dur in ([day.oven] if day.oven else []):
        if start <= minute < start + dur:
            w += budget.power_w({"type": "oven"}, ON)
    s, dur = day.cooktop
    if s <= minute < s + dur:
        w += budget.power_w({"type": "cooktop"}, ON)
    return w


# ------------------------------------------------------------------ one run

@dataclass
class Run:
    name: str
    load_kw: list[float] = field(default_factory=list)
    starts: list[dict] = field(default_factory=list)
    gave_up: int = 0
    base_kw: list[float] = field(default_factory=list)


def simulate(mode: str, days: list[Day], cfg: dict | None = None,
             yes: tuple[float, random.Random] | None = None) -> Run:
    """One week. With `yes` = (share, rng), Strict Mode's questions ("run it
    later?", "cooling to 26 °C at the peak?") get a yes that often; a no starts
    the chore at once. A dryer follows the answer its wash got."""
    answers: dict = {}

    def says_yes(what: str, day: int) -> bool:
        if yes is None:
            return True
        if (what, day) not in answers:
            answers[what, day] = yes[1].random() < yes[0]
        return answers[what, day]

    run = Run(mode)
    adapter = SimAdapter()
    budget.set_budget(100000, strict_mode=(mode != "no_fsd"), now=START)
    budget.set_max_kw(MAX_KW if mode in ("max_kw", "extreme") else None, now=START)
    budget.set_extreme(mode == "extreme", now=START)

    # (due time, device id, asked at, cap retries, booked job or None). A booking
    # is a real row in the jobs table, so can_start() sees the chores already
    # booked and places the next one after them, as it does in the app.
    queue: list[tuple[datetime, str, datetime, int, str | None]] = []
    db.clear_jobs()
    owed, paused = 0.0, 0              # cooling put off to stay under the limit (W-minutes)

    def chores_w(now):
        w = 0.0
        for dev_id, began in list(adapter.running.items()):
            if now >= began + timedelta(minutes=CHORE_MIN[dev_id]):
                del adapter.running[dev_id]
                if dev_id == "washer":
                    queue.append((now, "dryer", now, 0, None))   # dryer asked when wash ends
            else:
                w += budget.power_w({"type": dev_id}, ON)
        return w

    def start(dev_id, now, asked):
        adapter.running[dev_id] = now
        run.starts.append({"device": dev_id, "asked": asked.isoformat(timespec="minutes"),
                           "started": now.isoformat(timespec="minutes"),
                           "wait_min": int((now - asked).total_seconds() // 60)})

    for d, day in enumerate(days):
        for minute in range(0, 24 * 60, STEP):
            now = START + timedelta(days=d, minutes=minute)
            if day.washer_ask == minute:
                queue.append((now, "washer", now, -1, None))
            if day.dish_ask == minute:
                queue.append((now, "dish_washer", now, -1, None))

            base = base_load_w(day, minute)
            cool = cooling_w(day, minute, eco=mode == "extreme" or (
                yes is not None and budget._in_peak(now, regions.get(REGION))
                and says_yes("ac", d)))
            chores = chores_w(now)
            if mode == "extreme":
                # app/keeper.py: pause the AC while it would take the house over
                # the limit, at most an hour, and give it back once it fits.
                if cool and base + chores + cool > MAX_KW * 1000 and paused < keeper.MAX_PAUSE_MIN:
                    owed += cool
                    paused += STEP
                    cool = 0.0
                else:
                    paused = 0 if base + chores + cool <= MAX_KW * 1000 else paused
                    if not cool and owed > 0:      # the missed cooling runs afterwards
                        cool = min(owed, full_cooling_w(True))
                        owed -= cool
            base += cool
            load = base + chores
            due = sorted([q for q in queue if q[0] <= now], key=lambda q: q[0])
            for item in due:
                queue.remove(item)
                _, dev_id, asked, tries, job = item
                if job:
                    db.delete_job(job)
                if mode == "no_fsd":
                    start(dev_id, now, asked)
                    load += budget.power_w({"type": dev_id}, ON)
                    continue
                v = budget.can_start(adapter, dev_id, ON, now=now, region=REGION,
                                     load_w=load, channel="scheduler")
                booked = tries >= 0                      # came from a booking
                if v["decision"] == budget.ALLOW or (
                        booked and v["decision"] == budget.DELAY
                        and v.get("limit") != "max_kw"):
                    # scheduler.py honours a peak-band booking at its time
                    start(dev_id, now, asked)
                    load += budget.power_w({"type": dev_id}, ON)
                elif v["decision"] == budget.DELAY and not says_yes(
                        "dish" if dev_id == "dish_washer" else "wash",
                        (now - timedelta(hours=5)).day):       # the wash's evening
                    start(dev_id, now, asked)
                    load += budget.power_w({"type": dev_id}, ON)
                elif v["decision"] == budget.DELAY:
                    nxt = 0 if tries < 0 else tries + (1 if v.get("limit") == "max_kw" else 0)
                    if nxt > budget.CAP_MAX_RETRIES:
                        run.gave_up += 1
                        continue
                    if cfg and tries < 0:
                        budget._ai_slot(adapter, dev_id, v, now, cfg, REGION, "chat")
                        move = v.get("move")
                        if move and slotplan.apply_move(move):
                            queue[:] = [(datetime.fromisoformat(move["to"]), *q[1:])
                                        if q[4] == move["job_id"] else q for q in queue]
                    when = datetime.fromisoformat(v["scheduled_at"])
                    job = db.add_job(dev_id, dev_id, ON,
                                     {"type": "once", "reason": budget.BOOKED_REASON},
                                     v["scheduled_at"])
                    queue.append((when, dev_id, asked, nxt, job))
                else:
                    run.gave_up += 1
            run.load_kw.append(round(load / 1000.0, 3))
            run.base_kw.append(round(base / 1000.0, 3))
    return run


# ------------------------------------------------------------------ metrics

def metrics(run: Run) -> dict:
    R = regions.get(REGION)
    h = STEP / 60.0
    kwh = peak_kwh = cost = 0.0
    for i, kw in enumerate(run.load_kw):
        t = START + timedelta(minutes=i * STEP)
        e = kw * h
        kwh += e
        in_peak = budget._in_peak(t, R)
        peak_kwh += e if in_peak else 0.0
        cost += e * (R["peak"] if in_peak else R["offpeak"])
    over = sum(1 for kw in run.load_kw if kw > MAX_KW) * STEP
    over_base = sum(1 for kw in run.base_kw if kw > MAX_KW) * STEP
    waits = [s["wait_min"] for s in run.starts]
    return {
        "peak_kw": max(run.load_kw),
        "minutes_over_cap": over,
        "minutes_over_cap_unmovable": over_base,
        "kwh": round(kwh, 1),
        "peak_band_kwh": round(peak_kwh, 1),
        "cost_krw": round(cost),
        "co2_kg": round(kwh * R["co2_kg_per_kwh"], 1),
        "chores_done": len(run.starts),
        "chores_not_done": run.gave_up,
        "avg_wait_min": round(sum(waits) / len(waits)) if waits else 0,
        "max_wait_min": max(waits) if waits else 0,
    }


# ------------------------------------------------------------------ chart

COLORS = {"no_fsd": "#2a78d6", "peak_shift": "#eb6834", "max_kw": "#1baf7a",
          "extreme": "#7b5bd6"}
TITLES = {"no_fsd": "No FSD", "peak_shift": "Strict Mode, peak shift only",
          "max_kw": f"Strict Mode + {MAX_KW:g} kW cap",
          "extreme": f"Extreme saving ({MAX_KW:g} kW, {MAX_KW * budget.EXTREME_PEAK_FACTOR:g} kW at peak, AC 26°)"}


def svg(runs: list[Run], day: int) -> str:
    W, PH, L, R_, T = 980, 150, 56, 20, 90
    gap = 34
    H = T + len(runs) * (PH + gap) + 20
    ymax = 6.0
    x = lambda m: L + (W - L - R_) * m / (24 * 60)        # noqa: E731
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
           f'width="{W}" height="{H}" font-family="Helvetica, Arial, sans-serif">',
           f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
           f'<text x="{L}" y="26" font-size="17" font-weight="700" fill="#191f28">'
           f'Whole-house load on {(START + timedelta(days=day)):%a %d %b} (simulated), kW</text>',
           f'<text x="{L}" y="46" font-size="12.5" fill="#4e5968">Shaded: KEPCO time-of-use '
           f'peak band 16–22 h. Dashed: {MAX_KW:g} kW cap. Same household, same requests in every run.</text>']
    for k, run in enumerate(runs):
        top = T + k * (PH + gap)
        y = lambda kw: top + PH - PH * min(kw, ymax) / ymax  # noqa: E731
        out.append(f'<rect x="{x(16*60):.1f}" y="{top}" width="{x(22*60)-x(16*60):.1f}" '
                   f'height="{PH}" fill="#f2f4f6"/>')
        for kw in (0, 2, 4, 6):
            out.append(f'<line x1="{L}" x2="{W-R_}" y1="{y(kw):.1f}" y2="{y(kw):.1f}" '
                       f'stroke="#e5e8eb" stroke-width="1"/>')
            out.append(f'<text x="{L-8}" y="{y(kw)+4:.1f}" font-size="11" fill="#6b7684" '
                       f'text-anchor="end">{kw}</text>')
        out.append(f'<line x1="{L}" x2="{W-R_}" y1="{y(MAX_KW):.1f}" y2="{y(MAX_KW):.1f}" '
                   f'stroke="#191f28" stroke-width="1.2" stroke-dasharray="5 4"/>')
        series = run.load_kw[day * 24 * 60 // STEP:(day + 1) * 24 * 60 // STEP]
        pts = []
        for i, kw in enumerate(series):
            m = i * STEP
            if pts:
                pts.append(f"{x(m):.1f},{float(pts[-1].split(',')[1]):.1f}")
            pts.append(f"{x(m):.1f},{y(kw):.1f}")
        area = f"{x(0):.1f},{y(0):.1f} " + " ".join(pts) + f" {x(24*60):.1f},{y(0):.1f}"
        c = COLORS[run.name]
        out.append(f'<polygon points="{area}" fill="{c}" fill-opacity="0.14"/>')
        out.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{c}" '
                   f'stroke-width="2" stroke-linejoin="round"/>')
        pk = max(series)
        out.append(f'<text x="{L}" y="{top-9}" font-size="14" font-weight="700" fill="#191f28">'
                   f'<tspan fill="{c}">■</tspan> {TITLES[run.name]}'
                   f'<tspan font-weight="400" fill="#4e5968">  ·  peak this day {pk:.1f} kW</tspan></text>')
        # Name the spike nobody can move, and the rebound the cap removes.
        spike = max(range(len(series)), key=lambda i: series[i])
        if run.name != "no_fsd":
            out.append(f'<text x="{x(spike*STEP)+8:.1f}" y="{y(series[spike])+12:.1f}" font-size="11" '
                       f'fill="#4e5968">cooking + AC: not movable</text>')
        if run.name == "peak_shift":
            late = [i for i in range(22 * 60 // STEP, len(series)) if series[i] > MAX_KW]
            if late:
                out.append(f'<text x="{x(late[0]*STEP)-6:.1f}" y="{y(series[late[0]])-6:.1f}" '
                           f'font-size="11" fill="#4e5968" text-anchor="end">'
                           f'every chore restarts at 22:00 → new peak</text>')
        if run.name in ("max_kw", "extreme"):
            out.append(f'<text x="{W-R_-4}" y="{y(MAX_KW)-6:.1f}" font-size="11" '
                       f'fill="#4e5968" text-anchor="end">chores staggered under the cap</text>')
        if k == len(runs) - 1:
            for hh in range(0, 25, 3):
                out.append(f'<text x="{x(hh*60):.1f}" y="{top+PH+16}" font-size="11" '
                           f'fill="#6b7684" text-anchor="middle">{hh:02d}:00</text>')
    out.append("</svg>")
    return "\n".join(out)


# ------------------------------------------------------------------ report

def report(res: dict) -> str:
    a, b, c, x = res["no_fsd"], res["peak_shift"], res["max_kw"], res["extreme"]

    def pct(new, old):
        return f"{(new - old) / old * 100:+.0f}%" if old else "—"

    rows = [
        ("Highest load (kW)", "peak_kw", "{:.1f}"),
        (f"Minutes over {MAX_KW:g} kW", "minutes_over_cap", "{:,}"),
        ("… of which cooking / cooling alone", "minutes_over_cap_unmovable", "{:,}"),
        ("Energy used (kWh)", "kwh", "{:.1f}"),
        ("kWh in the 16–22 h peak band", "peak_band_kwh", "{:.1f}"),
        ("Cost, time-of-use (₩)", "cost_krw", "{:,}"),
        ("CO₂ (kg)", "co2_kg", "{:.1f}"),
        ("Chores done / not done", None, None),
        ("Average / longest wait (min)", None, None),
    ]
    lines = ["| | No FSD | Peak shift only | Peak shift + "
             f"{MAX_KW:g} kW cap | Extreme saving | Cap vs no FSD | Extreme vs no FSD |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for label, key, fmt in rows:
        if key:
            lines.append(f"| {label} | {fmt.format(a[key])} | {fmt.format(b[key])} | "
                         f"{fmt.format(c[key])} | {fmt.format(x[key])} | "
                         f"{pct(c[key], a[key])} | {pct(x[key], a[key])} |")
        elif label.startswith("Chores"):
            lines.append(f"| {label} | {a['chores_done']} / {a['chores_not_done']} | "
                         f"{b['chores_done']} / {b['chores_not_done']} | "
                         f"{c['chores_done']} / {c['chores_not_done']} | "
                         f"{x['chores_done']} / {x['chores_not_done']} | | |")
        else:
            lines.append(f"| {label} | {a['avg_wait_min']} / {a['max_wait_min']} | "
                         f"{b['avg_wait_min']} / {b['max_wait_min']} | "
                         f"{c['avg_wait_min']} / {c['max_wait_min']} | "
                         f"{x['avg_wait_min']} / {x['max_wait_min']} | | |")
    return "\n".join(lines)


YES_SHARES = (0.0, 0.25, 0.5, 0.75, 1.0)
YES_RUNS = 30


def by_yes(days: list[Day]) -> dict:
    """Strict Mode's result for each share of yes answers, averaged over runs."""
    out = {}
    for p in YES_SHARES:
        ms = [metrics(simulate("max_kw", days, yes=(p, random.Random(s))))
              for s in range(1 if p in (0.0, 1.0) else YES_RUNS)]
        out[f"{p:.0%}"] = {k: round(sum(m[k] for m in ms) / len(ms), 1) for k in (
            "minutes_over_cap", "peak_band_kwh", "kwh", "cost_krw", "avg_wait_min", "chores_done")}
    return out


def yes_report(shares: dict, res: dict) -> str:
    a, x = res["no_fsd"], res["extreme"]
    pct = lambda n, k: f"{(n - a[k]) / a[k] * 100:+.0f}%"  # noqa: E731
    lines = ["## Strict Mode asks: what each share of yes answers saves\n",
             "Strict Mode only recommends: it asks before it puts a chore off or sets the cooling "
             "to 26 °C at the peak, and a no starts the chore at once. How often a household says "
             f"yes is an assumption, not a measurement; shares between 0 and 100% average "
             f"{YES_RUNS} random runs. Extreme saving does not ask.\n",
             f"| Answers yes | Minutes over {MAX_KW:g} kW | Peak-band kWh | Cost | Average wait (min) |",
             "|---|---:|---:|---:|---:|"]
    for name, m in [*shares.items(), ("Extreme saving", x)]:
        lines.append(f"| {name} | {m['minutes_over_cap']:.0f} | {pct(m['peak_band_kwh'], 'peak_band_kwh')} | "
                     f"{pct(m['cost_krw'], 'cost_krw')} | {m['avg_wait_min']:.0f} |")
    return "\n".join(lines) + "\n"


def main() -> dict:
    tmp = tempfile.TemporaryDirectory()
    db.DATA_DIR = Path(tmp.name)
    db.DB_PATH = db.DATA_DIR / "eval.db"
    db.init()

    days = household(random.Random(SEED))
    runs = [simulate(m, days) for m in ("no_fsd", "peak_shift", "max_kw", "extreme")]
    res = {r.name: metrics(r) for r in runs}
    shares = by_yes(days)
    # The day whose no-FSD peak is highest is the one worth drawing.
    # The day where the cap changes the most is the one worth drawing.
    per_day = [sum(1 for kw in runs[1].load_kw[d * 1440 // STEP:(d + 1) * 1440 // STEP] if kw > MAX_KW)
               - sum(1 for kw in runs[2].load_kw[d * 1440 // STEP:(d + 1) * 1440 // STEP] if kw > MAX_KW)
               for d in range(DAYS)]
    show = per_day.index(max(per_day))

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "week.json").write_text(json.dumps(
        {"assumptions": {"region": REGION, "max_kw": MAX_KW, "start": START.isoformat(),
                         "days": DAYS, "step_min": STEP, "seed": SEED},
         "results": res,
         "strict_by_share_of_yes": shares,
         "starts": {r.name: r.starts for r in runs}}, indent=2), encoding="utf-8")
    (OUT / "week.svg").write_text(svg(runs, show), encoding="utf-8")
    (OUT / "week.md").write_text(
        "# Simulated week: before and after Strict Mode and Extreme saving\n\n"
        "Generated by `python -m eval.week`. One model household, seven days, "
        "one-minute steps (plus a quiet eighth day so late bookings can finish). Every FSD start goes through the real `budget.can_start()`. "
        "Cooking, lights and the fridge run the same in every column; cooling too, except that "
        f"Extreme saving runs it at 26 °C instead of the household's {AC_ASKED_C} °C "
        f"({AC_W_PER_C:g} W per °C, the load planner's figure), pauses it while cooking would take "
        f"the house over {MAX_KW:g} kW, and runs the missed cooling afterwards.\n\n"
        + report(res) + "\n\n![load curves](week.svg)\n\n"
        "Shifting a load in time does not change kWh or CO₂ with one national grid "
        "factor, so those rows stay equal; the saving is in peak kW and time-of-use cost. "
        "Prices: KEPCO residential time-of-use (Jeju), peak 16–22 h. Extreme saving's warmer "
        "cooling does use less energy, so its kWh and CO₂ fall. Its daily share of the budget is "
        "not exercised here: the model household's budget is large. The Strict Mode columns above "
        "take every chore's later time (a yes to each question, cooling unchanged).\n\n"
        + yes_report(shares, res),
        encoding="utf-8")
    tmp.cleanup()
    return res


def main_ai() -> dict:
    """Extreme saving twice, with the rules and with the model choosing times.
    A model's answers vary, so this is printed and not written to the report."""
    cfg = config.load()
    if not llm.available(cfg):
        raise SystemExit("--ai needs the model: set llm.enabled and llm.api_key in config.json")
    with tempfile.TemporaryDirectory() as tmp:
        db.DATA_DIR = Path(tmp)
        db.DB_PATH = db.DATA_DIR / "eval.db"
        db.init()
        budget.observe(set(), True)
        days = household(random.Random(SEED))
        rules, ai = simulate("extreme", days), simulate("extreme", days, cfg)
        asked = [d for d in reversed(budget.decisions(500)) if d["decision"] == "SCHEDULE"]
    return {"rules": metrics(rules), "ai": metrics(ai),
            "decisions": [{"source": d["source"], "choice": d["reason"]} for d in asked]}


if __name__ == "__main__":
    out = main_ai() if "--ai" in sys.argv else main()
    print(json.dumps(out, indent=2))
