"""Config and network changes always record the original and come back with restore."""

import argparse

import pytest

from mobiletester.android import cli, device, env
from mobiletester.android.adb import AdbError
from mobiletester.core import restore, state
from mobiletester.ios import simctl


class SettingsAdb:
    """A device with a settings table, night mode and airplane mode. Like Android, it works an app's layout direction
    out only when the app gets new languages."""

    serial = "env-serial"

    def __init__(self):
        self.settings = {("system", "font_scale"): "1.0", ("system", "accelerometer_rotation"): "1"}
        self.night, self.airplane = "no", "0"
        self.props = {"ro.build.version.sdk": "37", "ro.product.locale": "en-US"}
        self.density, self.locales, self.direction, self.charging, self.emu = None, {}, {}, True, []

    def getprop(self, name):
        return self.props.get(name, "")

    def run(self, *args, timeout=None):
        self.emu.append(args)
        return b"OK"

    def _set_locales(self, package, languages):
        if languages != self.locales.get(package, ""):
            self.locales[package] = languages
            self.direction[package] = "rtl" if self.props.get("debug.force_rtl") == "true" else "ltr"

    def shell(self, *args, check=True, timeout=None):
        match args:
            case ("getprop", name):
                return self.getprop(name) + "\n"
            case ("setprop", name, value):
                self.props[name] = value
            case ("cmd", "locale", "get-app-locales", package, *_):
                return f"Locales for {package} for user -2 are [{self.locales.get(package, '')}]\n"
            case ("cmd", "locale", "set-app-locales", package, "--user", "current", *rest):
                self._set_locales(package, rest[1] if rest else "")
            case ("wm", "density"):
                return "Physical density: 420\n" + (f"Override density: {self.density}\n" if self.density else "")
            case ("wm", "density", value):
                self.density = None if value == "reset" else value
            case ("wm", "size"):
                return "Physical size: 1080x2400\n"
            case ("dumpsys", "battery", action):
                self.charging = action == "reset"
            case ("cmd", "uimode", "night"):
                return f"Night mode: {self.night}"
            case ("cmd", "uimode", "night", value):
                self.night = value
            case ("cmd", "connectivity", "airplane-mode", action):
                self.airplane = "1" if action == "enable" else "0"
            case ("settings", "get", "global", "airplane_mode_on"):
                return self.airplane
            case ("settings", "get", namespace, key):
                return self.settings.get((namespace, key), "null")
            case ("settings", "put", namespace, key, value):
                self.settings[(namespace, key)] = value
            case ("settings", "delete", namespace, key):
                self.settings.pop((namespace, key), None)
        return ""


def test_changes_are_restored_to_the_original(tmp_path, monkeypatch):
    monkeypatch.setenv("MT_HOME", str(tmp_path))
    adb = SettingsAdb()
    env.change(adb, "dark", "on")
    env.change(adb, "font_scale", "2.0")
    env.change(adb, "font_scale", "1.3")  # a second change keeps the first original
    env.change(adb, "orientation", "landscape")
    assert adb.night == "yes" and adb.settings[("system", "font_scale")] == "1.3"
    assert adb.settings[("system", "user_rotation")] == "1"
    env.restore_all(adb)
    assert adb.night == "no" and adb.settings[("system", "font_scale")] == "1.0"
    assert adb.settings[("system", "accelerometer_rotation")] == "1"
    assert ("system", "user_rotation") not in adb.settings  # it had no value: deleted again
    assert restore.pending(adb.serial) == {}


@pytest.mark.parametrize("own", ["", "nl-NL"])
def test_rtl_turns_the_layout_and_keeps_the_languages(tmp_path, monkeypatch, own):
    monkeypatch.setenv("MT_HOME", str(tmp_path))
    adb = SettingsAdb()
    adb.locales["com.example"] = own
    env.set_rtl(adb, "com.example", True)
    assert adb.direction["com.example"] == "rtl" and adb.locales["com.example"] == (own or "en-US")
    env.restore_all(adb)
    assert adb.direction["com.example"] == "ltr" and adb.locales["com.example"] == own
    assert adb.props["debug.force_rtl"] == "false"
    env.set_rtl(adb, "com.example", True)
    env.set_rtl(adb, "com.example", False)
    assert adb.direction["com.example"] == "ltr" and restore.pending(adb.serial) == {}


