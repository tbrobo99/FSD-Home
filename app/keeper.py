"""Extreme saving: hold the house under the household's max kW while it runs.

The gate stops a *start* from crossing the limit. Cooking is never stopped or
moved, so it can still carry the house over it; this module then eases what can
wait -- pause the air conditioner for the minutes the oven or cooktop is on,
switch off a dehumidifier nobody needs, or pause a chore -- and gives it back
as soon as it fits. The code prepares the plans and checks they fit; the model
picks one, and without a model the first (shortest inconvenience) is taken.

Never touched: cooking, the range hood, the fridge, air cleaning, cooling
during heat stress, the dehumidifier during a mold risk. When cooking alone is
over the limit the household is told, and nothing is refused.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import llm

MAX_PAUSE_MIN = 60        # a paused AC comes back by then, whatever the load
EVERY_S = 30              # give a change time to show before making another
PAUSE_REASON = "limit pause"

SYSTEM = """You keep a home under the maximum kW its household chose. Extreme saving
is on, so the household has left the choice to you. Cooking cannot wait and is
never touched. Each plan below is safe and lists the load after it.

Choose ONE plan by its id: the one that stays under the limit, saves the most
energy or money, and is least likely to bother the people at home.

Never choose a plan that is not listed. You cannot execute anything yourself.
Answer with JSON only and nothing else:
{"plan": "K1", "reason": "one short sentence for the household"}"""


class LimitKeeper:
    def __init__(self, adapter, cfg: dict) -> None:
        self.adapter = adapter
        self.cfg = cfg
        self.reset()

    def reset(self) -> None:
        self._paused: dict[str, dict] = {}     # AC id -> {name, draw, until, job}
        self._left_alone: set[str] = set()     # not paused again in this episode
        self._next: datetime | None = None
        self._told = False
        self._acting = False

    # ------------------------------------------------------------ the household's hand
    def note(self, device_id: str, actions: list[dict]) -> None:
        """Someone else switched a paused AC on or off: it is theirs again."""
        if self._acting or device_id not in self._paused:
            return
        if any(a.get("action") == "power" for a in actions):
            self._forget(device_id)

    def _forget(self, device_id: str) -> None:
        from . import db
        p = self._paused.pop(device_id, None)
        self._left_alone.add(device_id)
        if p and p.get("job"):
            db.delete_job(p["job"])

    # ------------------------------------------------------------ one look
    def run(self, snap: dict, now: datetime, firing: set[str]) -> list[dict]:
        from . import budget, loadplan
        cap = budget.max_kw(self.cfg)
        on = bool(cap and budget.extreme(self.cfg)
                  and budget.state(now, self.cfg)["strict_mode"])
        if not on and not self._paused:
            return []
        devices = loadplan.devices_with_state(self.adapter)
        load = float(snap.get("total_load_w") or 0.0)
        cap_w = (cap or 0.0) * 1000.0

        out, load = self._give_back(devices, load, cap_w if on else float("inf"), firing, now)
        if not on:
            return out
        if load <= cap_w:
            if not self._paused:               # the episode is over
                self._left_alone.clear()
                self._told = False
            return out
        if out or (self._next and now < self._next):
            return out
        self._next = now + timedelta(seconds=EVERY_S)

        plans = self.plans(devices, load, cap_w, firing, now)
        if not plans:
            if not self._told:
                self._told = True
                out.append(self._say(f"Cooking is taking the house to {load / 1000:.1f} kW, over your "
                                     f"{cap:g} kW limit. Cooking is never stopped, and nothing "
                                     f"else is left to ease.", "limit_exempt"))
            return out
        plan, why, source, trace = self.choose(plans, load, cap, firing, now)
        budget.record_decision("HOLD_LIMIT", source, plan["steps"][0]["device_id"],
                               plan["text"] + (f" -- {why}" if why else ""),
                               channel="keeper", prompt=trace["prompt"],
                               model_input=trace["model_input"],
                               model_output=trace["model_output"], now=now)
        done = self._carry_out(plan["steps"], source, now)
        if done:
            out.append(self._say(f"The house was at {load / 1000:.1f} kW, over your {cap:g} kW limit: "
                                 f"I {' and '.join(done)}." + (f" {why}" if why else ""), "limit_held"))
        return out

    # ------------------------------------------------------------ plans
    def _steps(self, devices, firing, now) -> list[dict]:
        """What may be eased right now, smallest inconvenience first."""
        from . import budget, loadplan, regions
        types = {d["id"]: d.get("type", "") for d in devices}
        R = regions.get(None)
        band = "peak" if budget._in_peak(now, R) else "offpeak"
        shed = loadplan.shed_options(
            devices, exclude="", firing=firing, user_home=None, when=now,
            slot=lambda i, taken: loadplan.next_slot(now, band, R, i,
                                                     lambda x: types.get(x, ""), taken))
        out = [s for s in shed if types.get(s["device_id"]) != "air_conditioner"]
        out = [s for s in out if not s.get("book")] + self._ac_pauses(devices, firing) \
            + [s for s in out if s.get("book")]
        return out

    def _ac_pauses(self, devices, firing) -> list[dict]:
        from . import loadplan
        if "heat_health" in firing:
            return []
        acs = [d for d in devices if d.get("type") == "air_conditioner" and loadplan._running(d)
               and d.get("online", True) and d["id"] not in self._left_alone]
        return [{"device_id": d["id"], "name": d["name"], "pause": True,
                 "actions": [{"action": "power", "value": False}], "saves_w": loadplan._draw(d),
                 "text": f"pause {d['name']} until it fits again (at most {MAX_PAUSE_MIN} min)",
                 "done": f"paused {d['name']}; it comes back as soon as it fits"}
                for d in sorted(acs, key=lambda d: -loadplan._draw(d))]

    def plans(self, devices, load, cap_w, firing, now) -> list[dict]:
        steps = self._steps(devices, firing, now)
        chores = [s for s in steps if s.get("book")]
        rest = [s for s in steps if not s.get("book")]
        out, seen = [], set()
        for order in (rest + chores, chores + rest):
            chosen, w = [], load
            for s in order:
                if w <= cap_w:
                    break
                chosen.append(s)
                w -= s["saves_w"]
            key = frozenset(s["device_id"] for s in chosen)
            if chosen and key not in seen:
                seen.add(key)
                out.append({"steps": chosen, "after_w": w,
                            "text": "; ".join(s["text"] for s in chosen)})
        if any(p["after_w"] <= cap_w for p in out):
            out = [p for p in out if p["after_w"] <= cap_w]
        for i, p in enumerate(out, 1):
            p["id"] = f"K{i}"
        return out

    def choose(self, plans, load, cap, firing, now) -> tuple[dict, str, str, dict]:
        from . import budget
        facts = (f"Now: {now:%a %H:%M}. House: {load / 1000:.2f} kW. Limit: {cap:g} kW. "
                 f"Someone home: {budget._house.get('user_home')}. "
                 f"Risks above 50: {', '.join(sorted(firing)) or 'none'}.")
        user = facts + "\n\nPlans:\n" + "\n".join(
            f"- {p['id']}: {p['text']} (house after: {p['after_w'] / 1000:.2f} kW)" for p in plans)
        if len(plans) == 1:
            return plans[0], "", budget.SOURCE_RULES, {"prompt": SYSTEM, "model_input": user,
                                                       "model_output": None}
        pick, why, source, trace = llm.pick(self.cfg, SYSTEM, user, [p["id"] for p in plans])
        return next((p for p in plans if p["id"] == pick), plans[0]), why, source, trace

    # ------------------------------------------------------------ act
    def _execute(self, device_id, actions, source, kind) -> bool:
        from . import audit
        self._acting = True
        try:
            return bool(audit.execute(self.adapter, device_id, actions,
                                      context={"channel": "keeper", "decision_source": source,
                                               "action_kind": kind, "tier": "energy"}).get("ok"))
        finally:
            self._acting = False

    def _carry_out(self, steps, source, now) -> list[str]:
        from . import budget, db
        done = []
        for s in steps:
            if not self._execute(s["device_id"], s["actions"], source, "hold_limit"):
                continue
            budget.adjust_load(-s["saves_w"])
            done.append(s["done"])
            if s.get("pause"):
                until = now + timedelta(minutes=MAX_PAUSE_MIN)
                # A real job, so the cooling comes back even after a restart.
                job = db.add_job(device_id=s["device_id"], device_name=s["name"],
                                 actions=[{"action": "power", "value": True}],
                                 rule={"type": "once", "reason": PAUSE_REASON,
                                       "decision_source": source},
                                 next_run_at=until.isoformat(timespec="seconds"),
                                 source_text="paused to stay under the kW limit")
                self._paused[s["device_id"]] = {"name": s["name"], "draw": s["saves_w"],
                                                "until": until, "job": job}
            elif s.get("book"):
                db.add_job(device_id=s["device_id"], device_name=s["name"],
                           actions=[{"action": "power", "value": True}],
                           rule={"type": "once", "reason": budget.BOOKED_REASON,
                                 "decision_source": source},
                           next_run_at=s["book"], source_text="paused to stay under the kW limit")
        return done

    def _give_back(self, devices, load, cap_w, firing, now) -> tuple[list[dict], float]:
        from . import budget, db, loadplan
        out = []
        by = {d["id"]: d for d in devices}
        for dev_id, p in list(self._paused.items()):
            if loadplan._running(by.get(dev_id) or {}):
                self._forget(dev_id)                       # already back on
                continue
            if not ("heat_health" in firing or now >= p["until"] or load + p["draw"] <= cap_w):
                continue
            if not self._execute(dev_id, [{"action": "power", "value": True}],
                                 budget.SOURCE_RULES, "hold_limit_end"):
                continue
            del self._paused[dev_id]
            db.delete_job(p["job"])
            if load + p["draw"] > cap_w:
                self._left_alone.add(dev_id)               # had its full pause
            load += p["draw"]
            budget.adjust_load(p["draw"])
            out.append(self._say(f"{p['name']} is back on.", "limit_given_back"))
        return out, load

    def _say(self, msg: str, kind: str) -> dict:
        from . import db, events
        db.add_message("system", "⚡ " + msg, {"keeper": kind})
        events.emit("energy", "Your kW limit", msg)
        return {"type": kind, "text": msg}
