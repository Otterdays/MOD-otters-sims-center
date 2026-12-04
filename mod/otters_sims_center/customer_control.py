"""Customer multiplier, lot sim cap override, force spawning, and live lot metrics (Python 3.7).

Supports:
- Small Businesses (Businesses & Hobbies, EP18)
- Retail Stores (Get to Work, EP01)
- Restaurants (Dine Out, GP03)
- Regular Venues (Gym, Park, Bar, Lounge, Library, Cafe, etc. via SituationShifts)
"""

import json
import math
import os
import time

import services
from otters_sims_center.config import config
from otters_sims_center.injector import get_data_dir, inject_to, log_error, log_info

_HOOKS_INSTALLED = False
_STUCK_ENTRY_FIRST_SEEN = {}  # sim_id -> unix timestamp when first seen idle off-lot in ConsiderVisit/CheckIn


def _is_sim_idle_standing(sim):
    """Return True if the Sim has no active routing/object interaction (only sim-stand / stand_Passive)."""
    try:
        idle_names = ("sim-stand", "stand_Passive", "sim_stand")
        for si in sim.si_state:
            name = type(si).__name__
            if name not in idle_names:
                return False
        for qi in sim.queue:
            name = type(qi).__name__
            if name not in idle_names:
                return False
        return True
    except Exception:
        return False


def _charge_entry_fee_if_applicable(business_manager, sim):
    """If the Small Business uses ENTRY_FEE attendance mode, charge the entry fee cleanly."""
    try:
        income_data = getattr(business_manager, "small_business_income_data", None)
        if income_data is None:
            return
        sale_mode = getattr(income_data, "attendance_sale_mode", None)
        if sale_mode is None or getattr(sale_mode, "name", "") != "ENTRY_FEE":
            return
        fee = int(income_data.get_entry_fee() or 0)
        if fee <= 0:
            return
        if hasattr(business_manager, "modify_funds"):
            business_manager.modify_funds(fee, from_item_sold=False)
        if hasattr(income_data, "register_payment"):
            income_data.register_payment(fee, sale_mode, sim.sim_id)
    except Exception as e:
        log_error("Non-fatal error charging fast-track entry fee", e)


def unstick_waiting_customers(immediate=False, min_stuck_seconds=6.0):
    """Advance Small Business customers jammed off-lot in _ConsiderVisit/_CheckIn into _BusinessVisit.

    This resolves the Ticket Kiosk / entry sign bottleneck when high customer multipliers spawn
    many customers simultaneously and leave them standing idle at the spawn point.
    """
    if not immediate and not config.fast_track_entry:
        return 0

    unstuck = 0
    try:
        zone = services.current_zone()
        if zone is None or not getattr(zone, "is_zone_running", False):
            _STUCK_ENTRY_FIRST_SEEN.clear()
            return 0

        bm = _get_active_business_manager()
        if bm is None or not getattr(bm, "is_open", False):
            _STUCK_ENTRY_FIRST_SEEN.clear()
            return 0

        sit_mgr = services.get_zone_situation_manager()
        if sit_mgr is None:
            return 0

        now = time.time()
        seen_now = set()

        for sit in list(sit_mgr.running_situations()):
            if not hasattr(sit, "business_visit_state") or not hasattr(sit, "_change_state"):
                continue
            cur_state = getattr(sit, "_cur_state", None)
            if cur_state is None:
                continue
            state_name = type(cur_state).__name__
            if state_name not in ("_ConsiderVisit", "_CheckIn"):
                continue

            # Find the instanced guest Sim(s) in this customer situation
            sims = list(sit.all_sims_in_situation_gen())
            if not sims:
                continue

            for sim in sims:
                sim_id = getattr(sim, "sim_id", 0)
                if not sim_id:
                    continue
                is_off_lot = False
                try:
                    is_off_lot = not bool(sim.is_on_active_lot())
                except Exception:
                    pass

                if not immediate:
                    if not is_off_lot or not _is_sim_idle_standing(sim):
                        continue
                    seen_now.add(sim_id)
                    first_ts = _STUCK_ENTRY_FIRST_SEEN.get(sim_id)
                    if first_ts is None:
                        _STUCK_ENTRY_FIRST_SEEN[sim_id] = now
                        continue
                    if (now - first_ts) < float(min_stuck_seconds):
                        continue

                # Fast-track this jammed customer straight into _BusinessVisit!
                try:
                    _charge_entry_fee_if_applicable(bm, sim)
                    sit._change_state(sit.business_visit_state())
                    if hasattr(sim, "run_full_autonomy_next_ping"):
                        sim.run_full_autonomy_next_ping()
                    _STUCK_ENTRY_FIRST_SEEN.pop(sim_id, None)
                    unstuck += 1
                    break  # One state change covers the situation
                except Exception as exc:
                    log_error("Failed to fast-track stuck customer {}".format(sim), exc)

        # Prune Sims no longer stuck
        for stale_id in list(_STUCK_ENTRY_FIRST_SEEN.keys()):
            if stale_id not in seen_now:
                _STUCK_ENTRY_FIRST_SEEN.pop(stale_id, None)

        if unstuck > 0:
            log_info("Fast-tracked {} jammed Small Business customer(s) into _BusinessVisit.".format(unstuck))
    except Exception as e:
        log_error("Error in unstick_waiting_customers", e)

    return unstuck


