"""Direct gui.py entry fence used after the one-time managed takeover."""

import json
import os
from pathlib import Path


def managed_only(root, path):
    """A valid marker prevents watchdog/CLI from spawning a competing launcher.

    Corrupted or inaccessible markers fail closed. The marker is created and
    retained by the controller outside of the checkout and isn't a profile.
    """
    path = Path(path)
    try:
        with path.open() as stream:
            status = os.fstat(stream.fileno())
            if status.st_uid != os.getuid() or status.st_mode & 0o077:
                return True
            value = json.load(stream)
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    return value != {'root': str(Path(root).resolve()), 'mode': 'legacy'}
