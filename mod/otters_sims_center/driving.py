"""Otter's Ride: drivable cars for Otter's Sims Center (Python 3.7).

How it works
------------
The Sims 4 has no real vehicle simulation for cars, so driving is built on top
of the Sim's own routing:

* A car-ish object placed on the lot gets a custom "Drive" pie-menu bubble
  (interaction injection, same pattern the terrain menu uses).
* When driving starts, a 0.25s real-time alarm follows the active Sim: the car
  is placed at the Sim's position and rotates toward their movement direction.
  You steer by telling the Sim where to go (Go Here / any normal interaction),
  and the car "skirts" along the world navmesh with you.
* A route-speed multiplier makes the ride feel faster than walking.
* "Drive to Another World" reuses the game's own Travel flow and re-spawns a
  car near your Sim after the new zone loads.

Every engine call is defensive: if an API is missing on this patch, the
feature degrades (logs once) instead of breaking the rest of the mod.
"""

import re

import alarms
import clock
import services
import sims4.resources
from event_testing.results import TestResult
from sims4.tuning.instance_manager import InstanceManager

from otters_sims_center.config import config
from otters_sims_center.injector import inject_to, log_error, log_info

try:
    from math import Quaternion, Vector3
except Exception:  # Host-Python compile check; the game provides these.
    Quaternion = None
    Vector3 = None

try:
    from interactions.base.immediate_interaction import ImmediateSuperInteraction
except Exception:
    ImmediateSuperInteraction = None


# ---------------------------------------------------------------------------
# Interaction tuning IDs (keep in sync with tools/package_builder.py)
# ---------------------------------------------------------------------------
DRIVE_INTERACTION_NAME = "otters_sims_center:drive_car"


def _fnv64(text, high_bit=True):
    h = 0xCBF29CE484222325
    for b in text.lower().encode("utf-8"):
        h = (h * 0x00000100000001B3) & 0xFFFFFFFFFFFFFFFF
        h ^= b
    if high_bit:
        h |= 0x8000000000000000
    return h


DRIVE_INTERACTION_ID = _fnv64(DRIVE_INTERACTION_NAME, high_bit=True)

CAR_KEYWORDS = (
    "car",
    "cars",
    "vehicle",
    "vehicles",
    "automobile",
    "truck",
    "van",
    "pickup",
    "sedan",
    "taxi",
)

# object_Vehicle_Bike: the rideable host object whose model we override with the
# Otter car mesh (see tools/car_package_builder.py). Spawning it gives you the car.
CAR_HOST_TUNING_ID = 209163
# Its OBJD (ObjectDefinition) instance - what objects.system.create_object wants.
CAR_HOST_DEFINITION_ID = 0x6A1FF


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------
class _DriveState(object):
    def __init__(self):
        self.active = False
        self.car_id = None
        self.sim_id = None
        self.heading = 0.0
        self.last_pos = None
        self.speed_snapshot = []  # [(routing_component, attr, original_value)]
        self.respawn_after_travel = False
        self.place_failure_logged = False


_state = _DriveState()


class _AlarmOwner(object):
    pass


_alarm_owner = _AlarmOwner()
_alarm_handle = None
_hooks_installed = False
_car_tunings = []  # tuning classes discovered in the OBJECT manager


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------
def _looks_like_car(name):
    low = str(name or "").lower()
    tokens = re.split(r"[^a-z0-9]+", low)
    if any(t in CAR_KEYWORDS for t in tokens):
        return True
    return "vehicle" in low or "automobile" in low


def _get_object_by_id(obj_id):
    if not obj_id:
        return None
    try:
        om = services.object_manager()
        if om is not None:
            return om.get(obj_id)
    except Exception:
        pass
    return None


def _active_sim():
    try:
        info = services.active_sim_info()
        if info is not None:
            sim = info.get_sim_instance()
            if sim is not None:
                return sim
    except Exception:
        pass
    # Fallback: first selectable Sim instanced in this zone (e.g. no active Sim set)
    try:
        mgr = services.sim_info_manager()
        if mgr is not None:
            for sim in mgr.instanced_sims_gen():
                try:
                    if getattr(sim, "is_selectable", True):
                        return sim
                except Exception:
                    return sim
    except Exception:
        pass
    return None


