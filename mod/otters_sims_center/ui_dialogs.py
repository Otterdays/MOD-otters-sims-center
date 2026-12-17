"""MCCC-style interactive menus and dialogs for Otter's Sims Center (Python 3.7)."""

import services
from sims4.collections import make_immutable_slots_class
from sims4.localization import LocalizationHelperTuning
from ui.ui_dialog_generic import UiDialogTextInputOkCancel
from ui.ui_dialog_notification import UiDialogNotification
from ui.ui_dialog_picker import ObjectPickerRow, UiObjectPicker
from ui.ui_text_input import UiTextInput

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
from otters_sims_center.injector import log_error


def _raw(text):
    return LocalizationHelperTuning.get_raw_text(str(text))


def _raw_fn(text):
    return lambda *_, **__: LocalizationHelperTuning.get_raw_text(str(text))


def _get_active_sim_info():
    try:
        return services.active_sim_info()
    except Exception:
        return None


def show_notification(title, text):
    """Display a clean in-game notification wall message."""
    try:
        sim_info = _get_active_sim_info()
        notif = UiDialogNotification.TunableFactory().default(
            sim_info,
            title=_raw_fn(title),
            text=_raw_fn(text),
        )
        notif.show_dialog()
    except Exception as e:
        log_error("Failed to show notification", e)


def _build_picker(title, description, rows, on_selected):
    """Build and show an MCCC-style list picker dialog."""
    try:
        sim_info = _get_active_sim_info()
        dialog = UiObjectPicker.TunableFactory().default(
            sim_info,
            title=_raw_fn(title),
            text=_raw_fn(description),
            min_selectable=1,
            max_selectable=1,
            picker_type=UiObjectPicker.UiObjectPickerObjectPickerType.OBJECT,
        )
        for idx, (label, desc, tag) in enumerate(rows):
            dialog.add_row(
                ObjectPickerRow(
                    option_id=idx,
                    name=_raw(label),
                    row_description=_raw(desc),
                    tag=tag,
                )
            )

        def _callback(dlg):
            try:
                if not dlg.accepted:
                    return
                tags = dlg.get_result_tags()
                if tags:
                    on_selected(tags[0])
            except Exception as exc:
                log_error("Picker callback error", exc)

        dialog.add_listener(_callback)
        dialog.show_dialog()
    except Exception as e:
        log_error("Failed to open picker dialog: {}".format(title), e)


def _open_text_input(title, description, initial_value, on_submit):
    """Open a clean OK/Cancel text input dialog in pure Python."""
    try:
        sim_info = _get_active_sim_info()
        text_input = UiTextInput.TunableFactory().default(
            default_text=_raw_fn(initial_value),
            initial_value=_raw_fn(initial_value),
            check_profanity=False,
        )
        TextInputsContainer = make_immutable_slots_class(["value"])
        text_inputs = TextInputsContainer({"value": text_input})

        dialog = UiDialogTextInputOkCancel.TunableFactory().default(
            sim_info,
            title=_raw_fn(title),
            text=_raw_fn(description),
            text_inputs=text_inputs,
        )

        def _callback(dlg):
            try:
                if not dlg.accepted:
                    return
                raw_val = dlg.text_input_responses.get("value", "")
                on_submit(str(raw_val).strip())
            except Exception as exc:
                log_error("Text input callback error", exc)

        dialog.add_listener(_callback)
        dialog.show_dialog()
    except Exception as e:
        log_error("Failed to open text input dialog", e)
        show_notification(
            "Otter's Center",
            "Could not open text box. You can also use cheat: otter.mult <number>",
        )


def _format_cap_label():
    setting = config.lot_sim_cap_override
    eff = config.get_effective_lot_cap_override()
    if setting == -1:
        return "Vanilla (20)"
    if setting == 0:
        return "Auto ({})".format(eff if eff is not None else 20)
    return "Custom ({})".format(setting)


