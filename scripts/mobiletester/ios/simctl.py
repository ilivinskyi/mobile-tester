"""Simulators through `xcrun simctl`: discovery, apps, locale, screenshots."""

from __future__ import annotations

import json
import plistlib
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..core import restore


class SimctlError(Exception):
    pass


class DeviceError(Exception):
    """No simulator, or none that can be chosen without asking."""


def xcrun() -> str:
    path = shutil.which("xcrun")
    if not path:
        raise SimctlError("xcrun not found: install Xcode and its command line tools (xcode-select --install)")
    return path


def run(*args: str, timeout: float = 120, input_: bytes | None = None) -> bytes:
    proc = subprocess.run([xcrun(), "simctl", *args], capture_output=True, timeout=timeout, input=input_)
    if proc.returncode != 0:
        message = proc.stderr.decode(errors="replace").strip() or proc.stdout.decode(errors="replace").strip()
        raise SimctlError(f"simctl {' '.join(args[:2])}: {message}")
    return proc.stdout


def parse_displays(listing: str) -> dict[str, tuple[int, int]]:
    """Screen ID -> width and height in pixels of the built-in screens, out of `simctl io enumerate`. Every simulator
    also has others, for a TV or CarPlay."""
    displays = {}
    for block in listing.split("Screen ID: ")[1:]:
        size = re.search(r"Pixel Size: \{(\d+), (\d+)\}", block)
        if size and "Screen Type: Integrated" in block:
            displays[block.split()[0]] = (int(size[1]), int(size[2]))
    return displays


def displays(udid: str) -> dict[str, tuple[int, int]]:
    return parse_displays(run("io", udid, "enumerate").decode(errors="replace"))


def lit_display(displays: dict[str, tuple[int, int]], screen: list[float], scale: float) -> str:
    """The display of a folding iPhone that has the size the person sees."""
    wanted = sorted(side * scale for side in screen)
    return min(displays, key=lambda d: sum(abs(a - b) for a, b in zip(sorted(displays[d]), wanted, strict=True)))


@dataclass
class Simulator:
    udid: str
    name: str
    state: str
    runtime: str  # "iOS 27.0"

    kind = "simulator"

    @property
    def booted(self) -> bool:
        return self.state == "Booted"

    @property
    def os_version(self) -> str:
        return self.runtime.split(" ", 1)[-1]


def runtime_name(identifier: str) -> str:
    """'com.apple.CoreSimulator.SimRuntime.iOS-27-0' -> 'iOS 27.0'.

    A device can have a runtime of its own, named after its model: the iPhone Duo's is 'iOS-27-2-iPhone19-4'.
    """
    match = re.search(r"SimRuntime\.(\w+?)-(\d+(?:-\d+)*)(?:-[A-Za-z]\w*(?:-\w+)*)?$", identifier)
    if not match:
        return identifier
    return f"{match.group(1)} {match.group(2).replace('-', '.')}"


def parse_devices(listing: dict) -> list[Simulator]:
    sims = []
    for runtime, devices in listing.get("devices", {}).items():
        name = runtime_name(runtime)
        if not name.startswith(("iOS", "iPadOS")):
            continue
        for d in devices:
            if d.get("isAvailable", True):
                sims.append(Simulator(udid=d["udid"], name=d["name"], state=d["state"], runtime=name))
    return sims


def list_devices() -> list[Simulator]:
    return parse_devices(json.loads(run("list", "devices", "--json")))


def pick(simulators: list[Simulator], wanted: str | None) -> Simulator:
    """By UDID or name; without one, the only booted simulator."""
    if wanted:
        for sim in simulators:
            if wanted in (sim.udid, sim.name):
                if not sim.booted:
                    raise DeviceError(f"{sim.name} ({sim.udid}) is not booted: `xcrun simctl boot {sim.udid}`")
                return sim
        raise DeviceError(f"no simulator named or with UDID '{wanted}' (see `idt devices`)")
    booted = [s for s in simulators if s.booted]
    if not booted:
        raise DeviceError("no booted simulator: boot one with `xcrun simctl boot \"iPhone 17\"` "
                          "(names in `idt devices`), then open Simulator.app to watch it")
    if len(booted) > 1:
        names = ", ".join(f"{s.name} ({s.udid})" for s in booted)
        raise DeviceError(f"several simulators are booted ({names}): pass -s UDID")
    return booted[0]


