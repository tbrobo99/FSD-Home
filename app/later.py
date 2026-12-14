"""Outside Extreme saving the house asks before it puts a chore off.

The gate still works out that a start would cost more now, or take the house
over its kW limit, and when it would fit. But moving it is the household's
decision:

  Yes        booked for the suggested time
  No         started now (the monthly kWh budget still holds)
  no answer  nothing is started and nothing is booked; the question closes

In Extreme saving the household has already said yes to all of these, so the
house books the chore itself and no question is asked. Questions live in memory
only: a restart drops them, and a dropped question changes nothing.
"""
from __future__ import annotations

import re
import threading
import uuid
from datetime import datetime, timedelta

TTL_S = 600

_lock = threading.RLock()
_items: dict[str, dict] = {}

YES_RE = re.compile(r"^(yes|yeah|yep|yup|ok|okay|sure|later|run it later|네|예|응|어|그래|좋아|나중에)"
                    r"([ ,]*(please|thanks|later|요|해\s?줘|나중에))*[.! ]*$", re.I)
NO_RE = re.compile(r"^(no|nope|nah|now|start (it )?now|run it now|아니|아니요|아니오|지금|지금 당장)"
                   r"([ ,]*(thanks|please|start|run|it|now|지금|바로|해|켜|돌려|시작해?|줘|요))*[.! ]*$", re.I)
CANCEL_RE = re.compile(r"^(cancel|never ?mind|forget it|취소|취소해\s?줘|됐어)[.! ]*$", re.I)


def asks(cfg: dict | None, now: datetime | None = None) -> bool:
    """Does the house ask before putting a start off? Not in Extreme saving."""
    from . import budget
    return not (budget.extreme(cfg) and budget.state(now, cfg)["strict_mode"])


def ask(device_id: str, name: str, actions: list[dict], v: dict, *, now: datetime | None = None,
        running: bool = False) -> dict:
    """Open (or find) the question for one device. `running` means someone has
    already switched it on: yes stops it, no leaves it on."""
    from . import audit, budget, db, events, regions
    now = now or datetime.now()
    at = v.get("scheduled_at")
    when = f"{datetime.fromisoformat(at):%H:%M}" if at else ""
    R = regions.get(None)
    saves = 0.0
    if at and v.get("limit") == "max_kw":
        why = (f"it would take the house to {v.get('after_kw', 0):.1f} kW, "
               f"over your {v.get('max_kw', 0):g} kW limit")
    elif at:
        saves = max(0.0, (R["peak"] - R["offpeak"]) * float(v.get("estimated_kwh") or 0.0))
        why = "electricity is expensive right now"
    else:
        why = "the house is over your kW limit"
    if running:
        why = "the house is over your kW limit"
        question = (f"{name} is on and {why}. "
                    + (f"Shall I stop it and run it at {when} instead?" if at
                       else "Shall I switch it off?"))
    else:
        question = f"{why[0].upper() + why[1:]}. Shall I run {name} at {when} instead?"
    question += f" Yes: {'at ' + when if at else 'off'}. No: {'it stays on' if running else 'I start it now'}."
    with _lock:
        _drop_expired(now)
        for q in list(_items.values()):
            if q["device_id"] == device_id:
                if q["actions"] == actions and q["running"] == running and q["at"] == at:
                    return dict(q)
                del _items[q["id"]]
        q = {"id": uuid.uuid4().hex[:10], "device_id": device_id, "device": name,
             "actions": [dict(a) for a in actions], "at": at, "time": when, "running": running,
             "why": why, "question": question, "saves": round(saves, 2), "symbol": R["symbol"],
             "expires_at": (now + timedelta(seconds=TTL_S)).isoformat(timespec="seconds")}
        _items[q["id"]] = q
    audit.record("advice.proposed", device_id=device_id, channel="later",
                 decision_source=v.get("source", budget.SOURCE_RULES),
                 action_kind="advice_run_later", detail=question)
    db.log("later.ask", f"{device_id} -> {at}")
    events.emit("advice", "Run it later?", question, risk_kind="energy")
    return dict(q)