def test_rtl_and_a_slow_network_say_what_they_need(tmp_path, monkeypatch):
    monkeypatch.setenv("MT_HOME", str(tmp_path))
    adb = SettingsAdb()
    adb.props["ro.build.version.sdk"] = "32"
    with pytest.raises(AdbError, match="Android 13"):
        env.set_rtl(adb, "com.example", True)
    with pytest.raises(AdbError, match="Android 13"):
        env.change(adb, "network", "slow")
    assert restore.pending(adb.serial) == {} and "debug.force_rtl" not in adb.props


DUMP = """  topResumedActivity=ActivityRecord{1 u0 com.example/.Main t1}
    * Hist  #0: ActivityRecord{1 u0 com.example/.Main t1}
        mGlobalConfig={1.0 [en_US] ldltr sw411dp}
      CurrentConfiguration={1.0 [en_US] ld%s sw411dp}
    * Hist  #0: ActivityRecord{2 u0 com.other/.Main t2}
      CurrentConfiguration={1.0 [en_US] ldltr sw411dp}
"""


def test_direction_is_read_from_the_apps_own_screen():
    assert env.parse_direction(DUMP % "rtl", "com.example") == "rtl"
    assert env.parse_direction(DUMP % "rtl", "com.other") == "ltr"
    assert env.parse_direction(DUMP % "rtl", "com.exam") is None


def test_a_layout_that_did_not_turn_is_an_error(monkeypatch, capsys):
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    monkeypatch.setattr(cli.time, "monotonic", iter(range(100)).__next__)
    monkeypatch.setattr(env, "direction", lambda adb, package: "ltr")
    assert cli._check_direction(None, "com.example", rtl=True) != 0
    assert "still laid out left to right" in capsys.readouterr().out
    monkeypatch.setattr(env, "direction", lambda adb, package: "rtl")
    assert cli._check_direction(None, "com.example", rtl=True) == 0
    monkeypatch.setattr(env, "direction", lambda adb, package: None)
    assert cli._check_direction(None, "com.example", rtl=True) == 0
    assert "no screen open" in capsys.readouterr().out


def test_display_size_follows_the_settings_steps_and_is_read_again(tmp_path, monkeypatch):
    monkeypatch.setenv("MT_HOME", str(tmp_path))
    adb = SettingsAdb()
    cache = state.device_dir(adb.serial) / "device.json"
    facts = {"density": 420, "display": [1080, 2400], "nav_mode": "gesture", "ime": "x"}
    state.write_json(cache, facts)
    assert env.set_display_size(adb, "largest") == 540  # 320 dp wide: 150% (630) would leave less
    assert device.facts(adb)["density"] == 540
    env.restore_all(adb)
    assert adb.density is None and device.facts(adb)["density"] == 420
    assert env.display_density("small", 420, 1080) == 357
    assert env.display_density("largest", 320, 1600) == 480  # a tablet: the full 150%
    assert env.display_density("largest", 320, 600) == 320  # already narrower than 320 dp: never smaller than normal


def test_battery_saver_runs_as_if_on_battery(tmp_path, monkeypatch):
    monkeypatch.setenv("MT_HOME", str(tmp_path))
    adb = SettingsAdb()
    env.change(adb, "battery_saver", "on")
    assert adb.settings[("global", "low_power")] == "1" and not adb.charging
    env.restore_all(adb)
    assert adb.settings[("global", "low_power")] == "0" and adb.charging
    adb.settings[("global", "low_power")] = "1"  # the user's own
    env.change(adb, "battery_saver", "on")
    assert adb.charging and restore.pending(adb.serial) == {}


