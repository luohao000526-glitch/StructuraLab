"""Single source of truth for the Windows desktop package."""
BUILD = "1.1.0-dev.2"
DEFAULT_PORT = 8772


def desktop_port(config):
    value = str(config.get("STRUCTURALAB_PORT", DEFAULT_PORT))
    if not (value.isascii() and value.isdecimal() and 1024 <= int(value) <= 65535):
        raise ValueError("STRUCTURALAB_PORT must be an integer from 1024 to 65535.")
    return int(value)