def _scale_count(base_count):
    mult = config.customer_multiplier
    if mult <= 0.0:
        return 0
    if abs(mult - 1.0) < 0.001:
        return int(base_count)
    scaled = int(round(float(base_count) * mult))
    if base_count > 0 and scaled == 0 and mult > 0.0:
        return 1
    return max(0, scaled)


def apply_lot_sim_cap():
    """Apply configured NPC soft cap override to SimSpawnerService."""
    try:
        spawner = services.sim_spawner_service()
        if spawner is None:
            return
        override = config.get_effective_lot_cap_override()
        spawner.set_npc_soft_cap_override(override)
    except Exception as e:
        log_error("Failed to apply lot sim cap override", e)


def _get_active_zone_director():
    try:
        venue_service = services.venue_service()
        if venue_service is not None:
            return venue_service.get_zone_director()
    except Exception:
        pass
    return None


def _get_active_business_manager():
    try:
        bservice = services.business_service()
        if bservice is not None:
            bm = bservice.get_business_manager_for_zone()
            if bm is not None:
                return bm
    except Exception:
        pass
    try:
        zd = _get_active_zone_director()
        if zd is not None:
            bm = getattr(zd, "business_manager", None)
            if bm is None:
                bm = getattr(zd, "_business_manager", None)
            return bm
    except Exception:
        pass
    return None


def _is_residential_zone():
    try:
        venue_service = services.venue_service()
        if venue_service is not None:
            active_venue = venue_service.active_venue
            if active_venue is not None:
                if getattr(active_venue, "is_residential", False):
                    return True
                name = str(getattr(active_venue, "__name__", "")).lower()
                if "residential" in name and "business" not in name:
                    return True
    except Exception:
        pass
    return False


def _is_employee_or_staff_shift(situation_shift):
    """Heuristic to avoid multiplying NPC staff (bartenders, trainers, hosts, librarians)."""
    try:
        shift_curve = getattr(situation_shift, "shift_curve", None)
        if shift_curve is None:
            return False
        # Inspect tuned situations on the shift curve if available
        shifts = getattr(shift_curve, "shifts", None) or getattr(shift_curve, "_shifts", None)
        staff_keywords = (
            "bartender",
            "mixologist",
            "trainer",
            "librarian",
            "barista",
            "vendor",
            "staff",
            "employee",
            "host",
            "chef",
            "waitstaff",
            "maid",
            "massage",
            "instructor",
            "yoga_instructor",
            "dj",
            "bouncer",
            "paparazzi",
            "security",
            "principal",
            "teacher",
            "janitor",
            "cafeteria",
        )
        if shifts:
            total = 0
            staff_hits = 0
            for sh in shifts:
                sits = getattr(sh, "situations", None) or ()
                for entry in sits:
                    sit = getattr(entry, "situation", entry)
                    sname = str(getattr(sit, "__name__", "")).lower()
                    if sname:
                        total += 1
                        if any(kw in sname for kw in staff_keywords):
                            staff_hits += 1
            if total > 0 and staff_hits == total:
                return True
    except Exception:
        pass
    return False