def _is_car_like_object(obj):
    if obj is None:
        return False
    try:
        if _looks_like_car(type(obj).__name__):
            return True
        aff = _get_drive_affordance()
        if aff is not None and aff in getattr(type(obj), "_super_affordances", ()):
            return True
    except Exception:
        pass
    return False


def _find_car_objects():
    cars = []
    try:
        om = services.object_manager()
        if om is None:
            return cars
        for obj in om.get_all():
            try:
                if _is_car_like_object(obj):
                    cars.append(obj)
            except Exception:
                pass
    except Exception as e:
        log_error("Error scanning lot for car objects", e)
    return cars


def _distance_sq(a, b):
    try:
        dx = a.x - b.x
        dy = a.y - b.y
        dz = a.z - b.z
        return dx * dx + dy * dy + dz * dz
    except Exception:
        return 1e18


def find_car_for_sim(sim):
    """Return the nearest car-like object to the Sim, or None."""
    if sim is None:
        return None
    cars = _find_car_objects()
    if not cars:
        return None
    pos = getattr(sim, "position", None)
    if pos is None:
        return cars[0]
    best = None
    best_d = 1e18
    for car in cars:
        d = _distance_sq(pos, getattr(car, "position", pos))
        if d < best_d:
            best, best_d = car, d
    return best


# ---------------------------------------------------------------------------
# Car tuning discovery & injection
# ---------------------------------------------------------------------------
def _get_drive_affordance():
    try:
        mgr = services.get_instance_manager(sims4.resources.Types.INTERACTION)
        if mgr is None:
            return None
        return mgr.get(DRIVE_INTERACTION_ID)
    except Exception as e:
        log_error("Failed to look up OttersDriveCarInteraction tuning", e)
        return None


def _attach_to_car_class(car_cls):
    try:
        sa = _get_drive_affordance()
        if sa is None:
            return False
        existing = getattr(car_cls, "_super_affordances", ())
        if sa not in existing:
            car_cls._super_affordances = tuple(existing) + (sa,)
            log_info(
                "Injected Otter's Ride bubble onto {} (id={})".format(
                    getattr(car_cls, "__name__", repr(car_cls)),
                    DRIVE_INTERACTION_ID,
                )
            )
            return True
    except Exception as e:
        log_error("Failed attaching drive affordance to car class", e)
    return False


def _inject_all_car_classes():
    """Scan every loaded OBJECT tuning and attach the Drive bubble to car-like classes."""
    attached = 0
    try:
        obj_mgr = services.get_instance_manager(sims4.resources.Types.OBJECT)
        if obj_mgr is None:
            return 0
        for tuned_cls in obj_mgr.types.values():
            try:
                if not isinstance(tuned_cls, type):
                    continue
                name = getattr(tuned_cls, "__name__", "")
                if not _looks_like_car(name):
                    continue
                if tuned_cls not in _car_tunings:
                    _car_tunings.append(tuned_cls)
                if _attach_to_car_class(tuned_cls):
                    attached += 1
            except Exception:
                pass

        # Always include the known rideable host (it renders as the Otter car)
        try:
            host_cls = obj_mgr.get(CAR_HOST_TUNING_ID)
            if host_cls is not None:
                if host_cls not in _car_tunings:
                    _car_tunings.append(host_cls)
                if _attach_to_car_class(host_cls):
                    attached += 1
        except Exception:
            pass
    except Exception as e:
        log_error("Error scanning OBJECT manager for car classes", e)
    if attached:
        log_info("Attached Otter's Ride bubble to {} car class(es).".format(attached))
    return attached


# ---------------------------------------------------------------------------
# Object placement
# ---------------------------------------------------------------------------
def _set_object_transform(obj, translation, orientation):
    """Place an object, trying several engine-friendly strategies."""
    # 1. Clone the transform with the new values
    try:
        tf = obj.transform
        if orientation is not None:
            obj.transform = tf.clone(translation=translation, orientation=orientation)
        else:
            obj.transform = tf.clone(translation=translation)
        return True
    except Exception:
        pass
    # 2. Mutate the live transform in place
    try:
        obj.transform.translation = translation
        if orientation is not None:
            obj.transform.orientation = orientation
        return True
    except Exception:
        pass
    # 3. Clone the Location instead
    try:
        obj.location = obj.location.clone(translation=translation)
        return True
    except Exception:
        pass
    return False


