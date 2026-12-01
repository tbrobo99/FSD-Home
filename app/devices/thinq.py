"""Real LG appliance backend (official ThinQ Open API).

Requires: pip install thinqconnect
Credentials: https://smartsolution.developer.lge.com -> Cloud Developer ->
             Docs -> ThinQ Connect -> generate a Personal Access Token

IMPORTANT
The control payload differs per device type and changes between API revisions.
All payload assembly is isolated in `_build_control_payload()`. When connecting
a real appliance for the first time:

    1) python tools/thinq_check.py devices          # list devices and types
    2) python tools/thinq_check.py profile <id>     # dump that model's profile
    3) align the field names in _build_control_payload with the profile
    4) keep thinq.dry_run = true and watch the log to inspect the payload
    5) only then set dry_run = false

This way a field-name mismatch can never send a wrong command to hardware.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from datetime import datetime

from .base import CAPABILITIES, TYPE_LABELS, DeviceAdapter

TYPE_MAP = {
    "DEVICE_AIR_CONDITIONER": "air_conditioner",
    "DEVICE_AIR_PURIFIER": "air_purifier",
    "DEVICE_AIR_PURIFIER_FAN": "air_purifier",
    "DEVICE_WASHER": "washer",
    "DEVICE_DRYER": "dryer",
    "DEVICE_REFRIGERATOR": "refrigerator",
    "DEVICE_DISH_WASHER": "dish_washer",
    "DEVICE_WATER_HEATER": "water_heater",
    "DEVICE_DEHUMIDIFIER": "dehumidifier",
    "DEVICE_STYLER": "styler",
    "DEVICE_OVEN": "oven",
    "DEVICE_ROBOT_CLEANER": "robot_cleaner",
}

MODE_MAP = {"cool": "COOL", "heat": "HEAT", "dry": "DRY", "fan": "FAN", "auto": "AUTO"}
FAN_MAP = {"auto": "AUTO", "low": "LOW", "mid": "MID", "high": "HIGH"}

POLL_MIN_S = 60          # at most one LG status call per 60 seconds
BACKOFF_CAP_S = 1800     # 30-minute ceiling on 1314 backoff
CACHE_FILE = os.path.join(os.environ.get("DATA_DIR", "data"), "thinq_cache.json")

# A cached RC=ON reading is only safe to act on for a short window. The LG
# washer drops Remote Control on a timeout; acting on an hours-old cache is
# what makes the API reject the command with 1309 NOT_ALLOWED_API_AGAIN.
MAX_STATE_AGE_S = 300


def _state_age_s(state: dict) -> float | None:
    raw = (state or {}).get("last_updated")
    if not raw:
        return None
    try:
        dt = datetime.strptime(str(raw), "%Y-%m-%dT%H:%M:%S%z")
        return (datetime.now(dt.tzinfo) - dt).total_seconds()
    except Exception:
        return None


async def _make_session():
    """Create the aiohttp session on the adapter's own event loop."""
    import aiohttp  # type: ignore
    return aiohttp.ClientSession()


