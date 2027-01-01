"""What adt may do to a phone, what it writes down, and how it leaves the phone: with a stand-in for adb."""

import json
import time
from types import SimpleNamespace

import pytest

from mobiletester.android import capture, cli, device, env, extras, keyboard
from mobiletester.android.adb import _DEVICE_GONE, AdbError
from mobiletester.core import commands, inputs, session, state

SERIAL = "PHONE"


class Phone:
    serial = SERIAL

    def __init__(self, answers=None):
        self.answers, self.calls = answers or {}, []

    def shell(self, *args, **kwargs):
        command = " ".join(args)
        self.calls.append(command)
        return next((v for k, v in self.answers.items() if k in command), "")

    def run(self, *args, **kwargs):
        return self.shell(*args).encode()


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("MT_HOME", str(tmp_path / "state"))
    return tmp_path


def _end(phone):
    return cli.cmd_session(SimpleNamespace(session_cmd="end", discard_video=False, no_report=True), phone)


def test_settings_go_back_even_when_the_recording_failed(home, monkeypatch, capsys):
    phone = Phone({"settings get": "null"})
    run = session.start(SERIAL, home / "run", {})
    active = {**session.active(SERIAL), "started_capture": ["recording"]}
    state.write_json(state.device_dir(SERIAL) / "session.json", active)
    env.change(phone, "touches", "on")

    def fails(*args, **kwargs):
        raise AdbError("recording produced no video")

    monkeypatch.setattr(capture, "record_stop", fails)
    _end(phone)
    assert "settings delete system show_touches" in phone.calls
    assert session.active(SERIAL) is None and json.loads((run / "session.json").read_text())["ended"]
    assert "recording: none" in capsys.readouterr().out


def test_ending_again_still_restores_what_was_left(home):
    phone = Phone({"settings get": "1.0"})
    env.change(phone, "font_scale", "2.0")
    _end(phone)
    assert phone.calls[-1] == "settings put system font_scale 1.0"


@pytest.mark.parametrize("command", ["clear", "install"])
def test_a_personal_phone_is_changed_only_with_a_yes(monkeypatch, command):
    monkeypatch.setattr(cli, "_personal", lambda adb: True)
    args = SimpleNamespace(app_cmd=command, package="com.example", apk="a.apk", allow_risk=None)
    with pytest.raises(commands.Blocked, match="personal"):
        cli.cmd_app(args, Phone())


def test_the_action_key_of_a_chat_needs_a_yes(monkeypatch):
    monkeypatch.setattr(device, "keyboard_visible", lambda adb: True)
    monkeypatch.setattr(device, "action_key", lambda adb: "Send")
    with pytest.raises(commands.Blocked, match="sends what was typed"):
        cli._guard_return(Phone(), None)
    monkeypatch.setattr(device, "action_key", lambda adb: "Search")
    cli._guard_return(Phone(), None)


def test_names_never_reach_the_shell_with_a_second_command():
    with pytest.raises(ValueError):
        device.key(Phone(), "back;reboot")
    with pytest.raises(ValueError):
        device.package_name("com.example; rm -rf /sdcard")
    assert device.package_name("com.example.app_2") == "com.example.app_2"
    with pytest.raises(ValueError, match="%s"):
        device.escape_input_text("Pass%sword1")


def test_a_link_is_logged_without_its_secrets():
    assert inputs.public_uri("myapp://login/callback?code=abc123&state=x#token=9") == \
        "myapp://login/callback?code=...&state=...#..."
    assert inputs.public_uri("https://ann:pw@example.com/a") == "https://example.com/a"
    assert "é" not in str(keyboard.CannotType("é", 3))


def test_a_turned_phone_has_its_keyboard_somewhere_else(monkeypatch):
    phone = Phone({"mInputShown": "mInputShown=true", "mCurrentRotation": "mCurrentRotation=1"})
    path = state.device_dir(SERIAL) / "keyboard.json"
    state.write_json(path, {"bounds": [0, 1500, 1080, 2400], "rotation": "0"})
    monkeypatch.setattr(device, "dump_windows", lambda adb: state.write_json(
        path, {"bounds": [0, 600, 2400, 1080], "rotation": "1"}))
    assert device.keyboard_bounds(phone).top == 600


def test_a_phone_that_cannot_record_is_not_asked_forever(home, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    phone = Phone()
    capture.record_worker(phone, home / "never")
    assert len(phone.calls) == capture._GIVE_UP_AFTER


def test_a_recording_with_a_dot_in_its_name_keeps_its_times(home, monkeypatch):
    monkeypatch.setattr(capture, "duration", lambda path: 10.0)
    capture._chunk_log(Phone()).write_text('{"name": "chunk_000.mp4", "wall": 1000.0}\n')
    timeline = capture._write_timeline(Phone(), [home / "session.1.chunk_000.mp4"], home / "session.1.mp4")
    assert timeline[0]["wall_start"] == 1000.0


def test_a_notification_with_several_lines_is_read_whole():
    dump = """    NotificationRecord(0x0abc: pkg=com.example user=0)
      extras={
          android.title=String (Trip)
          android.bigText=String (Pack the tent.
Leave at 9 (sharp).)
          android.text=String (Pack)
          android.showWhen=Boolean (true)
      }
"""
    assert extras.parse_notifications(dump)[0]["text"] == "Pack the tent.\nLeave at 9 (sharp)."


@pytest.mark.parametrize("message", ["error: closed", "error: device still authorizing", "error: device offline"])
def test_a_phone_that_went_away_is_not_an_empty_answer(message):
    assert _DEVICE_GONE.search(message)