def trigger_immediate_customer_refresh():
    """Apply cap override and immediately kick customer/visitor spawn routines."""
    apply_lot_sim_cap()
    zd = _get_active_zone_director()
    if zd is None:
        return
    try:
        # Business zone director (Small Business / Retail / Restaurant)
        bm = _get_active_business_manager()
        if bm is not None and getattr(bm, "is_open", False):
            if hasattr(zd, "_on_customer_situation_request"):
                zd._on_customer_situation_request()
    except Exception as e:
        log_error("Error refreshing business customers", e)

    try:
        # Regular venue SituationShifts (e.g. standard Gym venue)
        if config.apply_to_venues and not _is_residential_zone():
            shifts_obj = getattr(zd, "_situation_shifts", None)
            if shifts_obj is None:
                shifts_obj = getattr(zd, "situation_shifts", None)
            if shifts_obj is not None and hasattr(shifts_obj, "_situation_shift_ideal_situations"):
                shifts_obj._situation_shift_ideal_situations.clear()
                if hasattr(shifts_obj, "handle_situation_shift_churn"):
                    for sh in getattr(shifts_obj, "situation_shifts", ()):
                        try:
                            shifts_obj.handle_situation_shift_churn(sh)
                        except TypeError:
                            shifts_obj.handle_situation_shift_churn(sh, False)
                        except Exception:
                            pass
    except Exception as e:
        log_error("Error refreshing venue shifts", e)


def force_spawn_customers(count=1):
    """Force-spawn `count` customers/visitors right now on the active business or venue lot."""
    apply_lot_sim_cap()
    zd = _get_active_zone_director()
    if zd is None:
        return 0, "No active zone director found."

    spawned = 0
    bm = _get_active_business_manager()

    # 1. Small Business (EP18)
    if hasattr(zd, "customer_situation_type_curve") and hasattr(zd, "start_customer_situation"):
        if bm is not None and not getattr(bm, "is_open", False):
            return 0, "Business is currently closed. Open the business first!"
        for _ in range(int(count)):
            try:
                sit, params = zd.customer_situation_type_curve.get_situation_and_params()
                if sit is not None:
                    sid = zd.start_customer_situation(sit, create_params=params)
                    if sid is not None:
                        spawned += 1
            except Exception as e:
                log_error("Small business force spawn failed", e)
        return spawned, "Requested {} customer(s) for Small Business.".format(spawned)

    # 2. Retail (EP01)
    if hasattr(zd, "_get_valid_customer_situations") and hasattr(zd, "start_customer_situation") and bm is not None:
        if not getattr(bm, "is_open", False):
            return 0, "Retail store is currently closed. Open the store first!"
        try:
            from sims4.random import weighted_random_item

            valid = zd._get_valid_customer_situations(bm)
            if not valid:
                return 0, "No valid retail customer situations available."
            for _ in range(int(count)):
                sit = weighted_random_item(valid)
                if sit is not None:
                    sid = zd.start_customer_situation(sit)
                    if sid is not None:
                        spawned += 1
        except Exception as e:
            log_error("Retail force spawn failed", e)
        return spawned, "Requested {} customer(s) for Retail store.".format(spawned)

    # 3. Regular Venue (e.g. Gym!) via SituationShifts
    shifts_obj = getattr(zd, "_situation_shifts", None)
    if shifts_obj is None:
        shifts_obj = getattr(zd, "situation_shifts", None)
    if shifts_obj is not None and hasattr(shifts_obj, "situation_shifts"):
        for sh in getattr(shifts_obj, "situation_shifts", ()):
            if _is_employee_or_staff_shift(sh):
                continue
            curve = getattr(sh, "shift_curve", None)
            if curve is None or not hasattr(curve, "get_situation_and_params"):
                continue
            for _ in range(int(count)):
                try:
                    sit, params = curve.get_situation_and_params()
                    if sit is not None and hasattr(shifts_obj, "_create_situation_with_params"):
                        sid = shifts_obj._create_situation_with_params(sit, params)
                        if sid is not None:
                            sids = shifts_obj._situation_shifts_to_situation_ids.setdefault(sh, [])
                            sids.append(sid)
                            spawned += 1
                except Exception as e:
                    log_error("Venue force spawn failed", e)
            if spawned > 0:
                break
        if spawned > 0:
            return spawned, "Requested {} visitor(s) for this venue.".format(spawned)

    return 0, "This lot does not support customer/visitor spawning."


