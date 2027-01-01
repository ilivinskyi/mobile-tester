"""Config stress (dark mode, font and display size, orientation, RTL, battery saver), a slow or missing network and an
incoming call, always restorable.

Each change records the original value first (core/restore.py), so a test never leaves a phone at 200% font
or in airplane mode: `session end` puts everything back.
"""

from __future__ import annotations

import re
import shlex

from ..core import restore, state
from .adb import Adb, AdbError

# Surface rotation per orientation name, as `settings system user_rotation` takes it.
ROTATIONS = {"portrait": "0", "landscape": "1", "reverse-portrait": "2", "reverse-landscape": "3"}

# A change by name -> the device settings it sets ("namespace/key" -> value).
CHANGES = {
    "dark": lambda v: {"uimode/night": "yes" if v == "on" else "no"},
    "font_scale": lambda v: {"system/font_scale": v},
    # Auto-rotate off, then a fixed rotation: works the same on a phone on the desk and on an emulator.
    "orientation": lambda v: {"system/accelerometer_rotation": "0", "system/user_rotation": ROTATIONS[v]},
    "battery_saver": lambda v: {"battery/saver": v},
    "touches": lambda v: {"system/show_touches": "1" if v == "on" else "0"},
    "network": lambda v: {"global/" + RATE_LIMIT: str(SLOW_BYTES)} if v == "slow" else {
        "connectivity/airplane": "on" if v == "offline" else "off"},
}

# Developer options' "Network download rate limit" (Android 13+). The emulator console has a speed setting as well,
# but it answers OK and slows nothing down (measured on API 37).
RATE_LIMIT = "ingress_rate_limit_bytes_per_second"
SLOW_BYTES = 32_000
NETWORK_KEYS = ("connectivity/airplane", "global/" + RATE_LIMIT)
DISPLAY_SIZES = ("small", "default", "largest")
# The caller of a faked call: a number reserved for fiction.
CALLER = "5550100"


def get(adb: Adb, key: str) -> str | None:
    if key == "uimode/night":
        return adb.shell("cmd", "uimode", "night").rsplit(":", 1)[-1].strip()
    if key == "wm/density":
        override = re.search(r"Override density: (\d+)", adb.shell("wm", "density"))
        return override.group(1) if override else None
    if key == "battery/saver":
        return "on" if adb.shell("settings", "get", "global", "low_power").strip() == "1" else "off"
    if key == "emulator/call":
        return None
    if key.startswith("prop/"):
        return adb.shell("getprop", key.split("/", 1)[1]).strip() or None
    if key.startswith("locale/"):
        out = adb.shell("cmd", "locale", "get-app-locales", key.split("/", 1)[1], "--user", "current")
        match = re.search(r"\[(.*?)\]", out)
        return (match.group(1).strip() or None) if match else None
    if key == "connectivity/airplane":
        return "on" if adb.shell("settings", "get", "global", "airplane_mode_on").strip() == "1" else "off"
    namespace, name = key.split("/", 1)
    value = adb.shell("settings", "get", namespace, name).strip()
    return None if value in ("", "null") else value


def put(adb: Adb, key: str, value: str | None) -> None:
    if key == "uimode/night":
        adb.shell("cmd", "uimode", "night", value or "no")
    elif key == "wm/density":
        adb.shell("wm", "density", value or "reset")
        _forget_density(adb)
    elif key == "battery/saver":
        # Android turns battery saver off while it charges, which an emulator and a phone on a cable always do.
        adb.shell("dumpsys", "battery", "unplug" if value == "on" else "reset")
        adb.shell("settings", "put", "global", "low_power", "1" if value == "on" else "0")
    elif key == "emulator/call":
        adb.run("emu", "gsm", "call" if value else "cancel", CALLER)
    elif key.startswith("prop/"):
        adb.shell("setprop", key.split("/", 1)[1], value or "false")
    elif key.startswith("locale/"):
        # Without --locales the list is emptied; setting the same languages again would change nothing.
        command = ("cmd", "locale", "set-app-locales", key.split("/", 1)[1], "--user", "current")
        adb.shell(*command)
        if value:
            adb.shell(*command, "--locales", shlex.quote(value))
    elif key == "connectivity/airplane":
        adb.shell("cmd", "connectivity", "airplane-mode", "enable" if value == "on" else "disable")
    else:
        namespace, name = key.split("/", 1)
        if value is None:
            adb.shell("settings", "delete", namespace, name)
        else:
            adb.shell("settings", "put", namespace, name, value)