def _place_car(car, pos, heading):
    if Vector3 is None:
        return False
    translation = Vector3(pos.x, pos.y, pos.z)
    orientation = None
    if Quaternion is not None:
        try:
            orientation = Quaternion(heading, Vector3.Y_AXIS())
        except Exception:
            try:
                orientation = Quaternion(heading, Vector3(0.0, 1.0, 0.0))
            except Exception:
                orientation = None
    ok = _set_object_transform(car, translation, orientation)
    if not ok and not _state.place_failure_logged:
        _state.place_failure_logged = True
        log_error("Could not move car object with any known transform strategy.")
    return ok


# ---------------------------------------------------------------------------
# Driving lifecycle
# ---------------------------------------------------------------------------
def _smooth_angle(current, target, t):
    import math as _math

    delta = (target - current + _math.pi) % (2.0 * _math.pi) - _math.pi
    return current + delta * max(0.0, min(1.0, t))


def _apply_car_speed(sim):
    """Boost the Sim's route speed while driving, remembering originals for restore."""
    mult = config.car_speed_multiplier
    if abs(mult - 1.0) < 0.01:
        return
    try:
        rc = getattr(sim, "routing_component", None)
        if rc is None:
            return
        for attr in ("speed", "_speed", "route_speed", "_route_speed"):
            try:
                base = getattr(rc, attr)
            except Exception:
                continue
            if isinstance(base, (int, float)) and base > 0:
                _state.speed_snapshot.append((rc, attr, base))
                setattr(rc, attr, base * mult)
                return
    except Exception as e:
        log_error("Could not apply car speed multiplier", e)


def _restore_car_speed():
    for rc, attr, base in _state.speed_snapshot:
        try:
            setattr(rc, attr, base)
        except Exception:
            pass
    _state.speed_snapshot = []


def _focus_camera_on(sim):
    try:
        client = services.client_manager().get_first_client()
        camera = client.camera
        for meth in ("focus_on_object", "focus_on_sim", "set_focus"):
            fn = getattr(camera, meth, None)
            if fn is not None:
                fn(sim)
                return True
    except Exception:
        pass
    return False


def _ensure_drive_alarm():
    global _alarm_handle
    if _alarm_handle is not None:
        return
    try:
        _alarm_handle = alarms.add_alarm_real_time(
            _alarm_owner,
            clock.interval_in_real_seconds(0.25),
            _on_drive_tick,
            repeating=True,
            cross_zone=True,
        )
        log_info("Started Otter's Ride drive tick alarm (0.25s).")
    except Exception as e:
        log_error("Failed to start Otter's Ride drive alarm", e)


def _on_drive_tick(_alarm_handle):
    try:
        if not _state.active:
            return
        sim = _get_object_by_id(_state.sim_id)
        car = _get_object_by_id(_state.car_id)
        if sim is None or car is None:
            stop_driving(reason="driver or car disappeared")
            return
        pos = getattr(sim, "position", None)
        if pos is None:
            return
        if _state.last_pos is not None:
            dx = pos.x - _state.last_pos.x
            dz = pos.z - _state.last_pos.z
            if (dx * dx + dz * dz) > 1e-6:
                import math as _math

                target = _math.atan2(dx, dz)
                _state.heading = _smooth_angle(_state.heading, target, 0.35)
        _state.last_pos = pos
        _place_car(car, pos, _state.heading)
        _keep_speed_applied(sim)
    except Exception as e:
        log_error("Otter's Ride drive tick error", e)


