"""Safe function injection and file logging utilities for Otter's Sims Center (Python 3.7)."""

import functools
import os
import traceback
from datetime import datetime


def get_data_dir():
    """Return Documents\\Electronic Arts\\The Sims 4\\Mods\\OttersSimsCenter (creating it if needed)."""
    docs = os.path.join(
        os.path.expanduser("~"),
        "Documents",
        "Electronic Arts",
        "The Sims 4",
        "Mods",
        "OttersSimsCenter",
    )
    try:
        if not os.path.isdir(docs):
            os.makedirs(docs)
    except Exception:
        pass
    return docs


LOG_PATH = os.path.join(get_data_dir(), "otters_sims_center.log")


def log_info(message):
    _write_log("INFO", message)


def log_error(message, exc=None):
    if exc is not None:
        tb = traceback.format_exc()
        _write_log("ERROR", "{}\n{}".format(message, tb))
    else:
        _write_log("ERROR", message)


def _write_log(level, message):
    try:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write("[{}] [{}] {}\n".format(ts, level, message))
    except Exception:
        pass


def inject_to(target_object, target_function_name):
    """Safely wrap target_object.target_function_name with wrapper(original, *args, **kwargs)."""

    def decorator(wrapper_func):
        try:
            original = getattr(target_object, target_function_name)
        except AttributeError as e:
            log_error(
                "inject_to failed: {}.{} not found".format(
                    getattr(target_object, "__name__", repr(target_object)),
                    target_function_name,
                ),
                e,
            )
            return wrapper_func

        @functools.wraps(original)
        def _wrapped(*args, **kwargs):
            return wrapper_func(original, *args, **kwargs)

        setattr(target_object, target_function_name, _wrapped)
        return wrapper_func

    return decorator
