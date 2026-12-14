"""Energy advisor: the language model looks for savings inside the household's limits.

The rules list the changes that are safe right now -- every one *lowers* the
load and can be undone -- with how much power each saves. The model picks the
ones worth doing (at most three) and writes one sentence each for the household.

  Strict Mode     each pick becomes a question; nothing changes until "Yes".
  Extreme saving  the house carries the picks out itself and says what it did.

Because every option only lowers the load, carrying one out can never take the
house past the kWh budget or the kW limit the household chose. The model only
picks identifiers; the options, their savings and the safety exclusions are
computed here. Never offered: the fridge, air cleaning, the range hood, cooking,
cooling during heat stress, and the dehumidifier during a mold risk. Without a
model, or after a bad answer, a fixed order picks instead. Every proposal,
answer and action is recorded with its source.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime

from . import llm

EVERY_S = 600                  # look for savings at most every 10 minutes
SNOOZE_S = 3600                # a dismissed idea is not offered again for an hour
MAX_PICKS = 3
COOL_TO_C = 26
AC_W_PER_C = 40.0              # the load planner's figure
MOVABLE = ("washer", "dryer", "dish_washer", "styler")

ADVISOR_SYSTEM = """You are the energy advisor of a home energy agent. The
household chose its own limits: a monthly energy budget in kWh and a maximum
whole-house load in kW. The house must stay inside them, and the household
wants to save energy and money.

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
{"choose": ["A1"], "why": {"A1": "one short sentence for the household"}}"""


def options(devices: list[dict], *, firing: set[str], user_home: bool | None,
            band: str, pressure: bool, when: datetime, slot=None) -> list[dict]:
    """Every safe saving available now, cheapest comfort change first. With
    `slot(device_id, taken)` each paused chore gets its own finishing time."""
    from . import loadplan
    out = []
    taken: list[tuple[datetime, str]] = []
    devices = sorted(devices, key=lambda d: -loadplan._draw(d))
    for d in devices:
        if not d.get("online", True) or not loadplan._running(d):
            continue
        st = d.get("state") or {}
        t = d.get("type")
        name = d["name"]
        if t == "air_conditioner" and "heat_health" not in firing:
            mode = st.get("mode", "cool")
            if mode not in ("cool", "auto", "dry"):
                continue
            if user_home is False:
                out.append({"kind": "ac_off_away", "device_id": d["id"], "name": name, "cost": 1,
                            "actions": [{"action": "power", "value": False}],
                            "saves_w": loadplan._draw(d),
                            "text": f"switch off {name}: nobody is home",
                            "done": f"switched off {name} while nobody is home"})
                continue
            try:
                temp = float(st.get("target_temp"))
            except (TypeError, ValueError):
                continue
            if pressure and temp < COOL_TO_C:
                out.append({"kind": "ac_warmer", "device_id": d["id"], "name": name, "cost": 1,
                            "actions": [{"action": "temperature", "value": COOL_TO_C}],
                            "saves_w": (COOL_TO_C - temp) * AC_W_PER_C,
                            "text": f"set {name} from {temp:g}° to {COOL_TO_C}°",
                            "done": f"set {name} from {temp:g}° to {COOL_TO_C}°"})
        elif t == "dehumidifier" and pressure and "mold" not in firing:
            out.append({"kind": "dehumidifier_off", "device_id": d["id"], "name": name, "cost": 2,
                        "actions": [{"action": "power", "value": False}],
                        "saves_w": loadplan._draw(d),
                        "text": f"switch off {name}: no mold risk now",
                        "done": f"switched off {name}"})
        elif t in MOVABLE and band == "peak":
            if slot:
                when = slot(d["id"], taken)
                taken.append((when, t))
            out.append({"kind": "pause_and_book", "device_id": d["id"], "name": name, "cost": 3,
                        "actions": [{"action": "power", "value": False}],
                        "saves_w": loadplan._draw(d),
                        "book": when.isoformat(timespec="minutes"),
                        "text": f"pause {name} and finish it at {when:%H:%M}, after the peak",
                        "done": f"paused {name}; it finishes at {when:%H:%M}"})
    out.sort(key=lambda o: (o["cost"], -o["saves_w"]))
    for i, o in enumerate(out, 1):
        o["id"] = f"A{i}"
    return out


def facts_text(*, mode: str, budget_state: dict, load_w: float, band: str,
               user_home: bool | None, firing: set[str], price: float, symbol: str) -> str:
    b = budget_state
    cap = b.get("peak_cap_kw") if band == "peak" and b.get("peak_cap_kw") else b.get("max_kw")
    return (f"Mode: {mode}. Price band: {band} ({symbol}{price:g}/kWh). Someone home: {user_home}.\n"
            f"House now: {load_w / 1000:.2f} kW. Max load: {cap if cap else 'none'} kW.\n"
            f"Month: {b.get('used_kwh', 0):.1f} of {b.get('budget_kwh', 0):g} kWh used. "
            f"Today: {b.get('today_used_kwh', 0):.1f} of {b.get('today_allowance_kwh', 0):.1f} kWh share.\n"
            f"Risks above 50: {', '.join(sorted(firing)) or 'none'}.")


def choose_by_rules(opts: list[dict]) -> list[dict]:
    return opts[:MAX_PICKS]


def choose(cfg: dict | None, opts: list[dict], facts: str) -> tuple[list[dict], dict, str, dict]:
    """Ask the model which options to take. Returns (picks, why, source, trace)."""
    from . import budget
    listing = "\n".join(
        f"- {o['id']}: {o['text']} (saves about {o['saves_w'] / 1000:.2f} kW now)" for o in opts)
    user = facts + "\n\nOptions:\n" + listing
    trace = {"prompt": ADVISOR_SYSTEM, "model_input": user, "model_output": None}
    if not (cfg and llm.available(cfg)):
        return choose_by_rules(opts), {}, budget.SOURCE_RULES, trace
    try:
        msg = llm.chat(cfg, [{"role": "system", "content": ADVISOR_SYSTEM},
                             {"role": "user", "content": user}],
                       temperature=0, max_tokens=300, json_mode=True, timeout=8)
        text = (msg.get("content") if isinstance(msg, dict) else str(msg)) or ""
        trace["model_output"] = text
        clean = text.strip().strip("`")
        clean = clean[clean.find("{"):clean.rfind("}") + 1] if "{" in clean else clean
        data = json.loads(clean)
        ids = data.get("choose")
        if not isinstance(ids, list):
            raise ValueError("no choose list")
        by = {o["id"]: o for o in opts}
        picks, seen = [], set()                    # one change per appliance
        for o in (by[i] for i in ids if i in by):
            if o["device_id"] not in seen:
                seen.add(o["device_id"])
                picks.append(o)
        picks = picks[:MAX_PICKS]
        if ids and not picks:                      # named only unknown ids
            return choose_by_rules(opts), {}, budget.SOURCE_OVERRIDE, trace
        why = {}
        for k, v in (data.get("why") or {}).items():
            if k in by and isinstance(v, str):
                why[k] = " ".join(v.split())[:140]
        return picks, why, budget.SOURCE_LLM, trace
    except Exception as exc:
        trace["model_output"] = trace["model_output"] or f"(model unavailable: {type(exc).__name__})"
        return choose_by_rules(opts), {}, budget.SOURCE_FALLBACK, trace


class Advisor:
    """Holds the ideas waiting for an answer (Strict Mode) and runs the look."""

    def __init__(self, adapter, cfg: dict) -> None:
        self.adapter = adapter
        self.cfg = cfg
        self._lock = threading.Lock()
        self._ideas: dict[str, dict] = {}
        self._snooze: dict[tuple[str, str], float] = {}
        self._timed: set[str] = set()          # booked jobs whose time was already considered
        self._last = 0.0

    # ------------------------------------------------------------ read
    def pending(self) -> list[dict]:
        with self._lock:
            return [dict(i) for i in self._ideas.values() if i["status"] == "pending"]

    def reset(self) -> None:
        with self._lock:
            self._ideas.clear()
            self._snooze.clear()
            self._timed.clear()
            self._last = 0.0

    # ------------------------------------------------------------ run
    def run(self, snap: dict, now: datetime, firing: set[str], *, force: bool = False) -> list[dict]:
        """Look for savings. Returns events. `force` = the household asked."""
        from . import audit, budget, db, events, loadplan, regions
        if not force and time.monotonic() - self._last < EVERY_S:
            return []
        self._last = time.monotonic()
        b = budget.state(now, self.cfg)
        if not b.get("strict_mode"):
            return []
        mode = "extreme" if b.get("extreme") else "strict"
        R = regions.get(None)
        band = "peak" if (snap.get("tariff") == "peak" or budget._in_peak(now, R)) else "offpeak"
        load = float(snap.get("total_load_w") or 0.0)
        cap = (b.get("peak_cap_kw") if band == "peak" and b.get("peak_cap_kw") else b.get("max_kw"))
        user_home = (snap.get("occupancy") or {}).get("user_home")
        pressure = (force or band == "peak"
                    or (cap and load >= 0.8 * cap * 1000)
                    or (b.get("today_allowance_kwh") and
                        b.get("today_used_kwh", 0) >= 0.8 * b["today_allowance_kwh"]))
        when = loadplan.next_slot(now, band, R)
        devices = loadplan.devices_with_state(self.adapter)
        types = {d["id"]: d.get("type", "") for d in devices}
        opts = options(devices, firing=firing, user_home=user_home, band=band,
                       pressure=bool(pressure), when=when,
                       slot=lambda i, taken: loadplan.next_slot(
                           now, band, R, i, lambda x: types.get(x, ""), taken))
        with self._lock:
            waiting = {(i["kind"], i["device_id"]) for i in self._ideas.values()
                       if i["status"] == "pending"}
            mono = time.monotonic()
            opts = [o for o in opts if (o["kind"], o["device_id"]) not in waiting
                    and self._snooze.get((o["kind"], o["device_id"]), 0) <= mono]
        for i, o in enumerate(opts, 1):
            o["id"] = f"A{i}"
        out = self._suggest_times(now, R, types) if mode == "strict" and band == "peak" else []
        if not opts:
            return out
        facts = facts_text(mode=mode, budget_state=b, load_w=load, band=band,
                           user_home=user_home, firing=firing,
                           price=R["peak"] if band == "peak" else R["offpeak"], symbol=R["symbol"])
        picks, why, source, trace = choose(self.cfg, opts, facts)
        price = R["peak"] if band == "peak" else R["offpeak"]
        for o in picks:
            per_hour = o["saves_w"] / 1000.0 * price
            idea = {"id": uuid.uuid4().hex[:10], "kind": o["kind"], "device_id": o["device_id"],
                    "device": o["name"], "text": o["text"], "done": o["done"],
                    "why": why.get(o["id"]) or "", "saves_kw": round(o["saves_w"] / 1000.0, 2),
                    "saves_per_hour": round(per_hour, R["decimals"]), "symbol": R["symbol"],
                    "actions": o["actions"], "book": o.get("book"), "source": source,
                    "mode": mode, "status": "pending", "created_at": now.isoformat(timespec="seconds")}
            budget.record_decision("ADVICE", source, o["device_id"],
                                   f"{mode}: {o['text']}" + (f" -- {idea['why']}" if idea["why"] else ""),
                                   channel="advisor", prompt=trace.get("prompt"),
                                   model_input=trace.get("model_input"),
                                   model_output=trace.get("model_output"))
            if mode == "extreme":
                if idea.get("book"):
                    self._ai_time(idea, now, R, types)
                ok = self._carry_out(idea, source)
                idea["status"] = "done" if ok else "failed"
                if ok:
                    msg = (f"Extreme saving: {idea['done']} (saves about {idea['saves_kw']:.2f} kW"
                           f" -- {idea['symbol']}{idea['saves_per_hour']:,} an hour)."
                           + (f" {idea['why']}" if idea["why"] else ""))
                    db.add_message("system", "\U0001f4a1 " + msg, {"advice": idea})
                    events.emit("action", "Saving idea carried out", msg, risk_kind="energy")
                out.append({"type": "advice_done" if ok else "advice_failed", "idea": idea["id"]})
            else:
                with self._lock:
                    self._ideas[idea["id"]] = idea
                audit.record("advice.proposed", device_id=o["device_id"], decision_source=source,
                             channel="advisor", action_kind=f"advice_{o['kind']}",
                             detail=idea["text"] + (f" -- {idea['why']}" if idea["why"] else ""))
                events.emit("advice", "A saving idea", idea["text"], risk_kind="energy")
                out.append({"type": "advice_proposed", "idea": idea["id"]})
        return out

    # ------------------------------------------------------------ answers
    def accept(self, idea_id: str) -> dict:
        from . import audit
        with self._lock:
            idea = self._ideas.get(idea_id)
            if not idea or idea["status"] != "pending":
                return {"ok": False, "error": "that idea is no longer open"}
            idea["status"] = "accepted"
        if idea["kind"] == "better_time":
            ok = self._move(idea)
            idea["status"] = "done" if ok else "stale"
            if not ok:
                return {"ok": False, "error": "that booking has changed since; nothing was done"}
            return {"ok": True, "idea": idea, "message": idea["done"]}
        # Re-check before acting: the device must still be in the state the
        # idea was about. A stale "yes" changes nothing.
        from . import loadplan
        dev = next((d for d in loadplan.devices_with_state(self.adapter)
                    if d["id"] == idea["device_id"]), None)
        if not dev or not loadplan._running(dev):
            idea["status"] = "stale"
            audit.record("advice.stale", device_id=idea["device_id"], channel="advisor",
                         decision_source="user", action_kind=f"advice_{idea['kind']}",
                         detail="the device changed before the answer; nothing done")
            return {"ok": False, "error": f"{idea['device']} has changed since; nothing was done"}
        ok = self._carry_out(idea, "user")
        idea["status"] = "done" if ok else "failed"
        return {"ok": ok, "idea": idea, "message": idea["done"] if ok else "the device did not respond"}

    def dismiss(self, idea_id: str) -> dict:
        from . import audit
        with self._lock:
            idea = self._ideas.get(idea_id)
            if not idea or idea["status"] != "pending":
                return {"ok": False, "error": "that idea is no longer open"}
            idea["status"] = "dismissed"
            self._snooze[(idea["kind"], idea["device_id"])] = time.monotonic() + SNOOZE_S
        audit.record("advice.dismissed", device_id=idea["device_id"], channel="advisor",
                     decision_source="user", action_kind=f"advice_{idea['kind']}",
                     detail=f"{idea['text']}; not offered again for an hour")
        return {"ok": True, "idea": idea}

    # ------------------------------------------------------------ act
    def _suggest_times(self, now: datetime, region: dict, types: dict) -> list[dict]:
        """Strict Mode: if the model would run a booked chore at another hour,
        ask. The booking stays as it is until the household says yes."""
        from . import audit, budget, db, events, slotplan
        out: list[dict] = []
        if not llm.available(self.cfg):
            return out

        def type_of(i: str) -> str:
            return types.get(i, "")

        for start, _, job in budget.booked_chores("", type_of):
            if job["id"] in self._timed or budget._in_peak(start, region):
                continue
            self._timed.add(job["id"])
            try:
                pick = slotplan.decide(self.cfg, base=budget._offpeak_time(now, region), now=now,
                                       region=region, device_id=job["device_id"],
                                       name=job["device_name"], type_of=type_of,
                                       by="the household", moves=False)
            except Exception as exc:
                db.log("slotplan.failed", f"{type(exc).__name__}: {exc}", "error")
                continue
            if pick["source"] != budget.SOURCE_LLM or pick["at"] == start:
                continue
            idea = {"id": uuid.uuid4().hex[:10], "kind": "better_time",
                    "device_id": job["device_id"], "device": job["device_name"],
                    "text": f"run {job['device_name']} at {pick['at']:%H:%M} instead of {start:%H:%M}",
                    "done": f"moved {job['device_name']} to {pick['at']:%H:%M}",
                    "why": pick["reason"], "saves_kw": 0.0, "saves_per_hour": 0,
                    "symbol": region["symbol"], "actions": [], "source": pick["source"],
                    "job_id": job["id"], "from": job["next_run_at"],
                    "to": pick["at"].isoformat(timespec="minutes"),
                    "type": type_of(job["device_id"]), "mode": "strict", "status": "pending",
                    "created_at": now.isoformat(timespec="seconds")}
            with self._lock:
                self._ideas[idea["id"]] = idea
            audit.record("advice.proposed", device_id=job["device_id"],
                         decision_source=pick["source"], channel="advisor",
                         action_kind="advice_better_time",
                         detail=idea["text"] + (f" -- {idea['why']}" if idea["why"] else ""))
            events.emit("advice", "A better time", idea["text"], risk_kind="energy")
            out.append({"type": "advice_proposed", "idea": idea["id"]})
        return out

    def _move(self, idea: dict) -> bool:
        """The household said yes to another time; check it is still free."""
        from . import budget, db, loadplan
        types = {d["id"]: d.get("type", "") for d in loadplan.devices_with_state(self.adapter)}
        others = [(s, t) for s, t, _ in budget.booked_chores(idea["device_id"],
                                                             lambda i: types.get(i, ""))]
        if not budget.slot_fits(datetime.fromisoformat(idea["to"]), idea["type"], others):
            return False
        return db.move_job(idea["job_id"], idea["from"], idea["to"])

    def _ai_time(self, idea: dict, now: datetime, region: dict, types: dict) -> None:
        """Extreme saving: the model chooses when the paused chore finishes."""
        from . import budget, db, slotplan
        try:
            pick = slotplan.decide(self.cfg, base=budget._offpeak_time(now, region), now=now,
                                   region=region, device_id=idea["device_id"], name=idea["device"],
                                   type_of=lambda i: types.get(i, ""), by="the house", moves=False)
        except Exception as exc:
            db.log("slotplan.failed", f"{type(exc).__name__}: {exc}", "error")
            return
        if pick["source"] != budget.SOURCE_LLM:
            return
        old, new = idea["book"][11:16], f"{pick['at']:%H:%M}"
        idea["book"] = pick["at"].isoformat(timespec="minutes")
        for k in ("text", "done"):
            idea[k] = idea[k].replace(old, new)
        if pick["reason"]:
            idea["why"] = pick["reason"]

    def _carry_out(self, idea: dict, source: str) -> bool:
        from . import audit, budget, db
        res = audit.execute(self.adapter, idea["device_id"], idea["actions"],
                            context={"channel": "advisor", "decision_source": source,
                                     "action_kind": f"advice_{idea['kind']}", "tier": "energy"})
        if not res.get("ok"):
            return False
        budget.adjust_load(-idea["saves_kw"] * 1000.0)
        if idea.get("book"):
            db.add_job(device_id=idea["device_id"], device_name=idea["device"],
                       actions=[{"action": "power", "value": True}],
                       rule={"type": "once", "reason": "energy budget DELAY",
                             "decision_source": source},
                       next_run_at=idea["book"], source_text="paused by a saving idea")
        return True
