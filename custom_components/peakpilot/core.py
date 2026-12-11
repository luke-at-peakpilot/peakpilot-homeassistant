"""The PeakPilot add-on's logic, kept free of Home Assistant imports so it can be tested on its own.

PeakPilot plans the battery (Agile export, cheap-rate charging, Octopus sessions) and this add-on
carries the plan out at home through the battery's own Home Assistant integration. The plan is the
one every PeakPilot battery gets:

    {"discharge": [{"start_time": "16:00", "end_time": "19:00", "enabled": true}, ...],
     "dis_power": 100, "dis_stop": 20,
     "charge": [...], "chg_power": 100, "chg_stop": 95, "from_grid": true}

Times are UK local time. At any moment the plan asks for one of four things: export, charge from
the grid, hold (don't power the house from the battery), or normal self-use.

Safety rules:
* settings are only written when what the battery should do changes, plus a refresh every
  50 minutes, never every 30 seconds (inverter settings live in flash memory);
* when the plan runs out (24 hours without PeakPilot), or control is switched off or the add-on is
  removed, the battery goes back to its normal self-use;
* Huawei's forced charge and discharge last 60 minutes at most, so if Home Assistant stops, the
  battery goes back to normal on its own within the hour.
"""
from __future__ import annotations

import re
from datetime import time as dtime

VERSION = "0.1.0"
DEFAULT_SERVER = "https://app.peakpilot.co.uk"
API_PATH = "/api/home-assistant"
EVERY_S = 30
OFFLINE_PLAN_S = 24 * 3600
REFRESH_S = 50 * 60
COMMAND_MINUTES = 60

SELF_USE, CHARGE, HOLD, EXPORT = "self_use", "charge_grid", "hold", "export"
ACTION_NAMES = {SELF_USE: "self-use", CHARGE: "charging from the grid", HOLD: "holding", EXPORT: "exporting"}

SOLAREDGE, HUAWEI = "solaredge", "huawei"
PROFILES = {SOLAREDGE: "SolarEdge with a battery (SolarEdge Modbus)", HUAWEI: "Huawei LUNA2000 (Huawei Solar)"}


# ---------- the plan ----------
def _t(v) -> dtime | None:
    try:
        return dtime.fromisoformat(str(v)[:5])
    except ValueError:
        return None


def in_window(t: dtime, a: dtime, b: dtime) -> bool:
    if a == b:
        return False
    return a <= t < b if a < b else (t >= a or t < b)


def active(periods, t: dtime) -> bool:
    for p in periods or []:
        a, b = _t(p.get("start_time")), _t(p.get("end_time"))
        if p.get("enabled") and a and b and in_window(t, a, b):
            return True
    return False


def decide(plan: dict, t: dtime, soc: float | None) -> tuple[str, int]:
    """(action, power % of the battery's rate) the plan wants at UK local time `t`.

    The same rules as PeakPilot's other batteries: an export window exports down to its stop level,
    then holds; a charge window charges from the grid up to its stop level (or, without grid
    charging, just holds); otherwise normal self-use."""
    soc = 0.0 if soc is None else float(soc)
    if active(plan.get("discharge"), t):
        if soc > float(plan.get("dis_stop", 10)):
            return EXPORT, int(plan.get("dis_power", 100))
        return HOLD, 100
    if active(plan.get("charge"), t):
        if plan.get("from_grid", True) and soc < float(plan.get("chg_stop", 100)):
            return CHARGE, int(plan.get("chg_power", 100))
        return HOLD, 100
    return SELF_USE, 100


# ---------- readings ----------
def to_kw(state, unit) -> float | None:
    """A Home Assistant power state in W or kW → kW (None if unavailable)."""
    try:
        v = float(state)
    except (TypeError, ValueError):
        return None
    u = (unit or "W").strip().lower()
    return v if u == "kw" else v / 1000 if u == "w" else v / 1_000_000 if u == "mw" else v


def percent(state) -> float | None:
    try:
        v = float(state)
    except (TypeError, ValueError):
        return None
    return round(max(0.0, min(100.0, v)), 1)