def collect_lot_snapshot():
    """Gather real-time counts of customers, employees, Sims on lot, business info, and config."""
    snapshot = {
        "timestamp": time.time(),
        "in_live_mode": False,
        "lot_name": "Main Menu / Loading",
        "venue_name": "",
        "business_name": "",
        "business_type": "NONE",
        "is_business": False,
        "is_open": False,
        "customers_active": 0,
        "customers_target": 0,
        "customers_base_target": 0,
        "customers_served_session": 0,
        "employees_on_duty": 0,
        "employees_hired": 0,
        "household_on_lot": 0,
        "npcs_on_lot": 0,
        "npcs_leaving": 0,
        "total_sims_on_lot": 0,
        "lot_sim_cap": 20,
        "lot_sim_cap_setting": config.lot_sim_cap_override,
        "customer_multiplier": config.customer_multiplier,
        "apply_to_venues": config.apply_to_venues,
        "burst_spawn": config.burst_spawn,
        "daily_revenue": 0,
        "daily_profit": 0,
        "business_funds": 0,
        "minutes_open": 0,
        "sim_time": "",
    }

    try:
        zone = services.current_zone()
        if zone is None or not getattr(zone, "is_zone_running", False):
            return snapshot
        snapshot["in_live_mode"] = True

        # Lot name
        try:
            persistence = services.get_persistence_service()
            if persistence is not None:
                zd_proto = persistence.get_zone_proto_buff(zone.id)
                if zd_proto is not None and getattr(zd_proto, "name", ""):
                    snapshot["lot_name"] = zd_proto.name
        except Exception:
            pass

        # Sim clock
        try:
            now = services.time_service().sim_now
            day_names = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
            day_idx = int(now.day()) % 7
            hour = int(now.hour())
            minute = int(now.minute())
            ampm = "AM" if hour < 12 else "PM"
            h12 = hour % 12
            if h12 == 0:
                h12 = 12
            snapshot["sim_time"] = "{} {}:{:02d} {}".format(day_names[day_idx], h12, minute, ampm)
        except Exception:
            pass

        # Venue name
        try:
            vs = services.venue_service()
            if vs is not None and vs.active_venue is not None:
                vname = getattr(vs.active_venue, "__name__", "")
                vname = vname.replace("venue_", "").replace("_", " ").title()
                snapshot["venue_name"] = vname
        except Exception:
            pass

        # Total Sims on lot & household vs NPC
        active_hh = services.active_household()
        active_hh_id = active_hh.id if active_hh is not None else 0
        sim_info_mgr = services.sim_info_manager()
        total_instanced = 0
        hh_instanced = 0
        if sim_info_mgr is not None:
            for sim in sim_info_mgr.instanced_sims_gen():
                total_instanced += 1
                if getattr(sim, "household_id", 0) == active_hh_id:
                    hh_instanced += 1
        snapshot["total_sims_on_lot"] = total_instanced
        snapshot["household_on_lot"] = hh_instanced
        snapshot["npcs_on_lot"] = max(0, total_instanced - hh_instanced)

        # Spawner service cap info
        try:
            spawner = services.sim_spawner_service()
            if spawner is not None:
                hh_size = active_hh.household_size if active_hh is not None else 0
                raw_cap = spawner._npc_soft_cap_override
                if raw_cap is None:
                    raw_cap = getattr(spawner, "NPC_SOFT_CAP", 20)
                snapshot["lot_sim_cap"] = int(raw_cap)
                snapshot["npcs_leaving"] = int(getattr(spawner, "number_of_npcs_leaving", 0))
                # Keep npcs_on_lot consistent if spawner reports it
                if snapshot["npcs_on_lot"] == 0:
                    snapshot["npcs_on_lot"] = int(getattr(spawner, "number_of_npcs_instantiated", 0))
        except Exception:
            pass

        zd = _get_active_zone_director()
        bm = _get_active_business_manager()
        sit_mgr = services.get_zone_situation_manager()

        if bm is not None:
            snapshot["is_business"] = True
            btype = getattr(bm, "business_type", None)
            snapshot["business_type"] = getattr(btype, "name", str(btype)) if btype is not None else "BUSINESS"
            snapshot["is_open"] = bool(getattr(bm, "is_open", False))

            # Business name (SmallBusinessManager has .name)
            bname = getattr(bm, "name", "")
            if bname:
                snapshot["business_name"] = str(bname)
            else:
                snapshot["business_name"] = snapshot["lot_name"]

            # Financials & open time
            try:
                snapshot["daily_revenue"] = int(getattr(bm, "daily_revenue", 0) or 0)
            except Exception:
                pass
            try:
                if hasattr(bm, "get_daily_net_profit"):
                    snapshot["daily_profit"] = int(bm.get_daily_net_profit() or 0)
            except Exception:
                pass
            try:
                funds_obj = getattr(bm, "funds", None)
                if funds_obj is not None:
                    snapshot["business_funds"] = int(getattr(funds_obj, "money", 0) or 0)
            except Exception:
                pass
            try:
                snapshot["minutes_open"] = int(getattr(bm, "minutes_open", 0) or 0)
            except Exception:
                pass

            # Session customers served
            try:
                if hasattr(bm, "get_session_customers_served"):
                    snapshot["customers_served_session"] = int(bm.get_session_customers_served() or 0)
                else:
                    cm = getattr(bm, "_customer_manager", None)
                    if cm is not None:
                        snapshot["customers_served_session"] = int(getattr(cm, "session_customers_served", 0) or 0)
            except Exception:
                pass

            # Employees hired & on duty
            try:
                snapshot["employees_hired"] = int(getattr(bm, "employee_count", 0) or 0)
            except Exception:
                pass

            emp_on_duty = 0
            try:
                if zd is not None and hasattr(zd, "_employee_situation_ids") and sit_mgr is not None:
                    seen_emp_sims = set()
                    emp_map = zd._employee_situation_ids
                    if isinstance(emp_map, dict):
                        for sids in emp_map.values():
                            for sid in sids:
                                sit = sit_mgr.get(sid)
                                if sit is not None:
                                    for s in sit.all_sims_in_situation_gen():
                                        seen_emp_sims.add(s.sim_id)
                    emp_on_duty = len(seen_emp_sims)
            except Exception:
                pass

            if emp_on_duty == 0:
                try:
                    emp_mgr = getattr(bm, "_employee_manager", None)
                    if emp_mgr is not None and hasattr(emp_mgr, "get_employee_sim_infos"):
                        for einfo in emp_mgr.get_employee_sim_infos():
                            if emp_mgr.is_employee_clocked_in(einfo):
                                emp_on_duty += 1
                except Exception:
                    pass
            snapshot["employees_on_duty"] = emp_on_duty

            # Active customers in store
            cust_active = 0
            try:
                if zd is not None and hasattr(zd, "_customer_situation_ids") and sit_mgr is not None:
                    seen_cust = set()
                    for sid in list(zd._customer_situation_ids):
                        sit = sit_mgr.get(sid)
                        if sit is not None:
                            for s in sit.all_sims_in_situation_gen():
                                seen_cust.add(s.sim_id)
                    cust_active = len(seen_cust)
                    # If situations exist and sims are still walking in, show at least situation count
                    valid_sits = sum(1 for sid in list(zd._customer_situation_ids) if sit_mgr.get(sid) is not None)
                    if cust_active == 0 and valid_sits > 0:
                        cust_active = valid_sits
            except Exception:
                pass
            snapshot["customers_active"] = cust_active

            # Target customer cap (base vs multiplied)
            try:
                if zd is not None:
                    if hasattr(zd, "customer_situation_type_curve"):
                        base_cap = int(zd.customer_situation_type_curve.get_desired_sim_count().upper_bound)
                        snapshot["customers_base_target"] = base_cap
                        snapshot["customers_target"] = _scale_count(base_cap)
                    elif hasattr(zd, "customer_count_curb_appeal_curve") and hasattr(bm, "get_curb_appeal"):
                        base_cap = int(round(zd.customer_count_curb_appeal_curve.get(bm.get_curb_appeal())))
                        snapshot["customers_base_target"] = base_cap
                        snapshot["customers_target"] = _scale_count(base_cap)
                    elif hasattr(zd, "_get_ideal_customer_count"):
                        scaled = int(zd._get_ideal_customer_count())
                        snapshot["customers_target"] = scaled
                        mult = config.customer_multiplier
                        snapshot["customers_base_target"] = int(round(scaled / mult)) if mult > 0 else scaled
            except Exception:
                pass
        else:
            # Non-business lot (e.g., regular Gym venue!)
            snapshot["business_name"] = snapshot["lot_name"]
            snapshot["business_type"] = "VENUE"
            snapshot["is_open"] = not _is_residential_zone()

            # Count visitors & venue staff from SituationShifts
            if zd is not None and sit_mgr is not None:
                shifts_obj = getattr(zd, "_situation_shifts", None)
                if shifts_obj is None:
                    shifts_obj = getattr(zd, "situation_shifts", None)
                if shifts_obj is not None and hasattr(shifts_obj, "situation_shifts"):
                    visitors = set()
                    staff = set()
                    base_target = 0
                    for sh in getattr(shifts_obj, "situation_shifts", ()):
                        is_staff = _is_employee_or_staff_shift(sh)
                        sids = shifts_obj._situation_shifts_to_situation_ids.get(sh, ())
                        for sid in sids:
                            sit = sit_mgr.get(sid)
                            if sit is not None:
                                for s in sit.all_sims_in_situation_gen():
                                    if is_staff:
                                        staff.add(s.sim_id)
                                    else:
                                        visitors.add(s.sim_id)
                        if not is_staff:
                            try:
                                curve = getattr(sh, "shift_curve", None)
                                if curve is not None:
                                    base_target += int(curve.get_desired_sim_count().upper_bound)
                            except Exception:
                                pass
                    snapshot["customers_active"] = len(visitors)
                    snapshot["employees_on_duty"] = len(staff)
                    snapshot["employees_hired"] = len(staff)
                    snapshot["customers_base_target"] = base_target
                    snapshot["customers_target"] = _scale_count(base_target) if config.apply_to_venues else base_target

    except Exception as e:
        log_error("Error collecting lot snapshot", e)

    return snapshot


