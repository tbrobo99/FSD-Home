"""Extreme saving: the model decides when a waiting chore runs.

Everywhere else a delayed chore takes the next free slot (budget.free_slot).
In Extreme saving the household has handed the judgement over, so the model
chooses instead: which hour, and whether this chore goes ahead of one that is
already booked. It can weigh what a fixed order cannot -- noise at night, wet
laundry, an empty house.

What it may choose *from* is still computed here: every option is outside the
peak, overlaps no other booked chore and keeps the hour after a wash for the
dryer. The gate then re-checks the kWh budget and the kW limit when the booking
comes due. No model, a bad answer or a timeout: the next free slot, as before.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import llm

MAX_TIMES = 11            # hours offered
MAX_MOVES = 3             # "go ahead of a booked chore" options offered
HORIZON_H = 10            # how long after the first possible time to look
QUIET = (23, 7)           # night quiet hours, a fact for the model, not a rule

SYSTEM = """You decide when a household chore runs. The household turned on Extreme
saving and left the timing to you. Every option listed is already safe: outside
the expensive hours, and one chore at a time.

Choose ONE option by its id. Think about the people in this home:
- noise: at night, with someone home, a quieter hour may be kinder;
- wet laundry must not sit: someone takes it out when the wash ends, and the
  dryer belongs right after it. Late evening or just before the morning are both
  offered; choose what suits this home;
- an empty house has nobody to disturb;
- otherwise sooner is better, and a chore already booked should stay put.

Never choose an option that is not listed. You cannot execute anything yourself.
Answer with JSON only and nothing else:
{"plan": "T1", "reason": "one short sentence for the household"}"""


def _night(start: datetime, minutes: int) -> bool:
    a, b = QUIET
    return any((h >= a or h < b) for h in
               ((start + timedelta(minutes=m)).hour for m in range(0, minutes, 30)))


def options(base: datetime, region: dict, device_id: str, type_of) -> list[dict]:
    """Every time this chore may run. The first is what the rules would take."""
    from . import budget
    mine = type_of(device_id)
    booked = budget.booked_chores(device_id, type_of)
    taken = [(s, t) for s, t, _ in booked]
    first = budget.free_slot(base, region, device_id, type_of)
    out = [{"at": first, "move": None}]

    for i in range(HORIZON_H + 1):
        t = base + timedelta(hours=i)
        if budget._in_peak(t, region):
            break
        if t != first and budget.start_ok(t, mine) and budget.slot_fits(t, mine, taken):
            out.append({"at": t, "move": None})
    out = out[:MAX_TIMES]

    # Going first: take a booked chore's time and move that chore behind.
    moves = 0
    for start, other, job in booked:
        if moves == MAX_MOVES or start < base:
            continue
        rest = [(s, t) for s, t, j in booked if j["id"] != job["id"]]
        if not (budget.start_ok(start, mine) and budget.slot_fits(start, mine, rest)):
            continue
        after = start
        for s, t in sorted(rest + [(start, mine)]):
            if not budget.slot_fits(after, other, [(s, t)]):
                after = s + timedelta(minutes=budget._slot_minutes(t, other))
        if after == start or budget._in_peak(after, region) or not budget.start_ok(after, other) \
                or after > base + timedelta(hours=HORIZON_H):
            continue
        out.append({"at": start, "move": {"job_id": job["id"], "name": job["device_name"],
                                          "from": job["next_run_at"],
                                          "to": after.isoformat(timespec="minutes"),
                                          "from_time": f"{start:%H:%M}", "to_time": f"{after:%H:%M}"}})
        moves += 1

    for i, o in enumerate(out, 1):
        o["id"] = f"T{i}"
    return out


def describe(o: dict, name: str, now: datetime) -> str:
    wait = (o["at"] - now).total_seconds() / 3600.0
    text = (f"start {name} at {o['at']:%a %H:%M} (in {wait:.1f} h, "
            f"done by {o['at'] + timedelta(hours=1):%H:%M})")
    if o["move"]:
        text += f", ahead of {o['move']['name']}, which moves to {o['move']['to_time']}"
    return text + (", in night quiet hours" if _night(o["at"], 60) else "")


def choose(cfg: dict | None, opts: list[dict], name: str, now: datetime,
           facts: str) -> tuple[dict, str, str, dict]:
    """Ask the model. Returns (option, reason, source, trace)."""
    from . import budget
    user = facts + "\n\nOptions:\n" + "\n".join(
        f"- {o['id']}: {describe(o, name, now)}" for o in opts)
    pick, why, source, trace = None, "", budget.SOURCE_RULES, {
        "prompt": SYSTEM, "model_input": user, "model_output": None}
    if len(opts) > 1:
        pick, why, source, trace = llm.pick(cfg, SYSTEM, user, [o["id"] for o in opts])
    return next((o for o in opts if o["id"] == pick), opts[0]), why, source, trace


def decide(cfg: dict | None, *, base: datetime, now: datetime, region: dict, device_id: str,
           name: str, type_of, by: str, moves: bool = True) -> dict:
    """The model's time for one chore: {at, move, reason, source}, recorded."""
    from . import budget
    opts = options(base, region, device_id, type_of)
    if not moves:
        opts = [o for o in opts if not o["move"]]
    house = budget._house
    booked = ", ".join(f"{j['device_name']} {s:%a %H:%M}"
                       for s, _, j in budget.booked_chores(device_id, type_of)) or "none"
    facts = (f"Now: {now:%a %H:%M}. Chore: {name} ({type_of(device_id)}), asked by {by}.\n"
             f"Someone home: {house.get('user_home')}. Night quiet hours: "
             f"{QUIET[0]}:00-{QUIET[1]:02d}:00.\n"
             f"Already booked: {booked}.\n"
             f"Risks above 50: {', '.join(sorted(house.get('firing') or ())) or 'none'}.")
    o, why, source, trace = choose(cfg, opts, name, now, facts)
    if source == budget.SOURCE_LLM or trace["model_output"]:
        budget.record_decision("SCHEDULE", source, device_id,
                               describe(o, name, now) + (f" -- {why}" if why else ""),
                               channel="slotplan", prompt=trace["prompt"],
                               model_input=trace["model_input"],
                               model_output=trace["model_output"], now=now)
    return {**o, "reason": why, "source": source}


def apply_move(move: dict | None) -> str:
    """Move the chore that gave up its time, once the new one is really booked.
    Nothing happens if that job has run or changed since. One plain sentence."""
    from . import db
    if not move or not db.move_job(move["job_id"], move["from"], move["to"]):
        return ""
    db.log("slotplan.moved", f"{move['job_id']} {move['from']} -> {move['to']}")
    return f"I moved {move['name']} from {move['from_time']} to {move['to_time']}."
