"""Background evidence: screen recording, and on a simulator the app's unified log.

`simctl io recordVideo` (simulator) and `devicectl device capture screen-record` (device) write one file for
the whole session and finish it on SIGINT. simctl says "Recording started" once frames flow; that moment is the
video's wall-clock start, so clips can be cut by action-log times (core/clip.py). devicectl prints no such
line, so a device recording counts as started once it has run for DEVICE_START_S without an error. Not every
device offers recording through CoreDevice (an iPhone 15 Pro Max with iOS 27 doesn't): see
PhysicalDevice.can_record.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import time
from pathlib import Path

from ..core import state
from ..core.clip import build_timeline, duration
from ..core.proc import detached_kwargs, runs, terminate
from .simctl import xcrun


class CaptureError(Exception):
    pass


def _file(udid: str, name: str) -> Path:
    return state.device_dir(udid) / name


def _record_command(udid: str, out: Path, physical: bool, display: str | None = None) -> list[str]:
    if physical:
        return [xcrun(), "devicectl", "device", "capture", "screen-record", "--device", udid, "--destination",
                str(out), "--codec", "h264"]
    which = [f"--display={display}"] if display else []
    return [xcrun(), "simctl", "io", udid, "recordVideo", "--codec=h264", *which, "--force", str(out)]


DEVICE_START_S = 2.0


def recording_started(output: str, physical: bool = False, running_for: float = 0.0) -> bool:
    if physical:
        return running_for >= DEVICE_START_S and "ERROR" not in output
    return "Recording started" in output


def recording(running: dict) -> bool:
    return runs(running["pid"], running["out"])


def logging(running: dict) -> bool:
    return runs(running["pid"], "log stream")


def record_start(udid: str, out: Path, wait: float = 10.0, physical: bool = False,
                 display: str | None = None) -> int:
    rec_file = _file(udid, "recording.json")
    if (running := state.read_json(rec_file)) and recording(running):
        raise CaptureError(f"a recording is already running (pid {running['pid']}): `idt record stop` first")
    out = out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    log = _file(udid, "recording.log")
    with log.open("wb") as fh:
        proc = subprocess.Popen(_record_command(udid, out, physical, display), stdout=fh, stderr=subprocess.STDOUT,
                                **detached_kwargs())
    wall_start = None
    launched = time.monotonic()
    while time.monotonic() < launched + wait and proc.poll() is None:
        if recording_started(log.read_text(errors="replace"), physical, time.monotonic() - launched):
            # A device recording starts when devicectl connects, a moment before it is detected.
            wall_start = time.time() - (DEVICE_START_S if physical else 0)
            break
        time.sleep(0.05)
    if proc.poll() is not None:
        raise CaptureError(f"the recording exited: {log.read_text(errors='replace').strip()}")
    state.write_json(rec_file, {"pid": proc.pid, "out": str(out), "wall_start": wall_start or time.time()})
    return proc.pid


def record_stop(udid: str, discard: bool = False) -> Path | None:
    rec_file = _file(udid, "recording.json")
    running = state.read_json(rec_file)
    if not running:
        return None
    pid, out = running["pid"], Path(running["out"])
    if recording(running):
        # SIGINT makes the recorder write the file's index; without it the video can't be played.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pid, signal.SIGINT)
        deadline = time.monotonic() + 20
        while recording(running) and time.monotonic() < deadline:
            time.sleep(0.2)
        if recording(running):
            terminate(pid)
    rec_file.unlink(missing_ok=True)
    if discard:
        out.unlink(missing_ok=True)
        return None
    if not out.is_file():
        return None  # the recorder failed and wrote nothing
    timeline = build_timeline([(running["wall_start"], duration(out))])
    state.write_json(out.with_suffix(".timeline.json"), {"chunks": timeline})
    return out


def log_start(udid: str, process: str, out: Path) -> int:
    """Stream the app's unified log (its own messages, errors and faults) into `out`."""
    log_file = _file(udid, "applog.json")
    if (running := state.read_json(log_file)) and logging(running):
        terminate(running["pid"])
    out = out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("ab") as fh:
        proc = subprocess.Popen(
            [xcrun(), "simctl", "spawn", udid, "log", "stream", "--style", "compact", "--level", "info",
             "--predicate", f'process == "{process}"'],
            stdout=fh, stderr=subprocess.STDOUT, **detached_kwargs())
    state.write_json(log_file, {"pid": proc.pid, "out": str(out), "process": process})
    return proc.pid


def log_stop(udid: str) -> Path | None:
    log_file = _file(udid, "applog.json")
    running = state.read_json(log_file)
    if not running:
        return None
    if logging(running):
        terminate(running["pid"])
    log_file.unlink(missing_ok=True)
    return Path(running["out"])