def test_battery_saver_is_confirmed_by_what_android_does(monkeypatch):
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    answers = iter(["Battery Saver is currently: OFF", "Battery Saver is currently: ON"])
    adb = SettingsAdb()
    adb.shell = lambda *args, **kw: next(answers)
    assert cli._battery_saver_follows(adb, True)
    adb.shell = lambda *args, **kw: "Battery Saver is currently: OFF"
    assert not cli._battery_saver_follows(adb, True, timeout=0)


def test_a_slow_network_and_a_call_end_with_the_session(tmp_path, monkeypatch):
    monkeypatch.setenv("MT_HOME", str(tmp_path))
    adb = SettingsAdb()
    env.change(adb, "network", "slow")
    env.start_call(adb)
    assert adb.settings[("global", env.RATE_LIMIT)] == str(env.SLOW_BYTES)
    assert adb.emu == [("emu", "gsm", "call", env.CALLER)]
    env.restore_all(adb)
    assert ("global", env.RATE_LIMIT) not in adb.settings
    assert adb.emu[-1] == ("emu", "gsm", "cancel", env.CALLER)


def test_calls_are_only_faked_on_emulators():
    with pytest.raises(AdbError, match="emulator"):
        cli.cmd_call(argparse.Namespace(state="start"), SettingsAdb())


def test_sizes_in_dp():
    assert device.in_dp(720, 1600, 320) == "360x800 dp" and device.in_dp(720, 1600, 280) == "411x914 dp"
    assert [device.width_class(w) for w in (411, 600, 800, 840)] == ["compact", "medium", "medium", "expanded"]


def test_network_restores_separately(tmp_path, monkeypatch):
    monkeypatch.setenv("MT_HOME", str(tmp_path))
    adb = SettingsAdb()
    env.change(adb, "network", "offline")
    env.change(adb, "dark", "on")
    assert adb.airplane == "1"
    env.restore_all(adb, ["connectivity/airplane"])
    assert adb.airplane == "0" and adb.night == "yes" and list(restore.pending(adb.serial)) == ["uimode/night"]


def test_wifi_adb_is_detected():
    assert env.over_wifi("192.168.1.20:5555")
    assert env.over_wifi("adb-3B181JEHN10205-abc._adb-tls-connect._tcp")
    assert not env.over_wifi("3B181JEHN10205") and not env.over_wifi("emulator-5554")


def test_ios_url_schemes_from_info_plist():
    plist = {"CFBundleURLTypes": [{"CFBundleURLSchemes": ["habits"]}, {"CFBundleURLSchemes": ["habits-dev"]}]}
    assert simctl.url_schemes(plist) == ["habits:", "habits-dev:"]
    assert simctl.url_schemes({}) == []


def test_every_rotation_turns_auto_rotate_off(tmp_path, monkeypatch):
    monkeypatch.setenv("MT_HOME", str(tmp_path))
    adb = SettingsAdb()
    for name, value in (("reverse-landscape", "3"), ("reverse-portrait", "2"), ("landscape", "1")):
        env.change(adb, "orientation", name)
        assert adb.settings[("system", "user_rotation")] == value
    assert adb.settings[("system", "accelerometer_rotation")] == "0"
    env.restore_all(adb)
    assert adb.settings[("system", "accelerometer_rotation")] == "1"  # auto-rotate is back on


def test_gestures_use_the_screen_as_last_observed(monkeypatch):
    from mobiletester.android import device, human

    monkeypatch.setattr(device, "facts", lambda adb, refresh=False: {"display": [1080, 2400]})
    driver = human.Driver(SettingsAdb())
    for rotation, size in ((0, (1080, 2400)), (1, (2400, 1080)), (3, (2400, 1080)), (None, (1080, 2400))):
        monkeypatch.setattr(device, "last_observation", lambda serial, r=rotation: {"rotation": r})
        assert driver._display() == size
