"""Persistent JSON configuration for Otter's Sims Center (Python 3.7)."""

import json
import os
from otters_sims_center.injector import get_data_dir, log_error, log_info

CONFIG_PATH = os.path.join(get_data_dir(), "config.json")

DEFAULT_CONFIG = {
    "customer_multiplier": 1.0,
    "lot_sim_cap_override": 0,  # 0 = Auto (scales with multiplier), >0 = explicit cap, -1 = Vanilla
    "apply_to_venues": True,    # Also multiply visitors on regular venues (e.g. Gym, Park, Bar)
    "burst_spawn": True,        # Spawn multiple customers per tick when multiplier > 1.0
    "fast_track_entry": True,   # Auto-unstick Small Business customers jammed off-lot in ConsiderVisit/CheckIn
    "hud_enabled": True,        # Export live hud_state.json for the Floating Overlay HUD
    "car_enabled": True,        # Otter's Ride drivable car feature
    "car_speed_multiplier": 3.0,  # Route speed boost while driving (1.0 = normal walking speed)
}


class ModConfig(object):
    def __init__(self):
        self._data = dict(DEFAULT_CONFIG)
        self.load()

    def load(self):
        try:
            if os.path.isfile(CONFIG_PATH):
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    for k, v in DEFAULT_CONFIG.items():
                        if k in loaded:
                            self._data[k] = loaded[k]
        except Exception as e:
            log_error("Failed to load config.json; using defaults", e)

    def save(self):
        try:
            tmp_path = CONFIG_PATH + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(self._data, f, indent=2, sort_keys=True)
            os.replace(tmp_path, CONFIG_PATH)
        except Exception as e:
            log_error("Failed to save config.json", e)

    @property
    def customer_multiplier(self):
        try:
            val = float(self._data.get("customer_multiplier", 1.0))
            return max(0.0, min(10.0, round(val, 2)))
        except Exception:
            return 1.0

    @customer_multiplier.setter
    def customer_multiplier(self, value):
        val = max(0.0, min(10.0, round(float(value), 2)))
        self._data["customer_multiplier"] = val
        self.save()
        log_info("Customer multiplier set to {:.2f}x".format(val))

    @property
    def lot_sim_cap_override(self):
        try:
            return int(self._data.get("lot_sim_cap_override", 0))
        except Exception:
            return 0

    @lot_sim_cap_override.setter
    def lot_sim_cap_override(self, value):
        val = max(-1, min(120, int(value)))
        self._data["lot_sim_cap_override"] = val
        self.save()
        log_info("Lot sim cap override set to {}".format(val))

    @property
    def apply_to_venues(self):
        return bool(self._data.get("apply_to_venues", True))

    @apply_to_venues.setter
    def apply_to_venues(self, value):
        self._data["apply_to_venues"] = bool(value)
        self.save()

    @property
    def burst_spawn(self):
        return bool(self._data.get("burst_spawn", True))

    @burst_spawn.setter
    def burst_spawn(self, value):
        self._data["burst_spawn"] = bool(value)
        self.save()

    @property
    def fast_track_entry(self):
        return bool(self._data.get("fast_track_entry", True))

    @fast_track_entry.setter
    def fast_track_entry(self, value):
        self._data["fast_track_entry"] = bool(value)
        self.save()

    @property
    def hud_enabled(self):
        return bool(self._data.get("hud_enabled", True))

    @hud_enabled.setter
    def hud_enabled(self, value):
        self._data["hud_enabled"] = bool(value)
        self.save()

    @property
    def car_enabled(self):
        return bool(self._data.get("car_enabled", True))

    @car_enabled.setter
    def car_enabled(self, value):
        self._data["car_enabled"] = bool(value)
        self.save()

    @property
    def car_speed_multiplier(self):
        try:
            val = float(self._data.get("car_speed_multiplier", 3.0))
            return max(1.0, min(8.0, round(val, 2)))
        except Exception:
            return 3.0

    @car_speed_multiplier.setter
    def car_speed_multiplier(self, value):
        val = max(1.0, min(8.0, round(float(value), 2)))
        self._data["car_speed_multiplier"] = val
        self.save()
        log_info("Car speed multiplier set to {:.2f}x".format(val))

    def get_effective_lot_cap_override(self):
        """Return int override to pass to SimSpawnerService.set_npc_soft_cap_override, or None for vanilla."""
        setting = self.lot_sim_cap_override
        if setting == -1:
            return None
        if setting > 0:
            return setting
        # Auto mode (0): keep vanilla when multiplier <= 1.0, scale smoothly above 1.0
        mult = self.customer_multiplier
        if mult <= 1.0:
            return None
        return min(80, max(20, int(round(20 * mult))))


config = ModConfig()