def ask_room(name: str, steps: list[dict], load_kw: float, cap_kw: float, *,
             now: datetime | None = None) -> dict:
    """`name` is starting and takes the house over the kW limit: ask before
    easing or pausing anything else. Yes carries out the steps, no nothing."""
    from . import audit, budget, db, events
    now = now or datetime.now()
    what = " and ".join(s["text"] for s in steps)
    why = f"{name} takes the house to {load_kw:.1f} kW, over your {cap_kw:g} kW limit"
    question = f"{why}. Shall I {what}? No: everything stays as it is."
    with _lock:
        _drop_expired(now)
        for q in list(_items.values()):
            if q.get("steps"):                      # the newer one describes the house now
                del _items[q["id"]]
        q = {"id": uuid.uuid4().hex[:10], "device_id": "", "device": name, "actions": [],
             "steps": [dict(s) for s in steps], "at": None, "time": "", "running": True,
             "why": why, "what": what[0].upper() + what[1:], "question": question,
             "saves": 0.0, "symbol": "",
             "expires_at": (now + timedelta(seconds=TTL_S)).isoformat(timespec="seconds")}
        _items[q["id"]] = q
    audit.record("advice.proposed", device_id=steps[0]["device_id"], channel="later",
                 decision_source=budget.SOURCE_RULES, action_kind="advice_make_room",
                 detail=question)
    db.log("later.ask_room", f"{name}: {what}")
    events.emit("advice", "Make room?", question, risk_kind="energy")
    return dict(q)


def _make_room(adapter, q: dict) -> dict:
    """Yes: carry out the steps that still apply."""
    from . import budget, loadplan
    on = {d["id"] for d in loadplan.devices_with_state(adapter) if loadplan._running(d)}
    steps = [s for s in q["steps"] if s["device_id"] in on]
    if not loadplan.run_steps(adapter, steps, source="user", channel="later"):
        return {"ok": False, "error": "those devices have changed since; nothing was done"}
    budget.adjust_load(-sum(s["saves_w"] for s in steps))
    return {"ok": True, "message": f"I {loadplan._joined(steps)}."}


def pending(now: datetime | None = None) -> list[dict]:
    with _lock:
        _drop_expired(now or datetime.now())
        return [dict(q) for q in _items.values()]


def clear() -> None:
    with _lock:
        _items.clear()


def _drop_expired(now: datetime) -> None:
    from . import db
    for q in list(_items.values()):
        if now >= datetime.fromisoformat(q["expires_at"]):
            del _items[q["id"]]
            db.add_message("system", f"⏳ I asked about {q['device']} and did not hear back, "
                           + ("so I changed nothing else." if q.get("steps")
                              else "so I left it on." if q["running"] else "so I did not start it."))


def _take(qid: str, now: datetime) -> dict | None:
    with _lock:
        _drop_expired(now)
        return _items.pop(qid, None)


GONE = {"ok": False, "error": "that question is no longer open"}


def has(qid: str) -> bool:
    with _lock:
        return qid in _items


def _booked(device_id: str) -> list[dict]:
    from . import budget, db
    return [j for j in db.list_jobs(only_enabled=True) if j["device_id"] == device_id
            and (j.get("rule") or {}).get("reason") == budget.BOOKED_REASON]


def book(device_id: str, name: str, actions: list[dict], at: str, source: str) -> dict:
    """Book a start, once: a device already waiting keeps the booking it has."""
    from . import budget, db
    have = _booked(device_id)
    if have:
        return have[0]
    job = db.add_job(device_id=device_id, device_name=name, actions=actions,
                     rule={"type": "once", "reason": budget.BOOKED_REASON,
                           "decision_source": source},
                     next_run_at=at, source_text="put off to a better time")
    return {"id": job, "next_run_at": at}


