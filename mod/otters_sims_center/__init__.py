"""Otter's Sims Center — Sims 4 Script Mod Entry Point (Patch 1.130 / Python 3.7)."""

from otters_sims_center.injector import log_error, log_info

MOD_VERSION = "0.1.0"


def _bootstrap():
    try:
        log_info("=== Otter's Sims Center v{} initializing ===".format(MOD_VERSION))

        # Import modules so commands and hooks register cleanly
        from otters_sims_center import commands  # noqa: F401
        from otters_sims_center.customer_control import install_customer_hooks
        from otters_sims_center.driving import install_car_hooks
        from otters_sims_center.hud_telemetry import install_hud_hooks
        from otters_sims_center.interactions import install_terrain_injection

        install_terrain_injection()
        install_customer_hooks()
        install_hud_hooks()
        install_car_hooks()

        log_info("=== Otter's Sims Center v{} ready! ===".format(MOD_VERSION))
    except Exception as e:
        log_error("Fatal error during Otter's Sims Center bootstrap", e)


_bootstrap()