def reading(soc, battery_kw, battery_positive: str, grid_kw, grid_positive: str, pv_kw=None, load_kw=None,
            updated: str | None = None) -> dict:
    """The reading PeakPilot expects, in kW. `battery_positive` says what a positive battery power
    means ("charging" or "discharging"); `grid_positive` the same for the grid ("import" or "export")."""
    def split(v, positive_first):
        if v is None:
            return None, None
        pos, neg = max(v, 0.0), max(-v, 0.0)
        return (pos, neg) if positive_first else (neg, pos)

    chg, dis = split(battery_kw, battery_positive == "charging")
    imp, exp = split(grid_kw, grid_positive == "import")
    r = lambda v: None if v is None else round(max(0.0, v), 3)  # noqa: E731
    return {"pv": r(pv_kw), "battery_charge": r(chg), "battery_discharge": r(dis), "grid_import": r(imp),
            "grid_export": r(exp), "load": r(load_kw), "soc": soc, "updated": updated}


# ---------- carrying out an action ----------
def _words(option: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", str(option).lower()).strip() + " "


OPTION_RULES = {
    # what a SolarEdge select option must (and mustn't) say, so this works whatever the exact labels
    # are (the official SolarEdge Modbus integration and the HACS solaredge_modbus_multi differ)
    "remote": (["remote"], []),
    "always": (["always"], []),
    SELF_USE: (["self"], []),
    CHARGE: (["charge", "grid"], []),
    HOLD: (["charge", "solar"], ["grid", "clipped"]),
    EXPORT: (["export"], []),
}


def pick_option(options, rule: str) -> str | None:
    want, avoid = OPTION_RULES[rule]
    for o in options or []:
        w = _words(o)
        if all(f" {x}" in w for x in want) and not any(f" {x}" in w for x in avoid):
            return o
    return None


class ControlError(RuntimeError):
    pass


def calls_for(profile: str, cfg: dict, action: str, pct: int, options) -> list[tuple[str, str, dict]]:
    """The Home Assistant service calls that make the battery do `action` at `pct` % of its rate.
    `options(entity_id)` gives a select's options."""
    max_c, max_d = float(cfg.get("max_charge_w") or 5000), float(cfg.get("max_discharge_w") or 5000)
    if profile == SOLAREDGE:
        out = [_select(cfg, "command_mode", action, options)]
        c = max_c * pct / 100 if action == CHARGE else max_c
        d = max_d * pct / 100 if action == EXPORT else max_d
        for key, v in (("charge_limit", c), ("discharge_limit", d)):
            if cfg.get(key):
                out.append(("number", "set_value", {"entity_id": cfg[key], "value": round(v)}))
        return out
    if profile == HUAWEI:
        dev = {"device_id": cfg["device_id"]}
        grid = cfg.get("charge_from_grid")
        if action == SELF_USE:
            return [("huawei_solar", "stop_forcible_charge", dev)]
        if action == EXPORT:
            return [("huawei_solar", "forcible_discharge",
                     {**dev, "duration": COMMAND_MINUTES, "power": str(round(max_d * pct / 100))})]
        out = []
        if grid:
            out.append(("switch", "turn_on" if action == CHARGE else "turn_off", {"entity_id": grid}))
        w = max_c * pct / 100 if action == CHARGE else max_c
        out.append(("huawei_solar", "forcible_charge", {**dev, "duration": COMMAND_MINUTES, "power": str(round(w))}))
        return out
    raise ControlError(f"unknown battery type {profile!r}")


def _select(cfg: dict, key: str, rule: str, options) -> tuple[str, str, dict]:
    ent = cfg.get(key)
    if not ent:
        raise ControlError(f"no {key.replace('_', ' ')} control chosen")
    opt = pick_option(options(ent), rule)
    if opt is None:
        raise ControlError(f"{ent} has no option for {ACTION_NAMES.get(rule, rule)}")
    return ("select", "select_option", {"entity_id": ent, "option": opt})


def take_control(profile: str, cfg: dict, options, current) -> tuple[list[tuple[str, str, dict]], dict]:
    """Calls that hand the battery to PeakPilot, and what to remember to hand it back.
    `current(entity_id)` gives an entity's state now."""
    if profile == SOLAREDGE:
        keep = {"control_mode": current(cfg["control_mode"])}
        out = []
        if cfg.get("ac_charge_policy"):
            keep["ac_charge_policy"] = current(cfg["ac_charge_policy"])
            out.append(_select(cfg, "ac_charge_policy", "always", options))
        if cfg.get("default_mode"):
            keep["default_mode"] = current(cfg["default_mode"])
            out.append(_select(cfg, "default_mode", SELF_USE, options))
        if cfg.get("command_timeout"):
            out.append(("number", "set_value", {"entity_id": cfg["command_timeout"], "value": COMMAND_MINUTES * 60}))
        out.append(_select(cfg, "control_mode", "remote", options))
        return out, keep
    if profile == HUAWEI:
        keep = {"charge_from_grid": current(cfg["charge_from_grid"])} if cfg.get("charge_from_grid") else {}
        return [], keep
    raise ControlError(f"unknown battery type {profile!r}")


def release(profile: str, cfg: dict, keep: dict, options) -> list[tuple[str, str, dict]]:
    """Calls that give the battery back to its own settings (self-use)."""
    keep = keep or {}
    if profile == SOLAREDGE:
        out = []
        for key in ("control_mode", "ac_charge_policy", "default_mode"):
            ent = cfg.get(key)
            if not ent:
                continue
            was = keep.get(key)
            if key == "control_mode" and (not was or pick_option([was], "remote")):
                was = pick_option(options(ent), SELF_USE)  # never hand back "remote control"
            if was and was in (options(ent) or []):
                out.append(("select", "select_option", {"entity_id": ent, "option": was}))
        # the control mode goes back last, after the settings that only matter in remote control
        out.sort(key=lambda c: c[2]["entity_id"] == cfg.get("control_mode"))
        return out
    if profile == HUAWEI:
        out = [("huawei_solar", "stop_forcible_charge", {"device_id": cfg["device_id"]})]
        if cfg.get("charge_from_grid") and keep.get("charge_from_grid") in ("on", "off"):
            out.append(("switch", f"turn_{keep['charge_from_grid']}", {"entity_id": cfg["charge_from_grid"]}))
        return out
    raise ControlError(f"unknown battery type {profile!r}")


class Controller:
    """Decides, every round, which service calls (if any) to make. Its state is saved between restarts."""

    def __init__(self, profile: str, cfg: dict, state: dict | None = None):
        self.profile, self.cfg = profile, cfg
        self.state = state if state is not None else {}

    def usable_plan(self, now: float) -> dict | None:
        plan = self.state.get("plan")
        if not plan or now - float(self.state.get("plan_from") or 0) > OFFLINE_PLAN_S:
            return None
        return plan

    def new_plan(self, plan: dict, now: float) -> None:
        self.state["plan"], self.state["plan_from"] = plan, now

    def step(self, now: float, t: dtime, soc: float | None, enabled: bool, options, current) -> list[tuple[str, str, dict]]:
        s = self.state
        self._before = {k: s.get(k) for k in ("in_control", "keep", "applied", "applied_at")}
        plan = self.usable_plan(now) if enabled else None
        if not plan or soc is None:
            s["action"] = None if enabled else "paused"
            if s.get("in_control"):
                calls = release(self.profile, self.cfg, s.get("keep") or {}, options)
                s.update(in_control=False, applied=None, applied_at=None)
                return calls
            return []
        action, pct = decide(plan, t, soc)
        key = [action, pct]
        calls = []
        if not s.get("in_control"):
            calls, keep = take_control(self.profile, self.cfg, options, current)
            s["keep"] = keep
        if calls or s.get("applied") != key or now - float(s.get("applied_at") or 0) >= REFRESH_S:
            calls += calls_for(self.profile, self.cfg, action, pct, options)
            s.update(in_control=True, applied=key, applied_at=now)
        s["action"] = action
        return calls

    def mark_failed(self) -> None:
        """A call from the last step failed: put things as they were, so the next round tries again."""
        self.state.update(getattr(self, "_before", {}))
        self.state["applied"] = None

    def status(self) -> str:
        a = self.state.get("action")
        if a == "paused":
            return "paused"
        return ACTION_NAMES.get(a, "waiting for a plan")
