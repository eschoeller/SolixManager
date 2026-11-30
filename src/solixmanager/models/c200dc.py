"""Anker SOLIX C200 DC (A1727)."""

from . import ControlSpec, MetricSpec, ModelDescriptor

_PORTS = (
    ("usb_c1", "USB-C 1"),
    ("usb_c2", "USB-C 2"),
    ("usb_c3", "USB-C 3"),
    ("usb_a1", "USB-A 1"),
    ("usb_a2", "USB-A 2"),
)

C200DC = ModelDescriptor(
    model="C200DC",
    label="Anker SOLIX C200 DC",
    capacity_wh=192,
    metrics=(
        MetricSpec("battery_percentage", "Battery", "%"),
        MetricSpec("battery_health", "Battery health", "%"),
        # The device reports a capacity figure whose unit is not established.
        MetricSpec("battery_capacity", "Battery capacity (raw reading)"),
        MetricSpec("temperature", "Temperature", "°C"),
        MetricSpec("power_in", "Power in", "W"),
        MetricSpec("power_out", "Power out", "W"),
        MetricSpec("solar_power_in", "Solar power in", "W"),
        *(MetricSpec(f"{key}_power", f"{label} power", "W") for key, label in _PORTS),
        MetricSpec("time_remaining", "Time remaining", "h"),
        MetricSpec("hours_remaining", "Hours remaining", "h", kind="info"),
        MetricSpec("days_remaining", "Days remaining", "d", kind="info"),
        MetricSpec("timestamp_remaining", "Full or empty at", kind="info"),
        MetricSpec("charging_status", "Charging status", kind="state"),
        *(
            MetricSpec(f"usb_port_{key[4:]}", f"{label} port", kind="state")
            for key, label in _PORTS
        ),
        MetricSpec("solar_port", "Solar port", kind="state"),
        MetricSpec("device_overload", "Overload", kind="state"),
        MetricSpec("is_display_on", "Display on", kind="state"),
        MetricSpec("display_mode", "Display brightness", kind="state"),
        MetricSpec("display_timeout", "Display timeout", "s", kind="state"),
        MetricSpec("device_timeout", "Device timeout", "min", kind="state"),
        MetricSpec("temperature_unit", "Temperature unit", kind="state"),
        MetricSpec("serial_number", "Serial number", kind="info"),
        MetricSpec("software_version", "Firmware", kind="info"),
    ),
    controls=(
        ControlSpec(
            name="display",
            label="Display",
            state_key="is_display_on",
            options={"on": True, "off": False},
            methods={"on": "turn_display_on", "off": "turn_display_off"},
        ),
        ControlSpec(
            name="display_mode",
            label="Display brightness",
            state_key="display_mode",
            options={"LOW": "LOW", "MEDIUM": "MEDIUM", "HIGH": "HIGH"},
            method="set_display_mode",
            # Named LightStatus before the library gave brightness its own type.
            enum=("DisplayBrightness", "LightStatus"),
        ),
        ControlSpec(
            name="display_timeout",
            label="Display timeout",
            state_key="display_timeout",
            options={"S20": 20, "S30": 30, "S60": 60, "S300": 300, "S1800": 1800},
            method="set_display_timeout",
            enum="DisplayTimeout",
        ),
        ControlSpec(
            name="device_timeout",
            label="Switch off when idle after",
            state_key="device_timeout",
            options={
                "M30": 30,
                "M60": 60,
                "M120": 120,
                "M240": 240,
                "M360": 360,
                "M720": 720,
                "M1440": 1440,
                "NEVER": 0,
            },
            method="set_device_timeout",
            enum="DeviceTimeout",
        ),
        ControlSpec(
            name="temperature_unit",
            label="Temperature shown in the Anker app as",
            state_key="temperature_unit",
            options={"CELSIUS": "CELSIUS", "FAHRENHEIT": "FAHRENHEIT"},
            method="set_temperature_unit",
            enum="TemperatureUnit",
        ),
    ),
)
