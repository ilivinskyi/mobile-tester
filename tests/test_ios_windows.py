"""An app that doesn't fill the screen (an iPad window, Split View): its elements are where the window is."""

import io
import random

from PIL import Image

from mobiletester.core import annotate, screens, ui
from mobiletester.core.ui import Bounds
from mobiletester.ios import hierarchy, human


def _answer(**layout) -> dict:
    """Settings in a small window on a 13-inch iPad, as the runner sends it: counted from the window's own corner."""
    return {"tree": {"type": "Application", "frame": [0, 0, 402, 785], "children": [
        {"type": "Window", "frame": [0, 0, 402, 785], "children": [
            {"type": "StaticText", "label": "General", "frame": [170, 22, 62, 21]},
            {"type": "Button", "label": "About", "frame": [16, 334, 370, 52]},
            {"type": "Button", "label": "Half out", "frame": [16, 760, 370, 52]}]}]},
        "alerts": [{"type": "Alert", "label": "Allow?", "frame": [366, 500, 300, 200], "children": [
            {"type": "Button", "label": "Allow", "frame": [366, 640, 300, 50]}]}],
        "layout": {"screen": [1032, 1376], "windows": [[315, 238, 402, 785]], **layout}}


def test_elements_are_moved_to_where_the_window_is():
    snap, _ = hierarchy.parse(hierarchy.place(_answer()))
    assert snap.screen == Bounds(0, 0, 1032, 1376)
    assert snap.window == snap.app_area == Bounds(315, 238, 717, 1023)
    assert ui.find_by_text(snap, "About")[0].bounds == Bounds(331, 572, 701, 624)
    assert ui.find_by_text(snap, "Half out")[0].bounds.bottom == 1023  # cut off by the window, not by the screen
    assert ui.find_by_text(snap, "Allow")[0].bounds == Bounds(366, 640, 666, 690)  # alerts have screen points already


def test_the_title_is_looked_for_in_the_window():
    data = _answer()
    data.pop("alerts")
    snap, _ = hierarchy.parse(hierarchy.place(data))
    assert hierarchy.screen_title(snap) == "General"
    assert screens.title(snap.elements, snap.app_area.height, snap.app_area.top) == "General"


def test_an_app_that_fills_the_screen_is_left_alone():
    data = _answer()
    data.pop("layout")
    assert hierarchy.place(data) is data
    snap, _ = hierarchy.parse(data)
    assert snap.window is None and snap.app_area == snap.screen == Bounds(0, 0, 402, 785)


def test_a_scaled_window_scales_its_elements():
    data = hierarchy.place(_answer(windows=[[100, 200, 804, 1570]]))  # an iPhone app drawn at twice its size
    button = ui.find_by_text(hierarchy.parse(data)[0], "About")[0]
    assert button.bounds == Bounds(132, 868, 872, 972)


def test_windows_that_changed_between_the_two_looks():
    both = [[315, 238, 402, 785], [0, 0, 402, 785]]
    assert hierarchy.place(_answer(windows=both))["window"] == [315, 238, 402, 785]
    assert "window" not in hierarchy.place(_answer(windows=[]))


def test_inspect_shows_the_element_where_it_is():
    data = hierarchy.place(_answer())
    about = ui.find_by_text(hierarchy.parse(data)[0], "About")[0]
    assert hierarchy.raw_node(data, about)[0]["frame"] == [331, 572, 370, 52]


def test_back_swipe_stays_off_the_edge_that_resizes_the_window():
    class Dev:
        runner = None

        def facts(self):
            return {"screen": [1032, 1376]}

    driver = human.Driver(Dev(), rng=random.Random(1))
    swipes = []
    driver.swipe = lambda *points, **kw: swipes.append(points)
    window = Bounds(315, 238, 717, 1023)
    for keyboard_top in (None, 700, 1100):
        driver.back(keyboard_top, window)
    driver.back()
    for x1, y1, x2, _ in swipes[:3]:
        assert x1 == 315 + human.WINDOW_BACK_PT and x1 < x2 < 717 and 238 < y1 < 1023
    assert swipes[1][1] < 700
    assert swipes[3][0] == 1  # full screen: from the very edge, as before


def test_a_turned_screenshot_is_put_upright():
    picture = Image.new("RGB", (20, 40), "white")
    picture.putpixel((19, 0), (255, 0, 0))  # the top right of the upright screen: the top left once turned
    exif = Image.Exif()
    exif[0x0112] = 8
    turned, plain = io.BytesIO(), io.BytesIO()
    picture.save(turned, "PNG", exif=exif)
    picture.save(plain, "PNG")
    image = Image.open(io.BytesIO(annotate.upright(turned.getvalue())))
    assert image.size == (40, 20) and image.getpixel((0, 0)) == (255, 0, 0)
    assert image.getexif().get(0x0112, 1) == 1  # turned once, not again by the next reader
    assert annotate.upright(plain.getvalue()) == plain.getvalue()


def test_an_app_that_fills_an_open_folding_iphone_is_full_screen():
    # The app says it has the upright size; its window and the lit screen are turned.
    window = {"type": "Window", "frame": [0, 0, 951, 669], "children": [
        {"type": "Button", "label": "Right side", "frame": [753, 232, 76, 20]}]}
    data = {"tree": {"type": "Application", "frame": [0, 0, 669, 951], "children": [window]},
            "layout": {"screen": [951, 669], "windows": [[0, 0, 951, 669]]}}
    snap, _ = hierarchy.parse(hierarchy.place(data))
    assert (snap.screen.width, snap.screen.height) == (951, 669) and snap.window is None
    assert snap.elements[0].bounds.center == (791, 242)


def test_the_home_screen_of_a_folding_iphone_lists_only_alerts():
    alert = {"type": "Alert", "label": "Allow?", "frame": [330, 200, 290, 250], "children": [
        {"type": "Button", "label": "Allow", "frame": [350, 380, 250, 48]}]}
    data = {"unreadable": True, "alerts": [alert], "tree": {"type": "Application", "frame": [0, 0, 951, 669]}}
    snap, _ = hierarchy.parse(hierarchy.place(data))
    assert [e.label for e in snap.elements] == ["Allow?", "Allow"]
    assert (snap.screen.width, snap.screen.height) == (951, 669)