def _forget_density(adb: Adb) -> None:
    """Density is cached with the other display facts (device.py); the next look reads it again."""
    path = state.device_dir(adb.serial) / "device.json"
    if cache := state.read_json(path):
        state.write_json(path, {k: v for k, v in cache.items() if k != "density"})


def _sdk(adb: Adb) -> int:
    return int(adb.getprop("ro.build.version.sdk") or 0)


def _set(adb: Adb, settings: dict[str, str]) -> dict[str, str]:
    for key, new in settings.items():
        original = get(adb, key)
        if key == "battery/saver" and original == new:
            continue  # the user's own choice: nothing to do, and nothing to put back
        restore.remember(adb.serial, key, original)
        put(adb, key, new)
    return settings


def change(adb: Adb, name: str, value: str) -> dict[str, str]:
    if name == "network" and value == "slow" and _sdk(adb) < 33:
        raise AdbError("slowing the network down needs Android 13 or newer; `net offline` works on every version")
    return _set(adb, CHANGES[name](value))


def battery_saver_on(adb: Adb) -> bool:
    """Whether Android really saves battery; it follows the setting about a second later."""
    return "Battery Saver is currently: ON" in adb.shell("dumpsys", "power", timeout=30)


def start_call(adb: Adb) -> None:
    _set(adb, {"emulator/call": CALLER})


def display_density(size: str, physical: int, width_px: int) -> int:
    """The dpi Settings > Display size uses for its smallest and largest step: 85% and up to 150% of the normal one,
    as long as the screen stays 320 dp wide. `width_px`: the screen's short side."""
    if size == "small":
        return round(physical * 0.85)
    return max(physical, min(round(physical * 1.5), width_px * 160 // 320))


def set_display_size(adb: Adb, size: str) -> int:
    """Settings > Display size; returns the dpi in use afterwards."""
    physical = int(re.search(r"Physical density: (\d+)", adb.shell("wm", "density")).group(1))
    sides = re.findall(r"size: (\d+)x(\d+)", adb.shell("wm", "size"))[-1]  # an override comes after the physical one
    dpi = physical if size == "default" else display_density(size, physical, min(map(int, sides)))
    _set(adb, {"wm/density": str(dpi)})
    return dpi


def set_rtl(adb: Adb, package: str, on: bool) -> None:
    """Lay one app out right to left, with its texts in the language they are in.

    `debug.force_rtl` alone changes nothing: Android works the direction out only when an app gets its languages. So
    the app is given the languages it has already, as its own. Needs Android 13 (per-app languages).
    """
    if _sdk(adb) < 33:
        raise AdbError("forcing right-to-left needs Android 13 or newer: on this version choose a right-to-left "
                       "language (Arabic, Hebrew) in the app or in the system settings")
    if not on:
        changed = restore.pending(adb.serial)
        restore_all(adb, [k for k in changed if k == "prop/debug.force_rtl" or k.startswith("locale/")])
        return
    key = f"locale/{package}"
    languages = get(adb, key) or get(adb, "system/system_locales") or adb.getprop("persist.sys.locale") \
        or adb.getprop("ro.product.locale") or "en-US"
    _set(adb, {"prop/debug.force_rtl": "true", key: languages})


def direction(adb: Adb, package: str) -> str | None:
    """"rtl" or "ltr": how Android lays the app's newest screen out now; None when it has none."""
    return parse_direction(adb.shell("dumpsys", "activity", "activities", timeout=30), package)


def parse_direction(dumpsys: str, package: str) -> str | None:
    inside = False
    for line in dumpsys.splitlines():
        if re.search(r"\* Hist +#\d+: ActivityRecord\{", line):
            inside = f" {package}/" in line
        elif inside and (match := re.search(r"CurrentConfiguration=.*\bld(rtl|ltr)\b", line)):
            return match.group(1)
    return None


def restore_all(adb: Adb, keys: list[str] | None = None) -> dict[str, str | None]:
    """Put recorded settings back (all, or only `keys`); returns what was restored."""
    saved = restore.pending(adb.serial)
    done = {k: v for k, v in saved.items() if keys is None or k in keys}
    for key, original in done.items():
        put(adb, key, original)
    restore.forget(adb.serial, list(done))
    return done


def over_wifi(serial: str) -> bool:
    """adb connected over the network (host:port or a wireless-debugging name): going offline would cut it."""
    return ":" in serial or "adb-tls-connect" in serial
