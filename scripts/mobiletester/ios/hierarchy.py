"""Turning the runner's XCUITest snapshot (JSON) into the shared screen model.

Coordinates are screen points, the unit XCUITest taps in. Tree order is paint order: later siblings are
drawn on top, so the path of child positions is the element's paint-order key, as on Android.
The on-screen keyboard lives in its own windows; it is kept out of the element list and returned as an
area that taps must avoid, plus the keys typing needs. A third-party keyboard (Grammarly, Gboard, ...) runs in
its own process: its window has Key elements but no Keyboard, and its frames start again at (0, 0) inside the
view that hosts it, so they are moved back onto the screen (to_screen).
An app in a window of its own (iPad windows, Split View, an iPhone app on an iPad) is counted from its own corner
too: `place` moves it to where the window is.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..core.ui import MIN_VISIBLE_PX, Bounds, Element, Snapshot, risk, truncate

TAPPABLE = {
    "Button", "Cell", "Link", "Key", "Tab", "MenuItem", "CheckBox", "RadioButton", "PopUpButton", "MenuButton",
    "ToolbarButton", "Icon", "Switch", "Toggle", "Stepper", "PageIndicator", "Slider", "PickerWheel",
    "SegmentedControl",
}
EDITABLE = {"TextField", "SecureTextField", "TextView", "SearchField"}
SCROLLABLE = {"ScrollView", "Table", "CollectionView"}
CHECKABLE = {"Switch", "Toggle", "CheckBox"}
# Plain content worth listing when it has a label; containers (Other, Window, Toolbar...) only as leaves.
TEXTUAL = {"StaticText", "Image", "Alert"}
# The status bar's height on notched and Dynamic Island iPhones; titles start below it.
STATUS_BAR_PT = 54
# Navigation bars, tab bars and toolbars are drawn above the scroll view that extends under them.
BARS = {"NavigationBar", "TabBar", "Toolbar"}
ON_TOP = 1_000_000
_KEYBOARD_MARKERS = {"inputView", "SystemInputAssistantView"}


@dataclass(frozen=True)
class Key:
    """A key of the on-screen keyboard: what it types or does, and where it is."""

    label: str
    identifier: str
    bounds: Bounds


@dataclass
class Keyboard:
    area: Bounds
    keys: list[Key]
    third_party: bool = False


def _bounds(frame: list[float] | None) -> Bounds:
    if not frame:
        return Bounds(0, 0, 0, 0)
    x, y, w, h = frame
    return Bounds(round(x), round(y), round(x + w), round(y + h))


def _children(node: dict) -> list[dict]:
    return node.get("children", [])


def _walk(node: dict):
    yield node
    for child in _children(node):
        yield from _walk(child)


def _is_keyboard_window(window: dict) -> bool:
    return any(n.get("type") in ("Keyboard", "Key") or n.get("identifier") in _KEYBOARD_MARKERS
               for n in _walk(window))


def _remote_root(parent: list[float], child: list[float]) -> bool:
    """A child at (0, 0) with its off-origin parent's size: the start of another process's coordinates."""
    same_size = abs(parent[2] - child[2]) < 1 and abs(parent[3] - child[3]) < 1
    return parent[:2] != [0, 0] and child[:2] == [0, 0] and same_size


def to_screen(node: dict, offset: tuple[float, float] = (0, 0)) -> dict:
    """A copy of the subtree with every frame in screen points."""
    frame = node.get("frame")
    out = dict(node)
    if frame:
        out["frame"] = [frame[0] + offset[0], frame[1] + offset[1], *frame[2:]]
    children = []
    for child in _children(node):
        child_offset = offset
        if frame and child.get("frame") and _remote_root(out["frame"], child["frame"]):
            child_offset = (out["frame"][0], out["frame"][1])
        children.append(to_screen(child, child_offset))
    if children:
        out["children"] = children
    return out


def _moved(node: dict, start: list[float], onto: list[float]) -> dict:
    """A copy of the subtree with its frames moved (and scaled) from the window `start` to where it is, `onto`."""
    sx, sy = (onto[2] / start[2] if start[2] else 1, onto[3] / start[3] if start[3] else 1)
    out = dict(node)
    if f := node.get("frame"):
        out["frame"] = [onto[0] + (f[0] - start[0]) * sx, onto[1] + (f[1] - start[1]) * sy, f[2] * sx, f[3] * sy]
    if _children(node):
        out["children"] = [_moved(c, start, onto) for c in _children(node)]
    return out


def place(data: dict) -> dict:
    """The runner's answer with every frame in points of the screen.

    Only an app that doesn't fill the screen comes with a `layout`: the screen's size and where each of the app's
    windows is, in the order of the tree. The result has `screen` and `window` (the app's main window) instead.
    """
    layout = data.get("layout")
    if not layout:
        return data
    root, live = data["tree"], layout["windows"]
    windows = _children(root)
    if not live or not windows:
        return {k: v for k, v in data.items() if k != "layout"}
    if len(live) != len(windows):  # a window came or went between the two looks
        live = [live[0]] * len(windows)
    placed = [_moved(w, w.get("frame") or onto, onto) for w, onto in zip(windows, live, strict=True)]
    main = next((w["frame"] for w in placed if not _is_keyboard_window(w)), placed[0]["frame"])
    return {**{k: v for k, v in data.items() if k != "layout"}, "tree": {**root, "frame": main, "children": placed},
            "screen": [0, 0, *layout["screen"]], "window": main}


def _is_interactive(node: dict) -> bool:
    t = node.get("type", "")
    return t in TAPPABLE or t in EDITABLE or t in SCROLLABLE


def _own_label(node: dict) -> str:
    """What a person sees or a screen reader says. Text fields go by their label or placeholder, never by what was
    typed into them (it may be a credential)."""
    if node.get("type") in EDITABLE:
        return node.get("label") or node.get("placeholder", "")
    return node.get("label") or (node.get("value", "") if node.get("type") == "StaticText" else "")


def _descendant_label(node: dict, limit: int = 3) -> str:
    """Cells and buttons often carry no label while their texts are child StaticTexts."""
    found: list[str] = []

    def collect(parent: dict) -> None:
        for child in _children(parent):
            if len(found) >= limit or _is_interactive(child):
                continue
            label = _own_label(child)
            if label and label not in found and child.get("type") in TEXTUAL:
                found.append(label)
            collect(child)

    collect(node)
    return " | ".join(found)


def _noise(node: dict) -> bool:
    # Scroll indicators carry an accessibility label ("Vertical scroll bar, 1 page") but are not content.
    return "scroll bar" in node.get("label", "").casefold()


def _same_control(a: Element, b: Element) -> bool:
    """iPadOS wraps each tab of the tab bar in a button just like it, at the same place: one control for a person."""
    return (a.cls, a.label, a.resource_id, a.bounds) == (b.cls, b.label, b.resource_id, b.bounds)


def _holds_control(node: dict) -> bool:
    return any(_is_interactive(n) for c in _children(node) for n in _walk(c))


def _under_bars(elements: list[Element], bars: list[tuple[Bounds, list[int]]]) -> None:
    """Mark what scrolls under a navigation bar, tab bar or toolbar: not inside the bar, but behind it."""
    for el in elements:
        el.under_bar = ON_TOP not in el.z and any(b.clip(el.bounds).area > 0 and el.z[:len(z)] != z for b, z in bars)


def parse(data: dict, bundle_id: str = "") -> tuple[Snapshot, Keyboard | None]:
    """`data` is the runner's /tree answer, placed: {"tree": app snapshot, "alerts": [SpringBoard alerts]}, and for an
    app that doesn't fill the screen also `screen` and `window`."""
    root = data["tree"]
    screen = _bounds(data.get("screen") or root.get("frame"))
    window_area = _bounds(data["window"]).clip(screen) if data.get("window") else None
    if window_area == screen:
        window_area = None
    app_height = (window_area or screen).height
    # What an app's window doesn't show is not on the screen either, whatever is next to it.
    visible = [_bounds(w.get("frame")).clip(screen) if window_area else screen for w in _children(root)]
    elements: list[Element] = []
    keyboard_areas: list[Bounds] = []
    keys: list[Key] = []
    third_party = False
    bars: list[tuple[Bounds, list[int]]] = []

    def visit(node: dict, depth: int, inside_interactive: bool, z: list[int], outer: Element | None = None) -> None:
        t = node.get("type", "")
        bounds = _bounds(node.get("frame")).clip(visible[z[1]] if z[0] == 0 else screen)
        interactive = _is_interactive(node)
        own = _own_label(node)
        tappable = bounds.width >= MIN_VISIBLE_PX and bounds.height >= MIN_VISIBLE_PX
        leaf = not _children(node)
        textual = t in TEXTUAL or (leaf and t == "Other")
        keep = not _noise(node) and (
            (interactive and tappable)
            or (not interactive and textual and own and bounds.area > 0 and not inside_interactive)
        )
        if keep:
            label = own or (_descendant_label(node) if interactive and t not in SCROLLABLE else "")
            value = node.get("value", "")
            el = Element(
                index=len(elements),
                cls=t,
                text=value if t in EDITABLE else "",
                desc=node.get("label", ""),
                resource_id=node.get("identifier", ""),
                hint=node.get("placeholder", ""),
                bounds=bounds,
                label=truncate(label),
                clickable=t in TAPPABLE,
                checkable=t in CHECKABLE,
                checked=t in CHECKABLE and value in ("1", "true", "on"),
                scrollable=t in SCROLLABLE,
                editable=t in EDITABLE,
                focused=bool(node.get("focused", False)),
                enabled=node.get("enabled", True),
                password=t == "SecureTextField",
                selected=node.get("selected", False),
                depth=depth,
                z=z,
            )
            if el.interactive:
                el.risk = risk(own, el.label, el.resource_id)
            # A list row without a text of its own says nothing that the button inside it doesn't.
            empty_row = t == "Cell" and not label and _holds_control(node)
            if not empty_row and not (outer and _same_control(outer, el)):
                elements.append(el)
                outer = el if el.interactive else outer
        swallows = interactive and t not in SCROLLABLE
        if t in BARS and bounds.height <= 0.3 * app_height:  # SwiftUI's Toolbar can be a container of the whole page
            bars.append((bounds, z))
        if t in BARS and len(z) > 2:
            # Bars float above the content scrolling under them, whatever their place in the tree.
            z = [*z[:2], ON_TOP, *z[2:]]
        for position, child in enumerate(_children(node)):
            visit(child, depth + 1, inside_interactive or swallows, [*z, position], outer)

    for position, window in enumerate(_children(root)):
        if _is_keyboard_window(window):
            window = to_screen(window)
            if any(n.get("type") == "Keyboard" or n.get("identifier") in _KEYBOARD_MARKERS for n in _walk(window)):
                keyboard_areas.extend(_bounds(n.get("frame")).clip(screen) for n in _walk(window)
                                      if n.get("type") == "Keyboard" or n.get("identifier") in _KEYBOARD_MARKERS)
                for n in _walk(window):
                    if n.get("type") == "Keyboard":
                        keys.extend(_keys(n, screen))
            else:
                # A third-party keyboard: its area is everything in the window short of the full screen.
                third_party = True
                keyboard_areas.extend(b for n in _walk(window)
                                      if (b := _bounds(n.get("frame")).clip(screen)).area and b != screen)
                keys.extend(_keys(window, screen, only=("Key",)))
            continue
        visit(window, 1, False, [0, position])
    # System alerts (SpringBoard) are drawn above the app.
    for position, alert in enumerate(data.get("alerts", [])):
        visit(alert, 1, False, [1, position])

    _under_bars(elements, bars)
    keyboard = None
    if keyboard_areas:
        area = keyboard_areas[0]
        for b in keyboard_areas[1:]:
            area = Bounds(min(area.left, b.left), min(area.top, b.top), max(area.right, b.right),
                          max(area.bottom, b.bottom))
        keyboard = Keyboard(area=area, keys=keys, third_party=third_party)
    return (Snapshot(screen=screen, rotation=0, package=bundle_id, elements=elements, paint_order_known=False,
                     window=window_area), keyboard)


def _keys(keyboard: dict, screen: Bounds, only: tuple[str, ...] = ("Key", "Button")) -> list[Key]:
    out = []
    for n in _walk(keyboard):
        if n.get("type") not in only:
            continue
        b = _bounds(n.get("frame")).clip(screen)
        if b.area > 0:
            out.append(Key(label=n.get("label", ""), identifier=n.get("identifier", ""), bounds=b))
    return out


def screen_title(snapshot: Snapshot) -> str:
    """A stand-in for Android's Activity name in screen fingerprints: the topmost static title, if any.

    The status bar (clock, carrier) is above STATUS_BAR_PT and changes on its own, so it never counts.
    """
    area = snapshot.app_area
    top = max(area.top, STATUS_BAR_PT)
    texts = [e for e in snapshot.elements if e.cls == "StaticText"
             and top <= e.bounds.top < area.top + area.height * 0.2]
    return min(texts, key=lambda e: e.bounds.top).label if texts else ""


def raw_node(data: dict, el: Element) -> tuple[dict, dict | None, list[dict]]:
    """The element's own node in the runner's tree, its parent and its children: the proof `idt inspect` prints.

    `el.z` starts with 0 for the app's windows or 1 for system alerts, then the child position per level
    (ON_TOP marks bars drawn above the content and is not a position).
    """
    path = [p for p in el.z[1:] if p != ON_TOP]
    siblings = _children(data["tree"]) if el.z[0] == 0 else data.get("alerts", [])
    parent, node = None, None
    for position in path:
        parent, node = node, siblings[position]
        siblings = _children(node)

    def flat(n: dict) -> dict:
        return {k: v for k, v in n.items() if k != "children"}

    return flat(node), flat(parent) if parent is not None else None, [flat(c) for c in _children(node)]
