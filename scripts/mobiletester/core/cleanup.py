"""What test sessions leave behind on this computer, listed first and removed only when asked (`cleanup --yes`).

Reports are evidence and are never removed here. What an active session uses is left alone.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import session, state

# The last look at a device, which the next observe writes again. Not here: restore.json (settings still to put
# back), guard_log.jsonl (approvals), installs.json, app.json and last_session.json (used after a session).
SCRATCH = ("latest.json", "latest.png", "latest_preview.jpg", "latest_tree.json", "latest.xml", "runner.json",
           "runner.log", "recording.log", "facts.json", "crash_watch.json")
# A session without any action for this long was abandoned: its agent crashed or the user walked away.
ABANDONED_AFTER_S = 2 * 3600


@dataclass
class Leftover:
    what: str
    remove: Callable[[], object]


def size(path: Path) -> int:
    files = [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file()] if path.is_dir() else []
    return sum(f.stat().st_size for f in files)


def megabytes(count: int) -> str:
    return f"{count / 1_000_000:.1f} MB"


def last_action(run: Path, started: str) -> float:
    log = run / "logs" / "actions.jsonl"
    begun = datetime.fromisoformat(started).timestamp()
    return max(begun, log.stat().st_mtime) if log.is_file() else begun


def abandoned(active: dict, now: float | None = None) -> bool:
    return (now or time.time()) - last_action(Path(active["run_dir"]), active["started"]) > ABANDONED_AFTER_S


def devices() -> list[str]:
    """The devices this project has state for."""
    home = state.home()
    return sorted(p.name for p in home.iterdir() if p.is_dir()) if home.is_dir() else []


def scratch(serial: str) -> Leftover | None:
    """The scratch files of a device without an active session."""
    if session.active(serial):
        return None
    files = [f for name in SCRATCH if (f := state.home() / serial / name).is_file()]
    if not files:
        return None
    total = megabytes(sum(size(f) for f in files))
    return Leftover(f"{len(files)} files of the last session on {serial} in {state.home() / serial} ({total})",
                    lambda: [f.unlink(missing_ok=True) for f in files])


def carry_out(found: list[Leftover], notes: list[str], yes: bool, tool: str) -> None:
    for note in notes:
        print(f"kept: {note}")
    if not found:
        print("nothing to clean up")
    for item in found:
        if yes:
            item.remove()
        print(f"{'removed' if yes else 'would remove'}: {item.what}")
    if found and not yes:
        print(f"nothing was removed yet: `{tool} cleanup --yes` does it")
