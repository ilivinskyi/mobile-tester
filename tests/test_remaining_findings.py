"""Typed text stays out of logs, a runner in use stays with its session, and `session end` always finishes."""

import argparse
import json
import random
import types
from datetime import datetime, timedelta

import pytest

from mobiletester.android import cli as adt
from mobiletester.android import hierarchy as android
from mobiletester.core import commands, diff, guard, inputs, report_html, session, state, ui
from mobiletester.ios import cli as idt
from mobiletester.ios import human, runner

UDID = "SIM-1"
TOKEN = "madeup1234567890ABCDEFtoken99"  # made up, shaped like a key


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("MT_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("MT_CACHE", str(tmp_path / "cache"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _field(text, label="Server address", hint="", **extra):
    return ui.Element(3, "TextField", text, "", "", hint, ui.Bounds(0, 0, 300, 40), label, editable=True, **extra)


def _android_field(text, hint="", rid="com.example:id/server"):
    xml = (f'<hierarchy rotation="0"><node class="android.widget.FrameLayout" bounds="[0,0][1080,2400]" '
           f'package="com.example"><node class="android.widget.EditText" text="{text}" hint="{hint}" '
           f'resource-id="{rid}" clickable="true" enabled="true" bounds="[0,200][1080,320]" package="com.example"/>'
           '</node></hierarchy>')
    return next(e for e in android.parse(xml).elements if e.editable)


# --- typed text ------------------------------------------------------------------------------

@pytest.mark.parametrize("field", [_field(TOKEN), _field("Trip plan"), _android_field(TOKEN),
                                   _android_field("Trip plan", hint="Title")])
def test_a_description_for_the_log_never_says_what_a_field_holds(field):
    assert field.text not in field.describe() and field.text not in field.describe(bounds=True)


def test_a_described_field_keeps_its_name():
    assert _field(TOKEN).describe() == '[3] TextField "Server address" [edit]'
    assert '"Title"' in _android_field("Trip plan", hint="Title").describe()


def test_a_tap_on_a_filled_field_logs_no_value(monkeypatch):
    snap = ui.Snapshot(ui.Bounds(0, 0, 400, 800), 0, "x", [_field(TOKEN)], paint_order_known=False)
    monkeypatch.setattr(idt.device, "last_snapshot", lambda udid: (snap, None, {}))
    args = argparse.Namespace(index=3, text=None, id=None, xy=None, scroll=0, fast=True)
    *_, target = idt._resolve_target(types.SimpleNamespace(udid=UDID), args, None)
    assert "Server address" in target and TOKEN not in target


def test_the_name_of_a_filled_android_field_is_not_its_text():
    entry = inputs.log_fields("more", _android_field(TOKEN), set())
    assert TOKEN not in json.dumps(entry) and entry["field"] == "server"


@pytest.mark.parametrize("field", [_field, _android_field])
def test_the_listing_shows_typed_text_but_no_token_and_no_secret(field):
    def listed(text, secrets=frozenset()):
        return "\n".join(ui.listing([field(text)], secrets=secrets))

    assert "Trip plan" in listed("Trip plan")
    assert TOKEN not in listed(TOKEN) and guard.HIDDEN in listed(TOKEN)
    assert "tester01" not in listed("tester01", {"tester01"})
    assert "Trip plan" not in listed("Trip plan", {"*"})  # a secrets file that can't be read hides everything


@pytest.mark.parametrize("key", ["value", "text"])
def test_inspect_hides_what_the_listing_hides(key):
    def inspected(text, secrets=frozenset()):
        node = {"type": "TextField", key: text}
        return "\n".join(ui.inspect_lines(_field(text), node, {"type": "Cell", "label": text}, [node], secrets=secrets))

    assert "Trip plan" in inspected("Trip plan")
    assert TOKEN not in inspected(TOKEN) and guard.HIDDEN in inspected(TOKEN)
    assert "tester01" not in inspected("tester01", {"tester01"})


# --- safe labels -----------------------------------------------------------------------------

def test_a_safe_label_does_not_cover_a_risky_one_beside_it(home, monkeypatch):
    monkeypatch.setattr(commands.project, "safe_controls", lambda package: {"send changes"})

    def row(label):
        return ui.Element(0, "Cell", "", "", "", "", ui.Bounds(0, 0, 9, 9), label, clickable=True, risk="message")

    assert commands.profile_allows(UDID, row("Send Changes"), "x")
    assert commands.profile_allows(UDID, row("Send Changes | 3 files"), "x")
    assert not commands.profile_allows(UDID, row("Send Changes | Delete account"), "x")


def test_a_harmless_safe_label_does_not_excuse_a_risky_id(home, monkeypatch):
    monkeypatch.setattr(commands.project, "safe_controls", lambda package: {"3 files"})
    row = ui.Element(0, "Cell", "", "", "", "", ui.Bounds(0, 0, 9, 9), "Send | 3 files", clickable=True, risk="message")
    assert not commands.profile_allows(UDID, row, "x")


# --- the runner and the end of a session -----------------------------------------------------

def _run(folder, hours_ago=0):
    started = datetime.now().astimezone() - timedelta(hours=hours_ago)
    state.write_json(folder / "session.json", {"started": started.isoformat()})
    return folder


def _running(run=None):
    state.write_json(runner.runners_dir() / f"{UDID}.json",
                     {"pid": 999999, "port": 1, "token": "t", "session": str(run) if run else None})


def test_a_second_project_cannot_take_over_a_runner_in_use(home):
    mine, theirs = _run(home / "mine"), _run(home / "theirs")
    _running(theirs)
    with pytest.raises(runner.InUse, match="theirs"):
        runner.Runner(UDID).claim(mine)
    assert runner.Runner(UDID).claimed_by() == theirs
    runner.Runner(UDID).claim(theirs)  # its own session may claim it again


def test_a_session_that_crashed_long_ago_does_not_hold_the_runner(home):
    mine, crashed = _run(home / "mine"), _run(home / "crashed", hours_ago=5)
    _running(crashed)
    runner.Runner(UDID).refuse_if_used()
    runner.Runner(UDID).claim(mine)
    assert runner.Runner(UDID).claimed_by() == mine


def test_a_session_does_not_start_on_a_runner_in_use(home, monkeypatch):
    theirs = _run(home / "theirs")
    _running(theirs)
    monkeypatch.setattr(idt, "_ready", lambda dev: pytest.fail("touched the simulator"))
    dev = types.SimpleNamespace(udid=UDID, physical=False, runner=runner.Runner(UDID))
    with pytest.raises(runner.InUse, match="theirs"):
        idt.cmd_session(argparse.Namespace(session_cmd="start"), dev)
    assert session.active(UDID) is None


def test_a_continued_run_counts_as_active_again(home):
    run = session.start(UDID, home / "run", {})
    session.end(UDID)
    data = state.read_json(run / "session.json")
    state.write_json(run / "session.json", {**data, "started": "2026-12-01T10:00:00+01:00"})  # begun weeks ago
    session.start(UDID, run, {})
    _running()
    runner.Runner(UDID).claim(run)
    assert runner.Runner(UDID).claimed_by() == run


@pytest.mark.parametrize("broken", ["record_stop", "log_stop", "ui_restore", "rotate", "end"])
def test_session_end_finishes_whatever_fails(home, monkeypatch, capsys, broken):
    run = session.start(UDID, home / "run", {})
    done = []

    def step(name, answer=None):
        def do(*args, **kwargs):
            if name == broken:
                raise OSError(28, "No space left on device")
            done.append(name)
            return answer
        return do

    monkeypatch.setattr(idt.capture, "record_stop", step("record_stop"))
    monkeypatch.setattr(idt.capture, "log_stop", step("log_stop"))
    monkeypatch.setattr(idt.simctl, "ui_restore", step("ui_restore", {}))
    monkeypatch.setattr(idt.restore, "pending", lambda udid: {"orientation": "portrait"})
    if broken == "end":
        monkeypatch.setattr(idt.session, "end", step("end"))
    fake = types.SimpleNamespace(alive=lambda: True, rotate=step("rotate"), stop=step("stop", "stopped"))
    args = argparse.Namespace(session_cmd="end", discard_video=False, keep_runner=False, no_report=True)
    idt.cmd_session(args, types.SimpleNamespace(udid=UDID, physical=False, runner=fake))
    assert set(done) == {"record_stop", "log_stop", "ui_restore", "rotate", "stop"} - {broken}
    out = capsys.readouterr().out
    assert "No space left" in out and "runner: stopped" in out
    if broken == "end":
        assert "session ended" not in out and session.active(UDID), "it can be ended again"
    else:
        assert session.active(UDID) is None and json.loads((run / "session.json").read_text())["ended"]


def test_the_simulator_runner_is_built_without_choosing_a_simulator(monkeypatch, capsys):
    monkeypatch.delenv("IDT_UDID", raising=False)
    monkeypatch.setattr(idt.runner, "xctestrun", lambda: "MTRunner.xctestrun")
    monkeypatch.setattr(idt, "_device", lambda args: pytest.fail("several simulators are booted: which one?"))
    assert idt.cmd_runner(argparse.Namespace(runner_cmd="build", udid=None, team=None)) == 0
    assert "MTRunner.xctestrun" in capsys.readouterr().out


# --- rotating and password fields ------------------------------------------------------------

def test_a_turned_simulator_is_turned_back_later(home, monkeypatch, capsys):
    turned, sizes = [], []
    driver = types.SimpleNamespace(rotate=lambda to: turned.append(to) or human.Outcome(changed=True))
    dev = types.SimpleNamespace(udid=UDID, physical=False, remember_screen=lambda w, h: sizes.append((w, h)))
    snap = ui.Snapshot(ui.Bounds(0, 0, 874, 402), 0, "x", [])
    monkeypatch.setattr(idt, "_ready", lambda d: d)
    monkeypatch.setattr(idt, "_driver", lambda d, args: driver)
    monkeypatch.setattr(idt, "_after", lambda *args: None)
    monkeypatch.setattr(idt.device, "read_screen", lambda d: (snap, None))
    assert idt.cmd_rotate(argparse.Namespace(to="landscape"), dev) == 0
    assert turned == ["landscape-left"] and sizes == [(874, 402)]
    assert idt.restore.pending(UDID)["orientation"] == "portrait"


@pytest.mark.parametrize("secure, submit, verified", [(True, False, False), (True, True, True), (False, False, True)])
def test_a_password_field_gives_no_verdict_on_changes(secure, submit, verified):
    driver, seen = human.Driver.__new__(human.Driver), {}
    driver._perform = lambda action, do, verify=True, **details: seen.update(verify=verify)
    driver.type_text("hunter2", submit=submit, secure=secure)
    assert seen["verify"] is verified


# --- gestures and the keyboard ---------------------------------------------------------------

def test_android_search_scrolls_above_the_keyboard(monkeypatch):
    rows = ui.Element(0, "List", "", "", "", "", ui.Bounds(0, 100, 1080, 2300), "", scrollable=True)
    monkeypatch.setattr(adt, "_fresh_snapshot", lambda adb: ui.Snapshot(ui.Bounds(0, 0, 1080, 2400), 0, "x", [rows]))
    monkeypatch.setattr(adt.device, "keyboard_bounds", lambda adb: ui.Bounds(0, 1500, 1080, 2400))
    areas = []
    driver = types.SimpleNamespace(scroll=lambda direction, area: areas.append(area))
    with pytest.raises(commands.NotFound):
        adt._search(None, argparse.Namespace(text="Oats", id=None, scroll=1), driver)
    assert [a.bottom for a in areas] == [1500]


@pytest.mark.parametrize("size, keyboard_top", [((402, 874), 546), ((1210, 834), 400), ((402, 874), None)])
def test_the_back_swipe_starts_above_the_keyboard(size, keyboard_top):
    driver = human.Driver.__new__(human.Driver)
    driver.rng, heights = random.Random(1), []
    driver._display = lambda: size
    driver.swipe = lambda x1, y1, x2, y2, **kwargs: heights.extend((y1, y2))
    for _ in range(500):
        driver.back(keyboard_top)
    assert max(heights) < (keyboard_top or 0.7 * size[1]) and min(heights) > 0.1 * size[1]


# --- fixed findings --------------------------------------------------------------------------

def _findings(folder, *items):
    folder.mkdir()
    (folder / "session.json").write_text("{}")
    (folder / "findings.json").write_text(json.dumps({"findings": list(items)}))
    return folder


def _bug(status, fid="B1", issue="K-1", title="Crash on Help"):
    return {"id": fid, "type": "bug", "severity": "Major", "title": title, "status": status, "known_issue": issue}


def test_comparing_runs_says_fixed_not_still_seen(tmp_path):
    before, after = _findings(tmp_path / "a", _bug("Confirmed")), _findings(tmp_path / "b", _bug("Fixed"))
    out = "\n".join(diff.compare(before, after))
    assert "still seen" not in out and "not in B" not in out
    assert "fixed in B: [B1] Crash on Help" in out and "1 in A, 0 in B" in out
    back = "\n".join(diff.compare(after, before))  # fixed in the first run, there again in the second
    assert "new in B: [B1] Major: Crash on Help" in back


def test_the_report_counts_fixed_findings_apart():
    found = [_bug("Confirmed"), _bug("Fixed", "B2", "K-2", "Basket total wrong")]
    lead = report_html._lead({}, found, 0, 0)
    assert "1 bug, 0 accessibility issues" in lead and "1 fixed" in lead
    assert ">Fixed<span" in report_html.render_index({}, found)
    assert [(key, [f["id"] for f in items]) for key, _, items in report_html.groups(found)] == [
        ("Major", ["B1"]), ("fixed", ["B2"])]
    assert [f["id"] for f in report_html.page_order(found)] == ["B1", "B2"]
