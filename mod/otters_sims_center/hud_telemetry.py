"""Real-time HUD state exporter, auto-launcher, and two-way command bridge (Python 3.7)."""

import json
import os
import subprocess

import alarms
import clock
from otters_sims_center.config import config
from otters_sims_center.customer_control import (
    apply_lot_sim_cap,
    collect_lot_snapshot,
    force_spawn_customers,
    trigger_immediate_customer_refresh,
    unstick_waiting_customers,
)
from otters_sims_center.injector import get_data_dir, inject_to, log_error, log_info

DATA_DIR = get_data_dir()
HUD_STATE_PATH = os.path.join(DATA_DIR, "hud_state.json")
HUD_CMD_PATH = os.path.join(DATA_DIR, "hud_commands.json")
HUD_RUNTIME_PATH = os.path.join(DATA_DIR, "hud_runtime.json")
HUD_SCRIPT_PATH = os.path.join(DATA_DIR, "overlay_hud.py")

CREATE_NO_WINDOW = 0x08000000


class _AlarmOwner(object):
    pass


_alarm_owner = _AlarmOwner()
_alarm_handle = None
_hooks_installed = False
_hud_proc = None
_tick_counter = 0


def _get_pythonw_path():
    """Read the pythonw.exe path recorded by build.py, falling back to 'pythonw'."""
    try:
        if os.path.isfile(HUD_RUNTIME_PATH):
            with open(HUD_RUNTIME_PATH, "r", encoding="utf-8") as f:
                info = json.load(f)
            pyw = info.get("pythonw", "")
            if pyw and os.path.isfile(pyw):
                return pyw
    except Exception:
        pass
    return "pythonw"


def launch_overlay_hud():
    """Silently auto-launch the Floating Overlay HUD (single-instance protected by mutex)."""
    global _hud_proc
    if not config.hud_enabled:
        return
    try:
        # If we already spawned a process that is still running, do nothing
        if _hud_proc is not None and _hud_proc.poll() is None:
            return

        if not os.path.isfile(HUD_SCRIPT_PATH):
            log_error("overlay_hud.py not found at {}".format(HUD_SCRIPT_PATH))
            return

        # Make sure state file does NOT carry hud_should_close=True before launching
        push_hud_state_now(should_close=False)

        pyw = _get_pythonw_path()
        sims_pid = str(os.getpid())
        _hud_proc = subprocess.Popen(
            [pyw, HUD_SCRIPT_PATH, "--parent-pid", sims_pid],
            cwd=DATA_DIR,
            creationflags=CREATE_NO_WINDOW,
            close_fds=True,
        )
        log_info(
            "Auto-launched Floating Overlay HUD (hud_pid={}, sims_pid={}).".format(
                _hud_proc.pid, sims_pid
            )
        )
    except Exception as e:
        log_error("Failed to auto-launch overlay_hud.py via subprocess", e)


def close_overlay_hud():
    """Signal the Floating Overlay HUD to close cleanly."""
    global _hud_proc
    try:
        push_hud_state_now(should_close=True)
        if _hud_proc is not None and _hud_proc.poll() is None:
            try:
                _hud_proc.terminate()
            except Exception:
                pass
        _hud_proc = None
        log_info("Closed Floating Overlay HUD.")
    except Exception as e:
        log_error("Error closing Floating Overlay HUD", e)


def push_hud_state_now(should_close=False):
    """Collect a fresh lot snapshot and atomically write hud_state.json."""
    try:
        snapshot = collect_lot_snapshot()
        snapshot["hud_enabled"] = config.hud_enabled
        snapshot["hud_should_close"] = bool(should_close or (not config.hud_enabled))
        tmp_path = HUD_STATE_PATH + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(snapshot, f)
        try:
            os.replace(tmp_path, HUD_STATE_PATH)
        except PermissionError:
            # HUD may be mid-read on Windows; skip this 1-second tick silently
            pass
    except Exception as e:
        log_error("Failed to write hud_state.json", e)


def _process_hud_commands():
    """Check if the floating HUD wrote an action request (e.g. multiplier +/-, force spawn)."""
    if not os.path.isfile(HUD_CMD_PATH):
        return
    try:
        with open(HUD_CMD_PATH, "r", encoding="utf-8") as f:
            cmd = json.load(f)
        try:
            os.remove(HUD_CMD_PATH)
        except Exception:
            pass

        if not isinstance(cmd, dict):
            return

        action = cmd.get("action", "")
        if action == "set_multiplier":
            val = float(cmd.get("value", 1.0))
            config.customer_multiplier = val
            trigger_immediate_customer_refresh()
        elif action == "delta_multiplier":
            delta = float(cmd.get("delta", 0.0))
            config.customer_multiplier = config.customer_multiplier + delta
            trigger_immediate_customer_refresh()
        elif action == "set_lot_cap":
            val = int(cmd.get("value", 0))
            config.lot_sim_cap_override = val
            apply_lot_sim_cap()
        elif action == "force_spawn":
            cnt = int(cmd.get("count", 1))
            force_spawn_customers(cnt)
        elif action == "toggle_venues":
            config.apply_to_venues = not config.apply_to_venues
            trigger_immediate_customer_refresh()
        elif action == "set_hud_enabled":
            config.hud_enabled = bool(cmd.get("value", False))
            if not config.hud_enabled:
                close_overlay_hud()
    except Exception as e:
        log_error("Error processing hud_commands.json", e)


def _on_hud_tick(_alarm_handle):
    global _tick_counter
    try:
        _tick_counter += 1
        _process_hud_commands()
        # Check for jammed off-lot Small Business customers every 3 seconds
        if (_tick_counter % 3) == 0:
            unstick_waiting_customers(immediate=False, min_stuck_seconds=6.0)
        if config.hud_enabled:
            push_hud_state_now(should_close=False)
    except Exception as e:
        log_error("HUD tick error", e)


def start_hud_telemetry():
    """Start the 1-second real-time HUD alarm and auto-launch the HUD if enabled."""
    global _alarm_handle
    try:
        if _alarm_handle is not None:
            alarms.cancel_alarm(_alarm_handle)
            _alarm_handle = None
        _alarm_handle = alarms.add_alarm_real_time(
            _alarm_owner,
            clock.interval_in_real_seconds(1.0),
            _on_hud_tick,
            repeating=True,
            cross_zone=True,
        )
        if config.hud_enabled:
            push_hud_state_now(should_close=False)
            launch_overlay_hud()
        log_info("Started 1.0s real-time HUD telemetry alarm.")
    except Exception as e:
        log_error("Failed to start HUD telemetry alarm", e)


def install_hud_hooks():
    global _hooks_installed
    if _hooks_installed:
        return
    _hooks_installed = True
    try:
        from zone import Zone

        @inject_to(Zone, "on_loading_screen_animation_finished")
        def _osc_start_hud_on_zone_load(original, self, *args, **kwargs):
            res = original(self, *args, **kwargs)
            start_hud_telemetry()
            return res

        @inject_to(Zone, "on_teardown")
        def _osc_zone_teardown(original, self, *args, **kwargs):
            res = original(self, *args, **kwargs)
            try:
                if config.hud_enabled:
                    push_hud_state_now(should_close=False)
            except Exception:
                pass
            return res

        log_info("Installed HUD telemetry + auto-launch zone hooks.")
    except Exception as e:
        log_error("Could not install HUD zone hooks", e)