def open_main_menu():
    """Open the root Otter's Center menu (triggered by clicking the ground bubble)."""
    snap = collect_lot_snapshot()
    mult = config.customer_multiplier
    cust_str = "{} / {}".format(snap["customers_active"], snap["customers_target"])
    emp_str = "{} on duty ({} hired)".format(snap["employees_on_duty"], snap["employees_hired"])
    header = (
        "{lot} ({btype})  |  Customers: {cust}  |  Employees: {emp}\n"
        "Total Sims on Lot: {tot} / {cap}  |  Multiplier: {mult:.2f}x"
    ).format(
        lot=snap["business_name"] or snap["lot_name"],
        btype=snap["business_type"],
        cust=cust_str,
        emp=emp_str,
        tot=snap["total_sims_on_lot"],
        cap=snap["lot_sim_cap"],
        mult=mult,
    )

    rows = [
        (
            "Customer Multiplier  [{:.2f}x]".format(mult),
            "Change how many customers / gym visitors spawn on the fly (presets or custom number).",
            "menu_multiplier",
        ),
        (
            "Force Spawn Customers / Visitors",
            "Immediately call 1, 3, or 5 new customers/visitors to the lot right now.",
            "menu_spawn",
        ),
        (
            "Lot Sim Cap Override  [{}]".format(_format_cap_label()),
            "Raise Sims 4's default 20-Sim lot cap so higher multipliers aren't blocked.",
            "menu_cap",
        ),
        (
            "Store & Lot Status Report",
            "Show a full breakdown of customers, employees, revenue, and lot population.",
            "action_status",
        ),
        (
            "Apply to Regular Venues (Gym, Park, Bar)  [{}]".format(
                "ON" if config.apply_to_venues else "OFF"
            ),
            "Toggle whether the multiplier also boosts crowds on non-business venues like Gyms.",
            "toggle_venues",
        ),
        (
            "Burst Spawning  [{}]".format("ON" if config.burst_spawn else "OFF"),
            "Spawn multiple customers per tick when multiplier > 1.0x so the store fills up faster.",
            "toggle_burst",
        ),
        (
            "Fast-Track Stuck Entry  [{}]".format("ON" if config.fast_track_entry else "OFF"),
            "Auto-unstick Small Business customers jammed off-lot waiting for check-in/kiosk.",
            "toggle_fast_track",
        ),
        (
            "Unstick Waiting Customers Now",
            "Immediately move any customers hanging near spawn straight into the business.",
            "action_unstick",
        ),
        (
            "Floating Overlay HUD  [{}]".format("ON" if config.hud_enabled else "OFF"),
            "Auto-launch or hide the live floating HUD (no external steps needed).",
            "toggle_hud",
        ),
        (
            "Car & Driving (Otter's Ride)",
            "Drive a car around the world, change speed, spawn a car, or travel to another world.",
            "menu_car",
        ),
        (
            "Diagnose Stuck Customers (Dump Snapshot)",
            "Inspect why spawned NPCs are hanging near spawn (writes diagnostics.json).",
            "action_diag",
        ),
    ]

    def _on_pick(tag):
        if tag == "menu_multiplier":
            open_multiplier_menu()
        elif tag == "menu_spawn":
            open_spawn_menu()
        elif tag == "menu_cap":
            open_lot_cap_menu()
        elif tag == "action_status":
            show_status_report()
        elif tag == "toggle_venues":
            config.apply_to_venues = not config.apply_to_venues
            trigger_immediate_customer_refresh()
            push_hud_state_now()
            open_main_menu()
        elif tag == "toggle_burst":
            config.burst_spawn = not config.burst_spawn
            push_hud_state_now()
            open_main_menu()
        elif tag == "toggle_fast_track":
            config.fast_track_entry = not config.fast_track_entry
            if config.fast_track_entry:
                unstick_waiting_customers(immediate=True)
            open_main_menu()
        elif tag == "action_unstick":
            cnt = unstick_waiting_customers(immediate=True)
            push_hud_state_now()
            show_notification(
                "Otter's Center",
                "Sent {} waiting customer(s) straight into the business!".format(cnt),
            )
        elif tag == "toggle_hud":
            config.hud_enabled = not config.hud_enabled
            if config.hud_enabled:
                launch_overlay_hud()
            else:
                close_overlay_hud()
            open_main_menu()
        elif tag == "menu_car":
            open_car_menu()
        elif tag == "action_diag":
            rep = run_customer_diagnostics()
            top_states = sorted(
                rep.get("state_counts", {}).items(), key=lambda kv: kv[1], reverse=True
            )[:4]
            st_str = ", ".join("{}={}".format(k, v) for k, v in top_states) or "none"
            show_notification(
                "Otter's Center — Diagnostics Saved",
                "NPCs On Lot: {} | Off Lot (near spawn): {}\n"
                "Autonomy Queue: {} | Spawner Queue: {} | Bouncer Unfulfilled: {}\n"
                "Top States: {}\nSaved full dump to diagnostics.json!".format(
                    rep["on_lot_npcs"],
                    rep["off_lot_npcs"],
                    rep["autonomy_queue_len"],
                    rep["spawner_queue_len"],
                    rep["bouncer_unfulfilled_count"],
                    st_str,
                ),
            )

    _build_picker("Otter's Center", header, rows, _on_pick)