def _keep_speed_applied(sim):
    """The game resets route speed often; re-apply the multiplier each tick."""
    mult = config.car_speed_multiplier
    if abs(mult - 1.0) < 0.01:
        return
    try:
        rc = getattr(sim, "routing_component", None)
        if rc is None:
            return
        for attr in ("speed", "_speed", "route_speed", "_route_speed"):
            for comp, snap_attr, base in _state.speed_snapshot:
                if comp is rc and snap_attr == attr:
                    try:
                        cur = getattr(rc, attr)
                        if isinstance(cur, (int, float)) and abs(cur - base * mult) > 1e-6:
                            setattr(rc, attr, base * mult)
                    except Exception:
                        pass
                    return
    except Exception:
        pass


def start_driving(sim=None, car=None):
    if not config.car_enabled:
        return False, "Otter's Ride is disabled in the config."
    if _state.active:
        return False, "Already driving. Stop first."
    sim = sim or _active_sim()
    if sim is None:
        return False, "No active Sim found - select a Sim in Live Mode and try again."
    car = car or find_car_for_sim(sim)
    if car is None:
        return False, "No car found on this lot. Place a car (debug/CC) or use Spawn Car."

    _state.active = True
    _state.car_id = getattr(car, "id", None)
    _state.sim_id = getattr(sim, "id", None)
    _state.last_pos = getattr(sim, "position", None)
    _state.heading = 0.0
    _state.place_failure_logged = False

    _apply_car_speed(sim)
    _ensure_drive_alarm()
    _focus_camera_on(sim)
    log_info("Otter's Ride: driving started (car={}, sim={}).".format(_state.car_id, _state.sim_id))
    return True, "Driving! Click the ground / use interactions to steer, then stop when done."


def stop_driving(reason=""):
    was_active = _state.active
    _state.active = False
    _restore_car_speed()
    _state.car_id = None
    _state.sim_id = None
    _state.last_pos = None
    if was_active:
        log_info("Otter's Ride: driving stopped ({})".format(reason or "user"))
        return True, "Stopped driving."
    return False, "Not driving."


def toggle_driving(sim=None, car=None):
    if _state.active:
        return stop_driving(reason="toggle")
    return start_driving(sim, car)


# ---------------------------------------------------------------------------
# Spawning a car
# ---------------------------------------------------------------------------
def _first_car_tuning():
    # Prefer the known rideable host (bicycle rendered as the Otter car)
    try:
        obj_mgr = services.get_instance_manager(sims4.resources.Types.OBJECT)
        if obj_mgr is not None:
            host_cls = obj_mgr.get(CAR_HOST_TUNING_ID)
            if host_cls is not None:
                return host_cls
    except Exception:
        pass
    if not _car_tunings:
        _inject_all_car_classes()
    if _car_tunings:
        # Prefer an explicit sedan/car name over a generic vehicle class
        for cls in _car_tunings:
            name = getattr(cls, "__name__", "").lower()
            if "sedan" in name or "car" in name:
                return cls
        return _car_tunings[0]
    return None


def spawn_car_near_sim(sim=None):
    sim = sim or _active_sim()
    if sim is None:
        return False, "No active Sim found - select a Sim in Live Mode and try again."
    try:
        from objects.system import create_object
    except Exception as e:
        log_error("Could not import objects.system.create_object", e)
        return False, "Object factory unavailable."
    obj = None
    # create_object(definition_or_id, ...) expects a Definition or an int id
    try:
        obj = create_object(CAR_HOST_DEFINITION_ID, loc=getattr(sim, "location", None))
    except Exception:
        try:
            obj = create_object(CAR_HOST_DEFINITION_ID)
        except Exception as e:
            log_error("Failed to spawn car object", e)
            return False, "Spawn failed (see log)."
    if obj is not None:
        pos = getattr(sim, "position", None)
        if pos is not None:
            _place_car(obj, pos, 0.0)
        return True, "Spawned a car next to your Sim."
    return False, "Spawn failed."


# ---------------------------------------------------------------------------
# Travel (drive to another world)
# ---------------------------------------------------------------------------
def _find_phone(sim):
    try:
        inv = sim.inventory_component
        if inv is None:
            return None
        for obj in inv:
            try:
                if "phone" in type(obj).__name__.lower():
                    return obj
            except Exception:
                pass
    except Exception:
        pass
    return None


def _find_travel_affordance(obj):
    if obj is None:
        return None
    try:
        for aff in getattr(obj, "_super_affordances", ()):
            name = getattr(aff, "__name__", "").lower()
            if "travel" in name:
                return aff
    except Exception:
        pass
    return None


