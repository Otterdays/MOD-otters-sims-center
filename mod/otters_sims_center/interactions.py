"""Custom ground-click TerrainImmediateSuperInteraction ('Otter's Center') and injection (Python 3.7)."""

import services
import sims4.resources
from event_testing.results import TestResult
from objects.terrain import Terrain, TerrainImmediateSuperInteraction
from sims4.tuning.instance_manager import InstanceManager

from otters_sims_center.injector import inject_to, log_error, log_info
from otters_sims_center.ui_dialogs import open_main_menu

# Must match INTERACTION_INSTANCE_ID in tools/package_builder.py
# fnv64("otters_sims_center:terrain_open_center", high_bit=True)
OTTER_CENTER_INTERACTION_ID = 13621278672228800341

_INJECTION_HOOKS_INSTALLED = False


class OttersCenterTerrainInteraction(TerrainImmediateSuperInteraction):
    """Ground-click interaction bubble that opens Otter's Center."""

    @classmethod
    def _test(cls, target, context, **kwargs):
        return TestResult.TRUE

    def _run_interaction_gen(self, timeline):
        try:
            open_main_menu()
        except Exception as e:
            log_error("Failed to open Otter's Center menu from terrain click", e)
        return True
        yield  # Keep generator protocol for _run_interaction_gen


def _get_custom_affordance():
    try:
        affordance_mgr = services.get_instance_manager(sims4.resources.Types.INTERACTION)
        if affordance_mgr is None:
            return None
        return affordance_mgr.get(OTTER_CENTER_INTERACTION_ID)
    except Exception as e:
        log_error("Failed to look up OttersCenterTerrainInteraction tuning", e)
        return None


def _attach_to_terrain_class(terrain_cls):
    try:
        sa = _get_custom_affordance()
        if sa is None:
            return False
        existing = getattr(terrain_cls, "_super_affordances", ())
        if sa not in existing:
            terrain_cls._super_affordances = tuple(existing) + (sa,)
            log_info(
                "Injected Otter's Center bubble onto {} (id={})".format(
                    getattr(terrain_cls, "__name__", repr(terrain_cls)),
                    OTTER_CENTER_INTERACTION_ID,
                )
            )
            return True
    except Exception as e:
        log_error("Failed attaching affordance to terrain class", e)
    return False


def _inject_all_terrain_classes():
    """Find every loaded Terrain subclass and ensure our custom affordance is attached."""
    try:
        obj_mgr = services.get_instance_manager(sims4.resources.Types.OBJECT)
        if obj_mgr is not None:
            for tuned_cls in obj_mgr.types.values():
                try:
                    if isinstance(tuned_cls, type) and issubclass(tuned_cls, Terrain):
                        _attach_to_terrain_class(tuned_cls)
                except Exception:
                    pass
    except Exception as e:
        log_error("Error scanning OBJECT manager for Terrain classes", e)

    try:
        import services.terrain_service as terrain_service_mod

        terrain_obj = getattr(terrain_service_mod, "_terrain_object", None)
        if terrain_obj is not None:
            _attach_to_terrain_class(type(terrain_obj))
    except Exception:
        pass


def install_terrain_injection():
    """Hook instance loading, terrain creation, and zone load so Otter's Center always appears on ground clicks."""
    global _INJECTION_HOOKS_INSTALLED
    if _INJECTION_HOOKS_INSTALLED:
        return
    _INJECTION_HOOKS_INSTALLED = True

    # Hook 1: InstanceManager when OBJECT or INTERACTION tunings finish loading
    @inject_to(InstanceManager, "load_data_into_class_instances")
    def _osc_inject_terrain_on_load(original, self, *args, **kwargs):
        res = original(self, *args, **kwargs)
        try:
            if self.TYPE in (
                sims4.resources.Types.OBJECT,
                sims4.resources.Types.INTERACTION,
            ):
                _inject_all_terrain_classes()
        except Exception as e:
            log_error("Error during InstanceManager terrain injection", e)
        return res

    # Hook 2: When TerrainService creates the live terrain object
    try:
        import services.terrain_service as terrain_service_mod

        @inject_to(terrain_service_mod, "create_terrain_object")
        def _osc_inject_on_create_terrain(original, *args, **kwargs):
            res = original(*args, **kwargs)
            _inject_all_terrain_classes()
            return res
    except Exception as e:
        log_error("Could not hook services.terrain_service.create_terrain_object", e)

    # Hook 3: Safety net when zone finishes loading
    try:
        from zone import Zone

        @inject_to(Zone, "on_loading_screen_animation_finished")
        def _osc_inject_on_zone_load(original, self, *args, **kwargs):
            res = original(self, *args, **kwargs)
            _inject_all_terrain_classes()
            return res
    except Exception as e:
        log_error("Could not hook Zone for terrain injection safety net", e)

    log_info("Installed terrain pie-menu injection hooks.")