def find(wanted: str | None) -> Simulator:
    return pick(list_devices(), wanted)


# --- apps ------------------------------------------------------------------------------------

def parse_app_list(raw: bytes) -> dict[str, dict]:
    """`simctl listapps` prints an old-style plist; plutil turns it into JSON."""
    proc = subprocess.run(["plutil", "-convert", "json", "-o", "-", "-"], input=raw, capture_output=True)
    if proc.returncode != 0:
        raise SimctlError(f"cannot read the app list: {proc.stderr.decode(errors='replace')}")
    return json.loads(proc.stdout)


def apps(udid: str) -> dict[str, dict]:
    return parse_app_list(run("listapps", udid))


def app_path(udid: str, bundle_id: str) -> Path:
    try:
        return Path(run("get_app_container", udid, bundle_id, "app").decode().strip())
    except SimctlError as exc:
        raise SimctlError(f"{bundle_id} is not installed on this simulator") from exc


def installed(udid: str, bundle_id: str) -> bool:
    try:
        app_path(udid, bundle_id)
    except SimctlError:
        return False
    return True


def info_plist(app: Path) -> dict:
    with (app / "Info.plist").open("rb") as fh:
        return plistlib.load(fh)


def app_info(udid: str, bundle_id: str) -> dict:
    """Version facts in the report's keys: versionName is the marketing version, versionCode the build."""
    plist = info_plist(app_path(udid, bundle_id))
    return {
        "package": bundle_id,
        "name": plist.get("CFBundleDisplayName") or plist.get("CFBundleName", ""),
        "versionName": plist.get("CFBundleShortVersionString", ""),
        "versionCode": plist.get("CFBundleVersion", ""),
        "executable": plist.get("CFBundleExecutable", ""),
        "minimum_os": plist.get("MinimumOSVersion", ""),
    }


def bundle_of(app: Path) -> dict:
    """Facts of an .app folder before installing it."""
    plist = info_plist(app)
    return {"package": plist.get("CFBundleIdentifier", ""), "versionName": plist.get("CFBundleShortVersionString", ""),
            "versionCode": plist.get("CFBundleVersion", ""), "executable": plist.get("CFBundleExecutable", "")}


def install(udid: str, app: Path) -> None:
    run("install", udid, str(app), timeout=300)


def uninstall(udid: str, bundle_id: str) -> None:
    run("uninstall", udid, bundle_id)


# What Xcode's "Right-to-Left Pseudolanguage" passes to an app: mirrored layout, texts in their own language.
RTL_ARGUMENTS = ("-AppleTextDirection", "YES", "-NSForceRightToLeftWritingDirection", "YES")


def launch(udid: str, bundle_id: str) -> int | None:
    """Launch and return the pid ('com.example: 1234'); mirrored while `idt env --rtl on` is in force."""
    arguments = RTL_ARGUMENTS if restore.pending(udid).get("rtl") else ()
    out = run("launch", udid, bundle_id, *arguments).decode()
    match = re.search(r":\s*(\d+)", out)
    return int(match.group(1)) if match else None


def terminate(udid: str, bundle_id: str) -> bool:
    """False when the app wasn't running."""
    try:
        run("terminate", udid, bundle_id)
        return True
    except SimctlError:
        return False


def screenshot(udid: str) -> bytes:
    """Through simctl; slower than the runner's, but works without it."""
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "screen.png"
        run("io", udid, "screenshot", "--type=png", str(target), timeout=30)
        return target.read_bytes()


def spawn(udid: str, *args: str) -> str:
    return run("spawn", udid, *args).decode(errors="replace").strip()


def locale(udid: str) -> str:
    try:
        return spawn(udid, "defaults", "read", "-g", "AppleLocale")
    except SimctlError:
        return ""


def languages(udid: str) -> list[str]:
    """Preferred languages in order, e.g. ['en-US', 'uk-NL']; the first decides the keyboard's language."""
    try:
        return re.findall(r'"?([A-Za-z]{2,3}(?:-[A-Za-z0-9]+)*)"?,?\s*$', spawn(udid, "defaults", "read", "-g",
                                                                              "AppleLanguages"), flags=re.M)
    except SimctlError:
        return []