def open_travel_map():
    """Trigger the game's own Travel flow (map screen) through the phone interaction."""
    sim = _active_sim()
    if sim is None:
        return False, "No active Sim."
    phone = _find_phone(sim)
    aff = _find_travel_affordance(phone)
    if aff is not None:
        try:
            sim.push_super_affordance(aff, phone, None)
            return True, "Opened Travel."
        except Exception as e:
            log_error("push_super_affordance(Travel) failed", e)
    return False, "Couldn't open Travel automatically. Use the Map / Smartphone Travel button."


def drive_to_world():
    """Drive to another world: open the Travel flow, then re-spawn a car on arrival."""
    if _state.active:
        stop_driving(reason="travel")
    _state.respawn_after_travel = True
    ok, msg = open_travel_map()
    if not ok:
        _state.respawn_after_travel = False
    return ok, msg


def _respawn_car_after_travel():
    if not _state.respawn_after_travel:
        return
    _state.respawn_after_travel = False
    ok, msg = spawn_car_near_sim()
    log_info("Post-travel car respawn: {} ({})".format(ok, msg))


# ---------------------------------------------------------------------------
# Status helpers (menus / commands)
# ---------------------------------------------------------------------------
def get_car_summary_text():
    lines = []
    if _state.active:
        lines.append("Driving: YES (speed {:.1f}x)".format(config.car_speed_multiplier))
    else:
        lines.append("Driving: no")
    cars = _find_car_objects()
    lines.append("Cars on lot: {}".format(len(cars)))
    if cars:
        names = sorted({type(c).__name__ for c in cars})
        lines.append("Models: {}".format(", ".join(names[:5])))
    if _car_tunings:
        lines.append("Known car tunings: {}".format(len(_car_tunings)))
    else:
        lines.append("Known car tunings: none found yet")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Pie-menu interaction
# ---------------------------------------------------------------------------
if ImmediateSuperInteraction is not None:

    class OttersDriveCarInteraction(ImmediateSuperInteraction):
        """'Drive' bubble on car objects: toggles Otter's Ride."""

        @classmethod
        def _test(cls, target, context, **kwargs):
            return TestResult.TRUE

        def _run_interaction_gen(self, timeline):
            try:
                log_info(
                    "Drive bubble clicked: sim={} target={}".format(self.sim, self.target)
                )
                ok, msg = toggle_driving(self.sim, self.target)
                log_info("Drive bubble: {} ({})".format(ok, msg))
            except Exception as e:
                log_error("Drive interaction failed", e)
            return True
            yield  # Keep generator protocol for _run_interaction_gen


# ---------------------------------------------------------------------------
# Hook installation
# ---------------------------------------------------------------------------
def install_car_hooks():
    """Hook instance loading + zone events so cars always get the Drive bubble."""
    global _hooks_installed
    if _hooks_installed:
        return
    _hooks_installed = True

    @inject_to(InstanceManager, "load_data_into_class_instances")
    def _osc_inject_cars_on_load(original, self, *args, **kwargs):
        res = original(self, *args, **kwargs)
        try:
            if self.TYPE == sims4.resources.Types.OBJECT:
                _inject_all_car_classes()
        except Exception as e:
            log_error("Error during car class injection", e)
        return res

    try:
        from zone import Zone

        @inject_to(Zone, "on_loading_screen_animation_finished")
        def _osc_car_zone_loaded(original, self, *args, **kwargs):
            res = original(self, *args, **kwargs)
            try:
                _inject_all_car_classes()
                _ensure_drive_alarm()
                _respawn_car_after_travel()
            except Exception as e:
                log_error("Otter's Ride zone-load setup error", e)
            return res

        @inject_to(Zone, "on_teardown")
        def _osc_car_zone_teardown(original, self, *args, **kwargs):
            try:
                stop_driving(reason="zone teardown")
            except Exception:
                pass
            return original(self, *args, **kwargs)

        log_info("Installed Otter's Ride car injection + zone hooks.")
    except Exception as e:
        log_error("Could not hook Zone for Otter's Ride", e)