def open_multiplier_menu():
    """Choose a customer multiplier preset or type a custom value."""
    cur = config.customer_multiplier
    presets = [
        (0.0, "0.0x — Pause New Customers (No new spawns)"),
        (0.5, "0.5x — Half Crowd (Quiet / Chill)"),
        (1.0, "1.0x — Vanilla Default"),
        (1.5, "1.5x — Busy"),
        (2.0, "2.0x — Double Customers"),
        (3.0, "3.0x — Packed House"),
        (4.0, "4.0x — Rush Hour (4x)"),
        (5.0, "5.0x — Mega Crowd (5x)"),
    ]
    rows = [
        (
            "Enter Custom Multiplier...",
            "Type any value from 0.0 to 10.0 (e.g. 2.5).",
            "custom",
        )
    ]
    for val, desc in presets:
        marker = "  [ACTIVE]" if abs(cur - val) < 0.01 else ""
        rows.append(("{:.1f}x{}".format(val, marker), desc, val))
    rows.append(("< Back to Otter's Center", "Return to main menu.", "back"))

    def _on_pick(tag):
        if tag == "back":
            open_main_menu()
            return
        if tag == "custom":
            _open_text_input(
                "Custom Customer Multiplier",
                "Enter a multiplier between 0.0 and 10.0 (current: {:.2f}):".format(cur),
                "{:.2f}".format(cur),
                _apply_custom_multiplier,
            )
            return
        config.customer_multiplier = float(tag)
        trigger_immediate_customer_refresh()
        push_hud_state_now()
        show_notification(
            "Otter's Center",
            "Customer Multiplier set to {:.2f}x (Lot Cap: {}).".format(
                config.customer_multiplier, _format_cap_label()
            ),
        )

    _build_picker(
        "Customer Multiplier",
        "Current Multiplier: {:.2f}x. Changes apply immediately!".format(cur),
        rows,
        _on_pick,
    )


def _apply_custom_multiplier(raw_text):
    try:
        val = float(raw_text.replace("x", "").replace("X", "").strip())
    except Exception:
        show_notification("Otter's Center", "Invalid number: '{}'. Try e.g. 2.5".format(raw_text))
        return
    config.customer_multiplier = val
    trigger_immediate_customer_refresh()
    push_hud_state_now()
    show_notification(
        "Otter's Center",
        "Customer Multiplier set to {:.2f}x (Lot Cap: {}).".format(
            config.customer_multiplier, _format_cap_label()
        ),
    )


def open_spawn_menu():
    """Force-spawn 1, 3, or 5 customers/visitors right now."""
    rows = [
        ("Spawn +1 Customer / Visitor", "Immediately summon 1 customer or venue visitor.", 1),
        ("Spawn +3 Customers / Visitors", "Immediately summon 3 customers or venue visitors.", 3),
        ("Spawn +5 Customers / Visitors", "Immediately summon 5 customers or venue visitors.", 5),
        ("< Back to Otter's Center", "Return to main menu.", "back"),
    ]

    def _on_pick(tag):
        if tag == "back":
            open_main_menu()
            return
        spawned, msg = force_spawn_customers(int(tag))
        push_hud_state_now()
        show_notification("Otter's Center", msg)

    _build_picker(
        "Force Spawn Customers",
        "Call new customers (for open Small Business / Retail) or visitors (for Gyms & Venues).",
        rows,
        _on_pick,
    )


def open_lot_cap_menu():
    """Configure the SimSpawnerService NPC soft cap override."""
    cur = config.lot_sim_cap_override
    options = [
        (0, "Auto-Scale with Multiplier (Recommended)", "Vanilla 20 at 1x, scales up to 80 at 4x+."),
        (-1, "Vanilla Default (20 Sims)", "Do not override Sims 4's built-in lot cap."),
        (30, "30 Sims Max", "Lightly crowded lots."),
        (40, "40 Sims Max", "Busy gym / store crowd."),
        (60, "60 Sims Max", "Heavy crowd (requires good CPU)."),
        (80, "80 Sims Max", "Massive crowd (performance warning)."),
    ]
    rows = []
    for val, label, desc in options:
        marker = "  [ACTIVE]" if cur == val else ""
        rows.append((label + marker, desc, val))
    rows.append(("< Back to Otter's Center", "Return to main menu.", "back"))

    def _on_pick(tag):
        if tag == "back":
            open_main_menu()
            return
        config.lot_sim_cap_override = int(tag)
        apply_lot_sim_cap()
        push_hud_state_now()
        show_notification(
            "Otter's Center",
            "Lot Sim Cap set to {}.".format(_format_cap_label()),
        )

    _build_picker(
        "Lot Sim Cap Override",
        "Current Setting: {}. Sims 4 defaults to 20 Sims per lot.".format(_format_cap_label()),
        rows,
        _on_pick,
    )


