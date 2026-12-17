"""Cheat console commands (Ctrl+Shift+C) for Otter's Sims Center (Python 3.7)."""

import sims4.commands

from otters_sims_center.config import config
from otters_sims_center.customer_control import (
    apply_lot_sim_cap,
    collect_lot_snapshot,
    force_spawn_customers,
    run_customer_diagnostics,
    trigger_immediate_customer_refresh,
    unstick_waiting_customers,
)
from otters_sims_center.driving import (
    drive_to_world,
    get_car_summary_text,
    spawn_car_near_sim,
    toggle_driving,
)
from otters_sims_center.hud_telemetry import (
    close_overlay_hud,
    launch_overlay_hud,
    push_hud_state_now,
)
from otters_sims_center.ui_dialogs import open_main_menu, show_status_report


@sims4.commands.Command("otter.menu", command_type=sims4.commands.CommandType.Live)
def cmd_otter_menu(_connection=None):
    output = sims4.commands.CheatOutput(_connection)
    open_main_menu()
    output("Opened Otter's Center menu.")


@sims4.commands.Command("otter.mult", command_type=sims4.commands.CommandType.Live)
def cmd_otter_mult(value: float = None, _connection=None):
    output = sims4.commands.CheatOutput(_connection)
    if value is None:
        output("Current customer multiplier: {:.2f}x".format(config.customer_multiplier))
        return
    config.customer_multiplier = value
    trigger_immediate_customer_refresh()
    push_hud_state_now()
    output("Customer multiplier set to {:.2f}x.".format(config.customer_multiplier))


@sims4.commands.Command("otter.cap", command_type=sims4.commands.CommandType.Live)
def cmd_otter_cap(value: int = None, _connection=None):
    output = sims4.commands.CheatOutput(_connection)
    if value is None:
        output(
            "Lot sim cap setting: {} (effective override: {})".format(
                config.lot_sim_cap_override,
                config.get_effective_lot_cap_override(),
            )
        )
        return
    config.lot_sim_cap_override = value
    apply_lot_sim_cap()
    push_hud_state_now()
    output("Lot sim cap override set to {}.".format(config.lot_sim_cap_override))


@sims4.commands.Command("otter.spawn", command_type=sims4.commands.CommandType.Live)
def cmd_otter_spawn(count: int = 1, _connection=None):
    output = sims4.commands.CheatOutput(_connection)
    spawned, msg = force_spawn_customers(max(1, min(10, int(count))))
    push_hud_state_now()
    output(msg)


@sims4.commands.Command("otter.status", command_type=sims4.commands.CommandType.Live)
def cmd_otter_status(_connection=None):
    output = sims4.commands.CheatOutput(_connection)
    snap = collect_lot_snapshot()
    output(
        "{} ({}) | Customers: {}/{} | Employees: {}/{} | Sims: {}/{} | Mult: {:.2f}x".format(
            snap["business_name"] or snap["lot_name"],
            snap["business_type"],
            snap["customers_active"],
            snap["customers_target"],
            snap["employees_on_duty"],
            snap["employees_hired"],
            snap["total_sims_on_lot"],
            snap["lot_sim_cap"],
            snap["customer_multiplier"],
        )
    )
    show_status_report()


@sims4.commands.Command("otter.hud", command_type=sims4.commands.CommandType.Live)
def cmd_otter_hud(_connection=None):
    output = sims4.commands.CheatOutput(_connection)
    config.hud_enabled = not config.hud_enabled
    if config.hud_enabled:
        launch_overlay_hud()
        output("Floating Overlay HUD: ON (auto-launched).")
    else:
        close_overlay_hud()
        output("Floating Overlay HUD: OFF (closed).")


@sims4.commands.Command("otter.diag", command_type=sims4.commands.CommandType.Live)
def cmd_otter_diag(_connection=None):
    output = sims4.commands.CheatOutput(_connection)
    rep = run_customer_diagnostics()
    output(
        "Diag saved! OnLot={} OffLot={} AutoQ={} SpawnQ={} BouncerUnf={} States={}".format(
            rep["on_lot_npcs"],
            rep["off_lot_npcs"],
            rep["autonomy_queue_len"],
            rep["spawner_queue_len"],
            rep["bouncer_unfulfilled_count"],
            rep["state_counts"],
        )
    )


@sims4.commands.Command("otter.unstick", command_type=sims4.commands.CommandType.Live)
def cmd_otter_unstick(_connection=None):
    output = sims4.commands.CheatOutput(_connection)
    cnt = unstick_waiting_customers(immediate=True)
    push_hud_state_now()
    output("Sent {} waiting customer(s) straight into the business!".format(cnt))


@sims4.commands.Command("otter.drive", command_type=sims4.commands.CommandType.Live)
def cmd_otter_drive(_connection=None):
    output = sims4.commands.CheatOutput(_connection)
    ok, msg = toggle_driving()
    output(msg)


@sims4.commands.Command("otter.car", command_type=sims4.commands.CommandType.Live)
def cmd_otter_car(action: str = None, _connection=None):
    output = sims4.commands.CheatOutput(_connection)
    action = (action or "status").strip().lower()
    if action in ("status", "list", "info"):
        output(get_car_summary_text().replace("\n", " | "))
    elif action in ("spawn", "summon"):
        ok, msg = spawn_car_near_sim()
        output(msg)
    elif action in ("travel", "world", "drive"):
        ok, msg = drive_to_world()
        output(msg)
    else:
        output("Usage: otter.car [status|spawn|travel]  (also: otter.drive, otter.carspeed <1-8>)")


@sims4.commands.Command("otter.carspeed", command_type=sims4.commands.CommandType.Live)
def cmd_otter_carspeed(value: float = None, _connection=None):
    output = sims4.commands.CheatOutput(_connection)
    if value is None:
        output("Car speed multiplier: {:.2f}x".format(config.car_speed_multiplier))
        return
    config.car_speed_multiplier = value
    output("Car speed multiplier set to {:.2f}x.".format(config.car_speed_multiplier))
