"""Constants for the PeakPilot integration."""
from .core import DEFAULT_SERVER, HUAWEI, PROFILES, SOLAREDGE  # noqa: F401

DOMAIN = "peakpilot"
CONF_TOKEN = "token"
CONF_SERVER = "server"
CONF_PROFILE = "profile"
CONF_MAX_CHARGE_W = "max_charge_w"
CONF_MAX_DISCHARGE_W = "max_discharge_w"

# readings
CONF_SOC = "soc_entity"
CONF_BATTERY_POWER = "battery_power_entity"
CONF_BATTERY_POSITIVE = "battery_positive"
CONF_GRID_POWER = "grid_power_entity"
CONF_GRID_POSITIVE = "grid_positive"
CONF_PV_POWER = "pv_power_entity"
CONF_LOAD_POWER = "load_power_entity"

# controls (keys match core.py's cfg keys)
SOLAREDGE_SELECTS = ("control_mode", "command_mode", "default_mode", "ac_charge_policy")
SOLAREDGE_NUMBERS = ("charge_limit", "discharge_limit", "command_timeout")
CONF_DEVICE_ID = "device_id"
CONF_CHARGE_FROM_GRID = "charge_from_grid"

# what a new setup suggests for each box: (domain, patterns that must all match, patterns that mustn't)
GUESSES = {
    SOLAREDGE: {
        CONF_SOC: ("sensor", [r"solaredge", r"state_of_energy|_soe"], []),
        CONF_BATTERY_POWER: ("sensor", [r"solaredge", r"b(atter)?y?_?\d*.*power|batt.*power"], [r"limit", r"max"]),
        CONF_GRID_POWER: ("sensor", [r"solaredge", r"(m1|meter_?1)_.*power$|(m1|meter_?1)_power"], [r"factor", r"apparent", r"reactive"]),
        CONF_PV_POWER: ("sensor", [r"solaredge", r"dc_power"], [r"batt"]),
        "control_mode": ("select", [r"storage_control_mode"], []),
        "command_mode": ("select", [r"storage_command_mode"], []),
        "default_mode": ("select", [r"storage_default_mode"], []),
        "ac_charge_policy": ("select", [r"ac_charge_policy"], []),
        "charge_limit": ("number", [r"storage_charge_limit|charge_limit"], [r"discharge"]),
        "discharge_limit": ("number", [r"discharge_limit"], []),
        "command_timeout": ("number", [r"command_timeout"], []),
    },
    HUAWEI: {
        CONF_SOC: ("sensor", [r"state_of_capacity"], []),
        CONF_BATTERY_POWER: ("sensor", [r"charge_discharge_power"], []),
        CONF_GRID_POWER: ("sensor", [r"power_meter_active_power"], []),
        CONF_PV_POWER: ("sensor", [r"inverter_input_power"], []),
        CONF_CHARGE_FROM_GRID: ("switch", [r"charge_from_grid"], []),
    },
}

# what a positive power means, by brand (the customer can change it during setup)
SIGNS = {
    SOLAREDGE: {CONF_BATTERY_POSITIVE: "discharging", CONF_GRID_POSITIVE: "export"},
    HUAWEI: {CONF_BATTERY_POSITIVE: "charging", CONF_GRID_POSITIVE: "export"},
}