# What `simctl privacy` can change. Camera and notifications aren't among them: the system asks for those,
# so a fresh install (or `idt app reset --level clear-data`) is the way to see those prompts again.
PRIVACY_SERVICES = ("all", "calendar", "contacts-limited", "contacts", "location", "location-always", "photos-add",
                    "photos", "media-library", "microphone", "motion", "reminders", "siri")


def privacy(udid: str, action: str, service: str, bundle_id: str) -> None:
    """Grant, revoke or reset one privacy permission of an app on a simulator."""
    run("privacy", udid, action, service, bundle_id)


def url_schemes(plist: dict) -> list[str]:
    """Custom URL schemes from Info.plist (CFBundleURLTypes): the app opens `scheme:...` links."""
    return [f"{scheme}:" for kind in plist.get("CFBundleURLTypes", []) for scheme in kind.get("CFBundleURLSchemes", [])]


def associated_domains(app: Path) -> list[str]:
    """Universal Link domains from the app's signed entitlements (`codesign`, macOS only); [] when unknown."""
    codesign = shutil.which("codesign")
    if not codesign:
        return []
    proc = subprocess.run([codesign, "-d", "--entitlements", ":-", str(app)], capture_output=True)
    start = proc.stdout.find(b"<?xml")
    if proc.returncode != 0 or start < 0:
        return []
    entitlements = plistlib.loads(proc.stdout[start:])
    return [d.removeprefix("applinks:") for d in entitlements.get("com.apple.developer.associated-domains", [])
            if d.startswith("applinks:")]


def links(app: Path) -> list[str]:
    return [*url_schemes(info_plist(app)), *(f"https://{d}/... (Universal Link)" for d in associated_domains(app))]


def open_url(udid: str, url: str) -> None:
    run("openurl", udid, url)


CONTENT_SIZES = ("extra-small", "small", "medium", "large", "extra-large", "extra-extra-large",
                 "extra-extra-extra-large", "accessibility-medium", "accessibility-large",
                 "accessibility-extra-large", "accessibility-extra-extra-large",
                 "accessibility-extra-extra-extra-large")


def ui_get(udid: str, setting: str) -> str:
    """`appearance` (light/dark), `content_size` (text size) or `increase_contrast` of a simulator."""
    return run("ui", udid, setting).decode().strip()


def ui_set(udid: str, setting: str, value: str) -> None:
    run("ui", udid, setting, value)


UI_SETTINGS = ("appearance", "content_size", "increase_contrast")


def ui_restore(udid: str) -> dict[str, str | None]:
    """Put back appearance, text size and contrast changed by `idt env`; returns what was restored."""
    saved = restore.pending(udid)
    for setting, original in saved.items():
        if original and setting in UI_SETTINGS:
            ui_set(udid, setting, original)
    restore.forget(udid)
    return saved


def add_media(udid: str, file: Path) -> None:
    run("addmedia", udid, str(file), timeout=120)


def clipboard_get(udid: str) -> str:
    return run("pbpaste", udid).decode("utf-8", errors="replace")


def clipboard_set(udid: str, text: str) -> None:
    run("pbcopy", udid, input_=text.encode("utf-8"))


def set_location(udid: str, latitude: float, longitude: float) -> None:
    run("location", udid, "set", f"{latitude},{longitude}")


def clear_location(udid: str) -> None:
    run("location", udid, "clear")


# Face ID ("pearl") and Touch ID ("fingerTouch") simulator events; both are sent, the device has one of them.
_BIO = {"match": ("pearl.match", "fingerTouch.match"), "fail": ("pearl.nomatch", "fingerTouch.nomatch")}


def biometrics(udid: str, action: str) -> None:
    if action == "enroll":
        spawn(udid, "notifyutil", "-s", "com.apple.BiometricKit.enrollmentChanged", "1")
        spawn(udid, "notifyutil", "-p", "com.apple.BiometricKit.enrollmentChanged")
        return
    for event in _BIO[action]:
        spawn(udid, "notifyutil", "-p", f"com.apple.BiometricKit_Sim.{event}")