def show_status_report():
    """Show a rich in-game notification with the full store & lot snapshot."""
    snap = collect_lot_snapshot()
    status_badge = "OPEN" if snap["is_open"] else "CLOSED"
    lines = [
        "Lot: {} ({}) [{}]".format(
            snap["business_name"] or snap["lot_name"],
            snap["business_type"],
            status_badge,
        ),
        "Customers / Visitors: {} active (Target: {}, Base: {})".format(
            snap["customers_active"],
            snap["customers_target"],
            snap["customers_base_target"],
        ),
        "Employees / Staff: {} on duty ({} hired)".format(
            snap["employees_on_duty"], snap["employees_hired"]
        ),
        "Total Sims on Lot: {} / {} cap ({} Household, {} NPCs)".format(
            snap["total_sims_on_lot"],
            snap["lot_sim_cap"],
            snap["household_on_lot"],
            snap["npcs_on_lot"],
        ),
        "Customer Multiplier: {:.2f}x".format(snap["customer_multiplier"]),
    ]
    if snap["is_business"]:
        lines.append(
            "Session Served: {}  |  Daily Revenue: ${:,}  |  Net Profit: ${:,}".format(
                snap["customers_served_session"],
                snap["daily_revenue"],
                snap["daily_profit"],
            )
        )
    show_notification("Otter's Center — Store Status", "\n".join(lines))


def open_car_menu():
    """Otter's Ride: drive / speed / spawn / travel controls."""
    from otters_sims_center import driving

    driving_now = driving._state.active
    rows = [
        (
            "Stop Driving" if driving_now else "Start Driving",
            "Toggle Otter's Ride on the nearest car. While driving, the car follows your Sim - "
            "click the ground / queue interactions to steer around the world.",
            "toggle_drive",
        ),
        (
            "Car Speed  [{:.1f}x]".format(config.car_speed_multiplier),
            "How much faster your Sim moves while driving.",
            "menu_car_speed",
        ),
        (
            "Spawn Car Nearby",
            "Try to create a car object next to your active Sim (if the game has car tunings).",
            "spawn_car",
        ),
        (
            "Drive to Another World...",
            "Open the game's Travel flow; a car is re-spawned near your Sim after arrival.",
            "travel_world",
        ),
        (
            "Car Status",
            "List cars found on the lot and whether a drive is active.",
            "car_status",
        ),
        (
            "< Back to Otter's Center",
            "Return to the main menu.",
            "back",
        ),
    ]

    def _on_pick(tag):
        if tag == "back":
            open_main_menu()
            return
        if tag == "toggle_drive":
            ok, msg = toggle_driving()
            show_notification("Otter's Ride", msg)
        elif tag == "menu_car_speed":
            open_car_speed_menu()
            return
        elif tag == "spawn_car":
            ok, msg = spawn_car_near_sim()
            show_notification("Otter's Ride", msg)
        elif tag == "travel_world":
            ok, msg = drive_to_world()
            show_notification("Otter's Ride", msg)
        elif tag == "car_status":
            show_notification("Otter's Ride — Status", get_car_summary_text())
        open_car_menu()

    _build_picker(
        "Otter's Ride (Car)",
        "Drive around the world with the car following your Sim.",
        rows,
        _on_pick,
    )


def open_car_speed_menu():
    """Pick the Otter's Ride speed multiplier."""
    cur = config.car_speed_multiplier
    presets = [
        (1.0, "1.0x - Normal walking speed"),
        (2.0, "2.0x - Jogging"),
        (3.0, "3.0x - City driving (default)"),
        (5.0, "5.0x - Highway"),
        (8.0, "8.0x - Full send"),
    ]
    rows = []
    for val, desc in presets:
        marker = "  [ACTIVE]" if abs(cur - val) < 0.01 else ""
        rows.append(("{:.1f}x{}".format(val, marker), desc, val))
    rows.append(("< Back to Car Menu", "Return to the car menu.", "back"))

    def _on_pick(tag):
        if tag == "back":
            open_car_menu()
            return
        config.car_speed_multiplier = float(tag)
        show_notification(
            "Otter's Ride",
            "Car speed set to {:.1f}x.".format(config.car_speed_multiplier),
        )

    _build_picker("Otter's Ride — Speed", "Current: {:.1f}x".format(cur), rows, _on_pick)