def install_customer_hooks():
    """Install all business + venue customer multiplier hooks safely."""
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return
    _HOOKS_INSTALLED = True

    # 1. Small Business (EP18: Businesses & Hobbies)
    try:
        from business.small_business_zone_director_mixin import SmallBusinessZoneDirectorMixin

        @inject_to(SmallBusinessZoneDirectorMixin, "_get_ideal_customer_count")
        def _osc_sb_ideal_customers(original, self, *args, **kwargs):
            base = original(self, *args, **kwargs)
            return _scale_count(base)

        @inject_to(SmallBusinessZoneDirectorMixin, "_on_customer_situation_request")
        def _osc_sb_customer_request(original, self, *args, **kwargs):
            apply_lot_sim_cap()
            mult = config.customer_multiplier
            if mult <= 0.0:
                return None
            # Vanilla only spawns 1 customer per alarm tick; when burst_spawn is on and mult > 1,
            # allow up to ceil(mult) spawns per tick (capped at 4 per tick to prevent frame spikes).
            burst = 1
            if config.burst_spawn and mult > 1.0:
                burst = min(4, int(math.ceil(mult)))
            result = None
            for _ in range(burst):
                result = original(self, *args, **kwargs)
            return result

        log_info("Installed SmallBusinessZoneDirectorMixin hooks.")
    except Exception as e:
        log_error("Could not hook SmallBusinessZoneDirectorMixin (EP18 may not be loaded)", e)

    # 2. Retail Store (EP01: Get to Work)
    try:
        from retail.retail_zone_director import RetailZoneDirector
        from sims4.random import weighted_random_item

        @inject_to(RetailZoneDirector, "_on_customer_situation_request")
        def _osc_retail_customer_request(original, self, *args, **kwargs):
            apply_lot_sim_cap()
            mult = config.customer_multiplier
            if abs(mult - 1.0) < 0.001:
                return original(self, *args, **kwargs)
            if mult <= 0.0:
                return None
            try:
                self.remove_stale_customer_situations()
                base_desired = self.customer_count_curb_appeal_curve.get(
                    self._business_manager.get_curb_appeal()
                )
                desired = _scale_count(base_desired)
                valid = self._get_valid_customer_situations(self._business_manager)
                if not valid:
                    return None
                # Cap per tick at 6 so we never freeze on huge multipliers
                spawned_this_tick = 0
                while len(self._customer_situation_ids) < desired and spawned_this_tick < 6:
                    sit = weighted_random_item(valid)
                    if sit is None:
                        break
                    self.start_customer_situation(sit)
                    spawned_this_tick += 1
                return None
            except Exception as exc:
                log_error("Retail multiplier hook error; falling back to vanilla", exc)
                return original(self, *args, **kwargs)

        log_info("Installed RetailZoneDirector hooks.")
    except Exception as e:
        log_error("Could not hook RetailZoneDirector", e)

    # 3. Restaurant (GP03: Dine Out)
    try:
        from restaurants.restaurant_zone_director import RestaurantZoneDirector

        @inject_to(RestaurantZoneDirector, "_get_ideal_customer_count")
        def _osc_restaurant_ideal_customers(original, self, *args, **kwargs):
            apply_lot_sim_cap()
            base = original(self, *args, **kwargs)
            return _scale_count(base)

        log_info("Installed RestaurantZoneDirector hooks.")
    except Exception as e:
        log_error("Could not hook RestaurantZoneDirector", e)

    # 4. Regular Venues (Gym, Park, Bar, Lounge, Library, etc.) via SituationShifts
    try:
        from situations.situation_shifts import SituationShifts

        @inject_to(SituationShifts, "handle_situation_shift_churn")
        def _osc_venue_shift_churn(original, self, situation_shift, *args, **kwargs):
            try:
                if (
                    config.apply_to_venues
                    and abs(config.customer_multiplier - 1.0) >= 0.001
                    and not _is_residential_zone()
                    and not _is_employee_or_staff_shift(situation_shift)
                ):
                    apply_lot_sim_cap()
                    curve = getattr(situation_shift, "shift_curve", None)
                    if curve is not None and not getattr(curve, "is_shift_churn_disabled", False):
                        if situation_shift not in self._situation_shift_ideal_situations:
                            base = curve.get_desired_sim_count().random_int()
                            self._situation_shift_ideal_situations[situation_shift] = _scale_count(base)
            except Exception as exc:
                log_error("Venue shift multiplier error", exc)
            return original(self, situation_shift, *args, **kwargs)

        log_info("Installed SituationShifts venue hooks.")
    except Exception as e:
        log_error("Could not hook SituationShifts", e)

    # 5. Re-apply lot sim cap on zone load
    try:
        from zone import Zone

        @inject_to(Zone, "on_loading_screen_animation_finished")
        def _osc_zone_loaded_cap(original, self, *args, **kwargs):
            res = original(self, *args, **kwargs)
            apply_lot_sim_cap()
            return res
    except Exception as e:
        log_error("Could not hook Zone.on_loading_screen_animation_finished", e)


