"""Ports are worked out from reading names, so every model gets a port grid."""

from __future__ import annotations

import inspect

import SolixBLE
from SolixBLE import SolixBLEDevice

from solixmanager.ports import ports

C200DC = {
    "battery_percentage": 96,
    "power_out": 5,
    "solar_power_in": 0,
    "solar_port": "NOT_CONNECTED",
    "usb_a1_power": 0,
    "usb_a2_power": 0,
    "usb_c1_power": 0,
    "usb_c2_power": 5,
    "usb_c3_power": 133,
    "usb_port_a1": "NOT_CONNECTED",
    "usb_port_a2": "NOT_CONNECTED",
    "usb_port_c1": "NOT_CONNECTED",
    "usb_port_c2": "OUTPUT",
    "usb_port_c3": "INPUT",
}


def by_id(telemetry: dict[str, object]) -> dict[str, dict[str, object]]:
    return {port["id"]: port for port in ports(telemetry)}


def test_c200dc_ports_in_display_order() -> None:
    found = ports(C200DC)
    assert [port["label"] for port in found] == [
        "USB-C 1",
        "USB-C 2",
        "USB-C 3",
        "USB-A 1",
        "USB-A 2",
        "Solar in",
    ]
    assert [port["kind"] for port in found] == ["usb_c"] * 3 + ["usb_a"] * 2 + ["solar"]
    assert [port["direction"] for port in found] == [
        "idle",
        "output",
        "input",
        "idle",
        "idle",
        "idle",
    ]
    c3 = found[2]
    assert c3["power"] == 133 and c3["power_key"] == "usb_c3_power"
    assert c3["status_key"] == "usb_port_c3"


def test_ac_and_dc_ports_take_direction_from_their_names() -> None:
    found = by_id(
        {
            "ac_power_out": 300,
            "ac_output": "OUTPUT",
            "ac_power_in": 0,
            "dc_power_out": 20,
            "dc_output": "NOT_CONNECTED",
            "dc_1_power_out": 12,
            "ac_timer": 0,
            "ac_power_out_sockets": 2,
        }
    )
    assert set(found) == {"ac_power_out", "ac_power_in", "dc_power_out", "dc_1_power_out"}
    assert found["ac_power_out"]["direction"] == "output" and found["ac_power_out"]["kind"] == "ac"
    assert found["ac_power_in"]["direction"] == "idle"
    assert found["dc_power_out"]["direction"] == "idle", "switched off wins over a stale wattage"
    assert found["dc_1_power_out"]["label"] == "DC 1"
    assert found["dc_1_power_out"]["direction"] == "output"


def test_without_a_status_reading_power_decides() -> None:
    found = by_id({"usb_c1_power": 18, "usb_c2_power": 0, "usb_a1_power": None})
    assert found["usb_c1"]["direction"] == "active", "a USB-C port can flow either way"
    assert found["usb_c1"]["status_key"] is None
    assert found["usb_c2"]["direction"] == "idle"
    assert found["usb_a1"]["power"] is None and found["usb_a1"]["direction"] == "idle"


def test_separate_solar_inputs_replace_the_total() -> None:
    found = ports({"solar_power_in": 400, "solar_pv_1_power_in": 250, "solar_pv_2_power_in": 150})
    assert [port["label"] for port in found] == ["Solar 1", "Solar 2"]
    assert all(port["direction"] == "input" for port in found)


def test_a_device_with_no_port_readings_has_no_ports() -> None:
    assert ports({}) == []
    assert ports({"battery_percentage": 50, "temperature": 20, "usb_charging": True}) == []


def test_every_power_station_model_in_the_library_gets_ports() -> None:
    base = {
        name for name, value in inspect.getmembers(SolixBLEDevice) if isinstance(value, property)
    }
    without = []
    for name, cls in inspect.getmembers(SolixBLE, inspect.isclass):
        if not issubclass(cls, SolixBLEDevice) or cls is SolixBLEDevice:
            continue
        readings = {
            key: 1
            for key, value in inspect.getmembers(cls)
            if isinstance(value, property) and key not in base
        }
        if not ports(readings):
            without.append(name)
    # Generic has no named readings; these others have no power ports to show.
    assert set(without) <= {"Generic", "PrimeDevice", "MagGo3in1"}, without
