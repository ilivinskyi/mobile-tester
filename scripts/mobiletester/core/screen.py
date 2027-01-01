"""Screen change detection from plain screenshots (no accessibility involved).

Used to wait until the UI has settled instead of sleeping a fixed time, and to notice taps that
did nothing visible (swallowed by an overlay, landed on dead space, stale coordinates).
"""

from __future__ import annotations

import io
import time
from collections.abc import Callable

from PIL import Image, ImageChops

# Half the resolution of a typical phone: a changed digit in a quantity stepper still covers
# dozens of pixels, while comparing stays fast.
SIGNATURE_SIZE = (540, 1200)
# Per-pixel grey-level change that counts as "different" (ignores compression noise).
_PIXEL_DELTA = 24
# Fewer changed pixels than this is noise, not a change.
_MIN_CHANGED = 12
# The status bar (clock, notification icons) changes on its own.
_STATUS_BAR = 0.05


def signature(png: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(png)).convert("L")
    return image.resize(SIGNATURE_SIZE, Image.BILINEAR)


def differs(a: Image.Image, b: Image.Image) -> bool:
    """Whether two signatures show a real change: ignores the status bar, noise and a blinking cursor."""
    top = round(a.height * _STATUS_BAR)
    a, b = a.crop((0, top, a.width, a.height)), b.crop((0, top, b.width, b.height))
    mask = ImageChops.difference(a, b).point(lambda v: 255 if v > _PIXEL_DELTA else 0)
    if mask.histogram()[255] < _MIN_CHANGED:
        return False
    left, upper, right, lower = mask.getbbox()
    width, height = right - left, lower - upper
    # A text cursor is a thin vertical bar; anything wider is content.
    return not (width <= 3 and height >= 3 * width)


def wait_stable(grab: Callable[[], bytes], timeout: float = 5.0,
                interval: float = 0.25) -> tuple[Image.Image, bool]:
    """Poll until three screenshots in a row match: a screen can rest for a moment between the highlight of a
    button and the animation it starts. Returns the last signature and whether it settled.

    `grab` returns a PNG of the screen, from whatever the platform offers.
    Spinners and video never settle; the caller gets the last frame after the timeout.
    """
    deadline = time.monotonic() + timeout
    previous, same = signature(grab()), 0
    while time.monotonic() < deadline:
        time.sleep(interval)
        current = signature(grab())
        same = 0 if differs(previous, current) else same + 1
        if same == 2:
            return current, True
        previous = current
    return previous, False


def settle(before: Image.Image, grab: Callable[[], bytes], patience: float = 1.5,
           interval: float = 0.25) -> tuple[Image.Image, bool]:
    """The screen after an action, once it is still. An action that seems to have done nothing gets `patience`
    seconds more: a busy app starts to react late, and "no visible change" must not be said too early."""
    after, settled = wait_stable(grab, interval=interval)
    deadline = time.monotonic() + patience
    while settled and not differs(before, after) and time.monotonic() < deadline:
        time.sleep(interval)
        after = signature(grab())
        if differs(before, after):
            return wait_stable(grab, interval=interval)
    return after, settled
