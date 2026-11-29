#!/usr/bin/env python3
"""ThinQ connection check and calibration helper.

Run these in order the first time you connect real appliances:

    python tools/thinq_check.py ping
    python tools/thinq_check.py devices
    python tools/thinq_check.py profile <device_id>
    python tools/thinq_check.py dump        # list available SDK methods

The profile output tells you which field names to use in
app/devices/thinq.py -> _build_control_payload().
"""
from __future__ import annotations

import asyncio
import json
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402


def load_cfg() -> dict:
    config.ensure_file()
    return config.load()


def get_api(cfg: dict):
    try:
        import aiohttp  # type: ignore
        import inspect
        from thinqconnect import ThinQApi  # type: ignore
    except ImportError as exc:
        print(f"Missing dependency: {exc}. Run: pip install thinqconnect")
        sys.exit(1)

    t = cfg.get("thinq", {})
    if not t.get("access_token"):
        print("thinq.access_token is empty in config.json.")
        print("Generate a PAT at https://smartsolution.developer.lge.com and paste it in.")
        sys.exit(1)

    client_id = t.get("client_id") or str(uuid.uuid4())
    if not t.get("client_id"):
        config.update(thinq={"client_id": client_id})
        print(f"[info] generated and saved client_id: {client_id}")

    kwargs = dict(
        access_token=t["access_token"],
        country_code=t.get("country_code", "US"),
        client_id=client_id,
    )
    # thinqconnect >= 1.0 needs an aiohttp.ClientSession. The CLI's calls each
    # run with asyncio.run(), so the session must be created inside a loop that
    # stays open for the whole script. A module-level loop does that.
    global _LOOP, _SESSION
    if "session" in inspect.signature(ThinQApi.__init__).parameters:
        if _SESSION is None:
            _LOOP = asyncio.new_event_loop()
            # aiohttp 3.14 requires a *running* loop at construction time.
            async def _new_session():
                return aiohttp.ClientSession()
            _SESSION = _LOOP.run_until_complete(_new_session())
        kwargs["session"] = _SESSION
    return ThinQApi(**kwargs)


_LOOP = None
_SESSION = None


def shutdown() -> None:
    """Close the CLI's session/loop so no unclosed-session warning is printed."""
    global _LOOP, _SESSION
    if _SESSION is not None and not _SESSION.closed:
        _LOOP.run_until_complete(_SESSION.close())
    if _LOOP is not None:
        _LOOP.close()
        _LOOP = None
        _SESSION = None


def call(api, *names, **kwargs):
    for n in names:
        fn = getattr(api, n, None)
        if callable(fn):
            # Run on the same loop the aiohttp session was created on.
            if _LOOP is not None:
                return _LOOP.run_until_complete(fn(**kwargs))
            return asyncio.run(fn(**kwargs))
    raise RuntimeError(f"None of {names} exist on the SDK. Try: dump")


def cmd_ping(api) -> None:
    print("Calling the device list endpoint...")
    try:
        raw = call(api, "async_get_device_list", "get_device_list")
        print("[ok] authenticated, device data received.")
        print(json.dumps(raw, ensure_ascii=False, indent=2)[:1200])
    except Exception as exc:
        print("[fail] " + str(exc))
        print("\nCheck, in order:")
        print("  1) country_code matches the region of your LG account")
        print("  2) the PAT has not expired and has no stray whitespace")
        print("  3) the personal ThinQ API is available in your region")


def cmd_devices(api) -> None:
    raw = call(api, "async_get_device_list", "get_device_list")
    items = raw.get("response", raw) if isinstance(raw, dict) else raw
    print(f"{len(items or [])} device(s)\n")
    for d in items or []:
        info = d.get("deviceInfo", {}) or {}
        print(f"  id    : {d.get('deviceId')}")
        print(f"  name  : {info.get('alias') or d.get('alias')}")
        print(f"  type  : {d.get('deviceType')}")
        print(f"  online: {d.get('online')}")
        print("  " + "-" * 40)


def cmd_profile(api, device_id: str) -> None:
    raw = call(api, "async_get_device_profile", "get_device_profile",
               device_id=device_id)
    print(json.dumps(raw, ensure_ascii=False, indent=2))
    print("\nUse these field names (operation / airConJobMode / temperature ...) to "
          "align _build_control_payload() in app/devices/thinq.py.")


def cmd_status(api, device_id: str) -> None:
    raw = call(api, "async_get_device_status", "get_device_status",
               device_id=device_id)
    print(json.dumps(raw, ensure_ascii=False, indent=2))


def cmd_dump(api) -> None:
    print("Available ThinQApi methods:")
    for n in sorted(dir(api)):
        if n.startswith("_") or not callable(getattr(api, n)):
            continue
        print("  " + n)


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return

    cfg = load_cfg()
    api = get_api(cfg)

    cmd = args[0]
    if cmd == "ping":
        cmd_ping(api)
    elif cmd == "devices":
        cmd_devices(api)
    elif cmd == "profile" and len(args) > 1:
        cmd_profile(api, args[1])
    elif cmd == "status" and len(args) > 1:
        cmd_status(api, args[1])
    elif cmd == "dump":
        cmd_dump(api)
    else:
        print(__doc__)
    shutdown()


if __name__ == "__main__":
    main()