def run_customer_diagnostics():
    """Inspect all instanced NPCs, their situations/states/roles/queues, autonomy queue, and bouncer."""
    report = {
        "timestamp": time.time(),
        "lot_snapshot": collect_lot_snapshot(),
        "autonomy_queue_len": -1,
        "autonomy_active_sim": None,
        "spawner_queue_len": -1,
        "spawner_npc_soft_cap": -1,
        "spawner_npcs_instantiated": -1,
        "bouncer_cap_cheat": None,
        "bouncer_unfulfilled_count": -1,
        "off_lot_npcs": 0,
        "on_lot_npcs": 0,
        "state_counts": {},
        "running_interaction_counts": {},
        "sims": [],
    }

    try:
        # Autonomy service
        try:
            auto_svc = services.autonomy_service()
            if auto_svc is not None:
                q = getattr(auto_svc, "queue", None)
                if q is not None:
                    report["autonomy_queue_len"] = len(q)
                active_s = getattr(auto_svc, "_active_sim", None)
                if active_s is not None:
                    report["autonomy_active_sim"] = str(active_s)
        except Exception:
            pass

        # Spawner service
        try:
            spawner = services.sim_spawner_service()
            if spawner is not None:
                req_q = getattr(spawner, "_spawning_requests", None)
                if req_q is not None:
                    report["spawner_queue_len"] = len(req_q)
                report["spawner_npc_soft_cap"] = int(getattr(spawner, "npc_soft_cap", -1))
                report["spawner_npcs_instantiated"] = int(
                    getattr(spawner, "number_of_npcs_instantiated", -1)
                )
        except Exception:
            pass

        # Bouncer
        sit_mgr = services.get_zone_situation_manager()
        try:
            if sit_mgr is not None and getattr(sit_mgr, "bouncer", None) is not None:
                bouncer = sit_mgr.bouncer
                report["bouncer_cap_cheat"] = bool(getattr(bouncer, "_cap_cheat_enabled", False))
                unfulfilled = getattr(bouncer, "_unfulfilled_requests", None)
                if unfulfilled is not None:
                    report["bouncer_unfulfilled_count"] = sum(len(x) for x in unfulfilled)
        except Exception:
            pass

        # Per-Sim inspection
        active_hh = services.active_household()
        active_hh_id = active_hh.id if active_hh is not None else 0
        sim_info_mgr = services.sim_info_manager()
        lot = services.active_lot()
        lot_center = lot.center if lot is not None else None

        if sim_info_mgr is not None:
            for sim in sim_info_mgr.instanced_sims_gen():
                if getattr(sim, "household_id", 0) == active_hh_id:
                    continue
                is_on_lot = False
                dist_center = -1.0
                try:
                    is_on_lot = bool(sim.is_on_active_lot())
                except Exception:
                    pass
                try:
                    if lot_center is not None and sim.position is not None:
                        dx = sim.position.x - lot_center.x
                        dz = sim.position.z - lot_center.z
                        dist_center = round(math.sqrt(dx * dx + dz * dz), 1)
                except Exception:
                    pass

                if is_on_lot:
                    report["on_lot_npcs"] += 1
                else:
                    report["off_lot_npcs"] += 1

                # Situations & states
                sit_entries = []
                try:
                    if sit_mgr is not None:
                        for sit in sit_mgr.get_situations_sim_is_in(sim):
                            sname = type(sit).__name__
                            cur_state = getattr(sit, "_cur_state", None)
                            st_name = type(cur_state).__name__ if cur_state is not None else "None"
                            key = "{}:{}".format(sname, st_name)
                            sit_entries.append(key)
                            report["state_counts"][key] = report["state_counts"].get(key, 0) + 1
                except Exception:
                    pass

                # Active RoleStates
                roles = []
                try:
                    for rs in sim.active_roles():
                        roles.append(type(rs).__name__)
                except Exception:
                    pass

                # Running & queued interactions
                running = []
                queued = []
                try:
                    for si in sim.si_state:
                        iname = type(si).__name__
                        running.append(iname)
                        report["running_interaction_counts"][iname] = (
                            report["running_interaction_counts"].get(iname, 0) + 1
                        )
                except Exception:
                    pass
                try:
                    for qi in sim.queue:
                        queued.append(type(qi).__name__)
                except Exception:
                    pass

                report["sims"].append(
                    {
                        "name": "{} {}".format(
                            getattr(sim.sim_info, "first_name", ""),
                            getattr(sim.sim_info, "last_name", ""),
                        ).strip(),
                        "on_lot": is_on_lot,
                        "dist_center": dist_center,
                        "situations": sit_entries,
                        "roles": roles[:4],
                        "running": running[:4],
                        "queued": queued[:4],
                    }
                )

        diag_path = os.path.join(get_data_dir(), "diagnostics.json")
        with open(diag_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        log_info(
            "Saved customer diagnostics to {} (on_lot={}, off_lot={}, auto_q={}, states={})".format(
                diag_path,
                report["on_lot_npcs"],
                report["off_lot_npcs"],
                report["autonomy_queue_len"],
                report["state_counts"],
            )
        )
    except Exception as e:
        log_error("Error running customer diagnostics", e)

    return report
