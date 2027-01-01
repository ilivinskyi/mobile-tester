"""What a session leaves running or on disk, and who may stop it."""

import json
import plistlib
import subprocess
import sys
import time
from datetime import datetime, timedelta

import pytest
from PIL import Image

from mobiletester.core import cleanup, commands, inputs, proc, project, screen, session, state, ui
from mobiletester.ios import cli, hierarchy, runner

UDID = "SIM-1"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("MT_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("MT_CACHE", str(tmp_path / "cache"))
    return tmp_path


def _running(**extra):
    state.write_json(runner.runners_dir() / f"{UDID}.json", {"pid": 1, "port": 1, "token": "t", **extra})


def _session(folder, ended=False):
    now = datetime.now().astimezone().isoformat()
    data = {"started": now} | ({"ended": now} if ended else {})
    state.write_json(folder / "session.json", data)
    return folder


def test_a_runner_used_by_another_session_goes_on(home, monkeypatch):
    monkeypatch.setattr(runner.Runner, "call", lambda *a, **k: {})
    mine, theirs = _session(home / "mine"), _session(home / "theirs")
    _running(session=str(theirs))
    with pytest.raises(runner.InUse, match="theirs"):
        runner.Runner(UDID).stop(mine)
    _running(session=str(mine))
    assert runner.Runner(UDID).stop(mine) == "stopped"


def test_a_runner_of_an_ended_session_belongs_to_nobody(home):
    _running(session=str(_session(home / "old", ended=True)))
    assert runner.Runner(UDID).claimed_by() is None


def test_a_saved_pid_of_another_program_is_not_ours():
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert proc.runs(other.pid, "sleep(30)")
        assert not proc.runs(other.pid, "recordVideo")
    finally:
        other.kill()
        other.wait()


def test_the_runner_keeps_no_hidden_recording(tmp_path):
    testrun = tmp_path / "a.xctestrun"
    testrun.write_bytes(plistlib.dumps({"TestConfigurations": [{"TestTargets": [
        {"TestBundlePath": "x", "PreferredScreenCaptureFormat": "screenRecording"}]}], "__meta__": {"v": 2}}))
    runner.keep_no_recording(testrun)
    target = plistlib.loads(testrun.read_bytes())["TestConfigurations"][0]["TestTargets"][0]
    assert target["PreferredScreenCaptureFormat"] == "screenshots" and target["SystemAttachmentLifetime"] == "keepNever"


def test_cleanup_lists_first_removes_on_yes_and_keeps_what_is_needed_later(home, capsys):
    folder = state.device_dir(UDID)
    for name in ("latest.png", "runner.log", "restore.json", "guard_log.jsonl"):
        (folder / name).write_text("{}")
    cleanup.carry_out([cleanup.scratch(UDID)], [], yes=False, tool="idt")
    assert (folder / "latest.png").is_file() and "nothing was removed yet" in capsys.readouterr().out
    cleanup.carry_out([cleanup.scratch(UDID)], [], yes=True, tool="idt")
    assert sorted(p.name for p in folder.iterdir()) == ["guard_log.jsonl", "restore.json"]


def test_an_active_session_keeps_its_files_until_it_was_abandoned(home):
    run = session.start(UDID, home / "run", {})
    (state.device_dir(UDID) / "latest.png").write_text("x")
    assert cleanup.scratch(UDID) is None
    active = session.active(UDID)
    assert not cleanup.abandoned(active)
    assert cleanup.abandoned(active, now=time.time() + cleanup.ABANDONED_AFTER_S + 60)
    (run / "logs" / "actions.jsonl").write_text("{}\n")
    old = {**active, "started": (datetime.now().astimezone() - timedelta(days=1)).isoformat()}
    assert not cleanup.abandoned(old), "something was done just now"


def test_no_second_session_over_an_active_one(home):
    assert commands.start_problem(UDID, "idt") is None
    session.start(UDID, home / "run", {})
    assert "idt session end" in commands.start_problem(UDID, "idt")


def test_text_is_hidden_when_nobody_knows_which_field_had_the_focus(home):
    assert commands.typed_log(UDID, "hunter2", None, [])["text"] == inputs.HIDDEN
    field = ui.Element(0, "TextField", "", "", "", "Title", ui.Bounds(0, 0, 9, 9), "Title", editable=True, focused=True)
    assert commands.typed_log(UDID, "Trip plan", None, [field])["text"] == "Trip plan"
    token = "ghp_" + "a1B2" * 9
    assert commands.typed_log(UDID, f"use {token}", None, [field])["text"] == inputs.HIDDEN
    link = "https://example.com/a-long-path-to-item-12345"
    assert commands.typed_log(UDID, link, None, [field])["text"] == link


def test_the_app_profile_can_call_a_control_safe_and_the_report_says_so(home, monkeypatch):
    app = home / "project" / ".mobile-tester" / "apps" / "com.example.git"
    app.mkdir(parents=True)
    (app.parent.parent / "config.yaml").write_text("version: 1\n")
    (app / "profile.yaml").write_text('safe_controls: ["Send Changes"]\n')
    monkeypatch.chdir(home / "project")
    run = session.start(UDID, home / "run", {"package": "com.example.git"})

    def button(label):
        return ui.Element(0, "Button", "", label, "", "", ui.Bounds(0, 0, 9, 9), label, clickable=True,
                          risk="message")

    assert commands.profile_allows(UDID, button("Send changes"), "com.example.git")
    assert not commands.profile_allows(UDID, button("Send"), "com.example.git")
    assert not commands.profile_allows(UDID, button("Send Changes"), "com.other")
    assert "Send changes" in json.loads((run / "session.json").read_text())["grants"][0]
    assert project.safe_controls("com.example.git") == {"send changes"}


def test_a_scroll_stays_above_the_keyboard():
    keyboard = hierarchy.Keyboard(ui.Bounds(0, 500, 400, 800), [])
    assert cli._above_keyboard(ui.Bounds(0, 0, 400, 800), keyboard) == ui.Bounds(0, 0, 400, 500)
    assert cli._above_keyboard(ui.Bounds(0, 0, 400, 400), keyboard) == ui.Bounds(0, 0, 400, 400)
    with pytest.raises(commands.NotFound):
        cli._above_keyboard(ui.Bounds(0, 480, 400, 800), keyboard)


def test_a_late_reaction_is_still_a_change():
    def png(shade):
        import io
        out = io.BytesIO()
        Image.new("L", (100, 200), shade).save(out, "PNG")
        return out.getvalue()

    frames = iter([png(0)] * 4 + [png(200)] * 20)
    before = screen.signature(png(0))
    after, settled = screen.settle(before, lambda: next(frames), interval=0.01)
    assert settled and screen.differs(before, after)
    after, settled = screen.settle(before, lambda: png(0), patience=0.05, interval=0.01)
    assert settled and not screen.differs(before, after)