class ThinQAdapter(DeviceAdapter):
    backend_name = "thinq"

    def __init__(self, access_token: str, country_code: str = "US",
                 client_id: str = "", dry_run: bool = True) -> None:
        if not access_token:
            raise RuntimeError("thinq.access_token is empty; paste your PAT in config.json")

        try:
            from thinqconnect import ThinQApi  # type: ignore
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("thinqconnect is missing: pip install thinqconnect") from exc

        self.dry_run = dry_run
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()

        # thinqconnect >= 1.0 takes an aiohttp.ClientSession as its first
        # argument. The session must belong to the same loop the SDK calls
        # run on, so create it inside that loop before constructing ThinQApi.
        try:
            import aiohttp  # type: ignore
        except ImportError as exc:  # pragma: no cover - installed with thinqconnect
            raise RuntimeError("aiohttp is missing: pip install aiohttp") from exc
        self._session = self._run(_make_session())
        # Older SDK releases did not take a session; support both signatures.
        import inspect
        import uuid
        params = inspect.signature(ThinQApi.__init__).parameters
        kwargs = dict(
            access_token=access_token,
            country_code=country_code,
            client_id=client_id or str(uuid.uuid4()),
        )
        if "session" in params:
            kwargs["session"] = self._session
        self._api = ThinQApi(**kwargs)
        self._devices: list[dict] = []
        self._cache = {"state": {}, "stamp": {}, "fail": 0,
                       "next_allowed": 0, "paused_until": 0, "devices": []}
        self._load_cache()
        try:
            self._refresh_devices()
        except Exception as exc:
            cached = self._cache.get("devices")
            if cached:
                self._devices = cached
                print("[thinq] device refresh failed, using cached list:", exc)
            else:
                raise

    # ---------- sync bridge ----------

    def _run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=30)

    def _method(self, *names):
        for n in names:
            fn = getattr(self._api, n, None)
            if callable(fn):
                return fn
        raise RuntimeError(f"thinqconnect exposes none of these methods: {names}")

    # ---------- device list ----------

    def _refresh_devices(self) -> None:
        if self._cache.get("devices") and self._cache.get("paused_until", 0) > time.time():
            self._devices = self._cache["devices"]
            return
        fn = self._method("async_get_device_list", "get_device_list")
        raw = self._run(fn())
        items = raw.get("response", raw) if isinstance(raw, dict) else raw
        out = []
        for d in items or []:
            lg_type = (d.get("deviceInfo", {}) or {}).get("deviceType") or d.get("deviceType") or d.get("device_type") or ""
            internal = TYPE_MAP.get(lg_type, lg_type.lower().replace("device_", ""))
            info = d.get("deviceInfo", {}) or {}
            out.append({
                "id": d.get("deviceId") or d.get("device_id"),
                "name": info.get("alias") or d.get("alias") or internal,
                "type": internal,
                "room": info.get("roomName", "") or "Living Room",
                "online": d.get("online", True),
                "capabilities": CAPABILITIES.get(internal, ["power"]),
                "type_label": TYPE_LABELS.get(internal, lg_type),
                "lg_type": lg_type,
                "real_lg": True,
            })
        self._devices = out
        self._cache["devices"] = out
        self._save_cache()

    def list_devices(self) -> list[dict]:
        return json.loads(json.dumps(self._devices))

    def get_device(self, device_id: str) -> dict | None:
        for d in self._devices:
            if d["id"] == device_id:
                return d
        return None

    # ---------- state ----------

    def get_state(self, device_id: str) -> dict:
        """Cached status. At most one LG call / 60s, exponential backoff on 1314."""
        now = time.monotonic()
        cached = self._cache.get("state", {}).get(device_id)

        def decorated(state, stale, note=None):
            out = dict(state) if isinstance(state, dict) else {}
            out["last_updated"] = self._cache.get("stamp", {}).get(device_id)
            out["stale"] = bool(stale)
            out["real_lg"] = True
            if note:
                out["error"] = note
            else:
                out.pop("error", None)
            return out

        if now < self._cache.get("next_allowed", 0):
            if cached:
                # Re-derive fields from cached raw so calibration changes apply
                # to an existing cache without spending an LG API call (1314).
                fresh = self._recalibrate(cached)
                return decorated(fresh, True)
            return {"power": None, "error": "status read failed", "real_lg": True}

        fn = self._method("async_get_device_status", "async_get_device_status_profile",
                          "get_device_status")
        try:
            raw = self._run(fn(device_id))
            data = raw.get("response", raw) if isinstance(raw, dict) else raw
            state = self._normalize_state(self._flatten(data or {}))
            if state.get("error"):
                raise RuntimeError(str(state["error"]))
            self._cache["state"][device_id] = state
            self._cache["stamp"][device_id] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            self._cache["fail"] = 0
            self._cache["next_allowed"] = now + POLL_MIN_S
            self._save_cache()
            return decorated(state, False)
        except Exception as exc:
            msg = str(exc)
            self._cache["fail"] = int(self._cache.get("fail", 0)) + 1
            step = min(POLL_MIN_S * (2 ** min(self._cache["fail"] - 1, 5)), BACKOFF_CAP_S)
            self._cache["next_allowed"] = now + step
            self._save_cache()
            print("[thinq] status read failed (%s); backoff %ss" % (msg[:120], step))
            if cached:
                return decorated(cached, True, "LG API unavailable (rate limited)")
            return {"power": None, "error": "status read failed", "real_lg": True}

    def _load_cache(self) -> None:
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as fh:
                self._cache.update(json.load(fh) or {})
        except Exception:
            pass
        # wall-clock pause survives restarts; convert to monotonic deadline
        try:
            left = float(self._cache.get("paused_until", 0)) - time.time()
            if left > 0:
                self._cache["next_allowed"] = time.monotonic() + left
        except Exception:
            pass

    def _save_cache(self) -> None:
        try:
            os.makedirs(os.path.dirname(CACHE_FILE) or ".", exist_ok=True)
            tmp = CACHE_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._cache, fh, ensure_ascii=False)
            os.replace(tmp, CACHE_FILE)
        except Exception:
            pass

    @staticmethod
    def _flatten(data):
        """LG washer status arrives as a list like [ {runState, ...} ].
        Flatten the first element into a dict; leave dict payloads unchanged."""
        if isinstance(data, list):
            return data[0] if data and isinstance(data[0], dict) else {}
        return data if isinstance(data, dict) else {}

    def _recalibrate(self, cached: dict) -> dict:
        """Re-run normalization over a cached state's raw payload."""
        out = dict(cached)
        raw = cached.get("raw")
        if raw is not None:
            normalized = self._normalize_state(self._flatten(raw))
            for k, v in normalized.items():
                out[k] = v
            out["raw"] = raw
        return out

    @staticmethod
    def _normalize_state(data: dict) -> dict:
        """Flatten the LG payload into the internal shape; missing fields -> None."""
        def dig(*path, default=None):
            cur = data
            for p in path:
                if not isinstance(cur, dict) or p not in cur:
                    return default
                cur = cur[p]
            return cur

        power_raw = (dig("operation", "airConOperation", "power")
                     or dig("operation", "power") or dig("power"))
        # Real washer (FY9WTB): runState.currentState, remoteControlEnable,
        # timer and cycle are the authoritative fields. Remote Start requires
        # remoteControlEnabled == true (set physically in the LG ThinQ app).
        run_state = dig("runState", "currentState")
        remote_control = dig("remoteControlEnable", "remoteControlEnabled")
        washer = {
            "run_state": str(run_state).upper() if run_state is not None else None,
            "remote_control": (bool(remote_control)
                               if remote_control is not None else None),
            "cycle_count": dig("cycle", "cycleCount"),
            "remaining_min": dig("timer", "remainMinute"),
        }
        power = (None if power_raw is None
                 else str(power_raw).upper() in ("POWER_ON", "ON", "TRUE"))
        if run_state is not None:
            power = str(run_state).upper() not in ("POWER_OFF", "SLEEP", "OFF")
        return {
            "power": power,
            "mode": str(dig("airConJobMode", "currentJobMode", default="")).lower() or None,
            "target_temp": (dig("temperature", "targetTemperature")
                            or dig("temperatureInUnits", "targetTemperature")),
            "current_temp": (dig("temperature", "currentTemperature")
                             or dig("temperatureInUnits", "currentTemperature")),
            "fan": str(dig("airFlow", "windStrength", default="")).lower() or None,
            "raw": data,
            **washer,
        }

    # ---------- control ----------

    def _build_control_payload(self, device: dict, actions: list[dict]) -> dict:
        """Assemble the official control payload for this device type.

        TODO(calibrate): run `tools/thinq_check.py profile <id>` and align the
        field names below with your model's profile.
        """
        dtype = device.get("type")
        payload: dict = {}

        if dtype == "air_conditioner":
            for act in actions:
                name, value = act.get("action"), act.get("value")
                if name == "power":
                    payload.setdefault("operation", {})["airConOperation"] = {
                        "power": "POWER_ON" if value else "POWER_OFF"
                    }
                elif name == "temperature":
                    payload.setdefault("temperature", {})["targetTemperature"] = int(value)
                elif name == "mode":
                    payload.setdefault("airConJobMode", {})["currentJobMode"] = \
                        MODE_MAP.get(value, value)
                elif name == "fan":
                    payload.setdefault("airFlow", {})["windStrength"] = FAN_MAP.get(value, value)
        elif dtype == "washer":
            # Calibrated on a real DEVICE_WASHER (model FY9WTB, 2026-11-29):
            # its profile exposes operation.washerOperationMode (writable)
            # with START / STOP / POWER_OFF / WAKE_UP — NOT operation.power.
            # Re-check `tools/thinq_check.py profile <id>` for other models.
            # LG's own WasherSubDevice.set_washer_operation_mode() sends
            # {"location": {"locationName": "MAIN"}, **operation_payload}.
            # Without location the control endpoint rejects the call (1309).
            payload.setdefault("location", {})["locationName"] = "MAIN"
            for act in actions:
                name = act.get("action")
                if name == "start":
                    # Remote Start: launch the program pre-selected in the
                    # LG ThinQ app. This model has NO course field in its API
                    # profile — START uses the app's current selection.
                    payload.setdefault("operation", {})["washerOperationMode"] = "START"
                elif name == "power":
                    payload.setdefault("operation", {})["washerOperationMode"] = (
                        "WAKE_UP" if act.get("value") else "POWER_OFF"
                    )
                elif name in ("pause", "stop"):
                    payload.setdefault("operation", {})["washerOperationMode"] = "STOP"
        else:
            for act in actions:
                if act.get("action") == "power":
                    payload.setdefault("operation", {})["power"] = (
                        "POWER_ON" if act.get("value") else "POWER_OFF"
                    )
        return payload

    def apply(self, device_id: str, actions: list[dict]) -> dict:
        device = self.get_device(device_id)
        if not device:
            return {"ok": False, "applied": [], "error": f"Device {device_id} not found"}
        if not device.get("online"):
            return {"ok": False, "applied": [], "error": "device offline"}

        payload = self._build_control_payload(device, actions)

        # Safety gate: the real washer only accepts control while Remote
        # Control is enabled physically (LG ThinQ app -> 원격제어 3s).
        # Block live sends otherwise; dry_run still passes for payload checks.
        if not self.dry_run and device.get("type") == "washer" and actions:
            st = self.get_state(device_id)
            if st.get("remote_control") is not True:
                return {"ok": False, "applied": [], "payload": payload,
                        "error": "Remote Control is OFF on the washer. Enable it "
                                 "in the LG ThinQ app (long-press 원격제어 3s), then retry."}
            age = _state_age_s(st)
            if age is None or age > MAX_STATE_AGE_S:
                shown = "unknown" if age is None else f"{int(age)}s"
                return {"ok": False, "applied": [], "payload": payload,
                        "error": f"Washer state is too old ({shown}). Refresh the "
                                 "Hub until 'Last updated' shows the current time, "
                                 "then retry. Stale Remote Control is not accepted."}

        if self.dry_run:
            return {"ok": True, "applied": actions, "dry_run": True,
                    "payload": payload, "error": None}

        try:
            fn = self._method("async_post_device_control", "async_control_device",
                              "post_device_control")
            self._run(fn(device_id, payload))
        except Exception as exc:
            return {"ok": False, "applied": [], "error": f"control failed: {exc}"}

        return {"ok": True, "applied": actions, "payload": payload, "error": None}

    def close(self) -> None:
        """Close the aiohttp session and stop the background loop cleanly."""
        session = getattr(self, "_session", None)
        if session is not None and not session.closed:
            self._run(session.close())
        loop = getattr(self, "_loop", None)
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
