import pytest

from mobiletester.ios import runner, simctl

LISTING = {"devices": {
    "com.apple.CoreSimulator.SimRuntime.iOS-27-0": [
        {"udid": "A", "name": "iPhone 17", "state": "Booted", "isAvailable": True},
        {"udid": "B", "name": "iPhone 17 Pro", "state": "Shutdown", "isAvailable": True},
        {"udid": "C", "name": "iPhone 16", "state": "Shutdown", "isAvailable": False},
    ],
    "com.apple.CoreSimulator.SimRuntime.watchOS-12-0": [
        {"udid": "W", "name": "Apple Watch", "state": "Booted", "isAvailable": True},
    ],
}}


def test_runtime_names():
    assert simctl.runtime_name("com.apple.CoreSimulator.SimRuntime.iOS-27-0") == "iOS 27.0"
    assert simctl.runtime_name("com.apple.CoreSimulator.SimRuntime.iOS-18-6-1") == "iOS 18.6.1"
    # A device with a runtime of its own (iPhone Duo): still iOS 27.2, not dropped from the list.
    assert simctl.runtime_name("com.apple.CoreSimulator.SimRuntime.iOS-27-2-iPhone19-4") == "iOS 27.2"
    assert simctl.runtime_name("com.apple.CoreSimulator.SimRuntime.watchOS-12-0") == "watchOS 12.0"


def test_a_device_with_its_own_runtime_is_listed():
    sims = simctl.parse_devices({"devices": {"com.apple.CoreSimulator.SimRuntime.iOS-27-2-iPhone19-4": [
        {"udid": "D", "name": "iPhone Duo", "state": "Booted", "isAvailable": True}]}})
    assert [(s.name, s.runtime, s.os_version) for s in sims] == [("iPhone Duo", "iOS 27.2", "27.2")]


def test_rtl_lasts_until_it_is_put_back(monkeypatch, tmp_path):
    monkeypatch.setenv("MT_HOME", str(tmp_path))
    calls = []
    monkeypatch.setattr(simctl, "run", lambda *args, **kw: calls.append(args) or b"com.example: 12")
    assert simctl.launch("U", "com.example") == 12
    simctl.restore.remember("U", "rtl", "off")
    simctl.restore.remember("U", "increase_contrast", "disabled")
    simctl.launch("U", "com.example")
    assert simctl.ui_restore("U") == {"rtl": "off", "increase_contrast": "disabled"}
    simctl.launch("U", "com.example")
    assert calls == [("launch", "U", "com.example"), ("launch", "U", "com.example", *simctl.RTL_ARGUMENTS),
                     ("ui", "U", "increase_contrast", "disabled"), ("launch", "U", "com.example")]


def test_only_available_ios_simulators_are_listed():
    sims = simctl.parse_devices(LISTING)
    assert [(s.udid, s.runtime, s.booted) for s in sims] == [("A", "iOS 27.0", True), ("B", "iOS 27.0", False)]


def test_pick_the_only_booted_one_or_by_name():
    sims = simctl.parse_devices(LISTING)
    assert simctl.pick(sims, None).udid == "A"
    assert simctl.pick(sims, "iPhone 17").udid == "A"
    with pytest.raises(simctl.DeviceError, match="not booted"):
        simctl.pick(sims, "iPhone 17 Pro")
    with pytest.raises(simctl.DeviceError, match="no booted simulator"):
        simctl.pick([s for s in sims if not s.booted], None)


def test_several_booted_need_a_choice():
    sims = simctl.parse_devices(LISTING) + [simctl.Simulator("D", "iPad", "Booted", "iOS 27.0")]
    with pytest.raises(simctl.DeviceError, match="several simulators"):
        simctl.pick(sims, None)


def test_runner_port_is_stable_per_simulator_and_in_range():
    port = runner.port_for("22222222-3333-4444-5555-666666666666")
    assert port == runner.port_for("22222222-3333-4444-5555-666666666666")
    assert 22087 <= port < 22887
    assert port != runner.port_for("33333333-4444-5555-6666-777777777777")


def test_simulator_helpers_call_simctl_once(monkeypatch, tmp_path):
    calls = []

    class Done:
        returncode, stdout, stderr = 0, b"", b""

    monkeypatch.setattr(simctl, "xcrun", lambda: "xcrun")
    monkeypatch.setattr(simctl.subprocess, "run", lambda argv, **kw: calls.append(argv) or Done())
    photo = tmp_path / "p.jpg"
    simctl.privacy("U", "grant", "photos", "com.example")
    simctl.open_url("U", "example://x")
    simctl.ui_get("U", "appearance")
    simctl.ui_set("U", "appearance", "dark")
    simctl.add_media("U", photo)
    simctl.clipboard_get("U")
    simctl.clipboard_set("U", "hi")
    simctl.set_location("U", 52.37, 4.9)
    simctl.clear_location("U")
    assert len(calls) == 9
    for argv in calls:
        assert argv[:2] == ["xcrun", "simctl"] and argv[2] != "simctl", argv
    assert calls[1] == ["xcrun", "simctl", "openurl", "U", "example://x"]


def test_the_lit_screen_of_a_folding_iphone_is_the_one_recorded():
    listing = """    Connected Screens:
    (1) LCD:
        Screen ID: 1
        Name: LCD
        Screen Type: Integrated
        Pixel Size: {1398, 2034}
    (2) TVOut:
        Screen ID: 2
        Name: TVOut
        Screen Type: TVOut
        Pixel Size: {720, 480}
    (3) LCD-1:
        Screen ID: 3
        Name: LCD-1
        Screen Type: Integrated
        Pixel Size: {2007, 2853}
"""
    displays = simctl.parse_displays(listing)
    assert displays == {"1": (1398, 2034), "3": (2007, 2853)}
    assert simctl.lit_display(displays, [466, 678], 3) == "1"
    assert simctl.lit_display(displays, [951, 669], 3) == "3"