def accept(adapter, cfg: dict | None, qid: str, now: datetime | None = None) -> dict:
    """Yes: run it later. Another chore may have taken the hour since the
    question was asked, so the time is worked out again."""
    from . import audit, budget
    now = now or datetime.now()
    q = _take(qid, now)
    if not q:
        return dict(GONE)
    if q.get("steps"):
        return _make_room(adapter, q)
    at = q["at"]
    if q["running"]:
        res = audit.execute(adapter, q["device_id"], [{"action": "power", "value": False}],
                            context={"channel": "later", "decision_source": "user",
                                     "action_kind": "run_later", "tier": "energy"})
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error") or "the device did not respond"}
        if not at:
            return {"ok": True, "message": f"{q['device']} is off."}
    else:
        v = budget.can_start(adapter, q["device_id"], q["actions"], now=now, cfg=cfg,
                             channel="later")
        if v["decision"] == budget.BLOCK:
            return {"ok": False, "error": f"I did not book {q['device']}: {v['reason']}."}
        if v.get("scheduled_at"):
            at = v["scheduled_at"]
    job = book(q["device_id"], q["device"], q["actions"], at, "user")
    at = job["next_run_at"]
    budget.record_decision(budget.DELAY, budget.SOURCE_RULES, q["device_id"],
                           f"the household said yes to {at[11:16]}", channel="later", now=now)
    return {"ok": True, "message": f"{q['device']} is booked for {at[11:16]}."}


def dismiss(adapter, cfg: dict | None, qid: str, now: datetime | None = None) -> dict:
    """No: start it now. Only the monthly budget can still refuse."""
    from . import audit, budget, db
    now = now or datetime.now()
    q = _take(qid, now)
    if not q:
        return dict(GONE)
    audit.record("advice.dismissed", device_id=q["device_id"], channel="later",
                 decision_source="user", action_kind="advice_run_later", detail=q["question"])
    if q.get("steps"):
        return {"ok": True, "message": "OK, everything stays as it is."}
    if q["running"]:
        return {"ok": True, "message": f"OK, {q['device']} stays on."}
    v = budget.can_start(adapter, q["device_id"], q["actions"], now=now, cfg=cfg, channel="later")
    if v["decision"] == budget.BLOCK:
        return {"ok": False, "error": f"I did not start {q['device']}: {v['reason']}."}
    if v["decision"] == budget.DELAY and not asks(cfg, now):      # Extreme saving since
        job = book(q["device_id"], q["device"], q["actions"], v["scheduled_at"],
                   v.get("source", budget.SOURCE_RULES))
        return {"ok": True, "message": f"Extreme saving is on, so {q['device']} is booked "
                                       f"for {job['next_run_at'][11:16]}."}
    res = audit.execute(adapter, q["device_id"], q["actions"],
                        context={"channel": "later", "decision_source": "user",
                                 "action_kind": "start_now", "tier": "energy"})
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "the device did not respond"}
    for j in _booked(q["device_id"]):
        db.delete_job(j["id"])                # it has run now; do not run it twice
    budget.adjust_load(float(v.get("power_kw") or 0.0) * 1000.0)
    budget.record_decision(budget.ALLOW, budget.SOURCE_RULES, q["device_id"],
                           "the household chose to start it now", channel="later", now=now)
    return {"ok": True, "message": f"{q['device']} is on now."}


def answer(adapter, cfg: dict | None, text: str, now: datetime | None = None,
           other_question: bool = False) -> str | None:
    """Read a spoken or typed yes/no. None means it was not an answer to us.

    With another question open (stop the dryer?) or several of ours, a bare
    "yes" could mean either, so it is not guessed."""
    now = now or datetime.now()
    said = " ".join(text.strip().split())
    which = ("yes" if YES_RE.match(said) else "no" if NO_RE.match(said)
             else "cancel" if CANCEL_RE.match(said) else None)
    if not which:
        return None
    qs = pending(now)
    if not qs:
        return None
    if len(qs) > 1 or other_question:
        return "There is more than one question open. Please answer on the Home screen."
    q = qs[0]
    if which == "cancel":
        _take(q["id"], now)
        return f"Okay, I left {q['device']} as it is."
    r = (accept if which == "yes" else dismiss)(adapter, cfg, q["id"], now)
    return r.get("message") or r.get("error")
