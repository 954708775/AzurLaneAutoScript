def handle_notify(*args, **kwargs):
    # Check the explicit opt-out before importing any notification provider.
    from pathlib import Path
    if (Path(__file__).resolve().parents[2] / 'config' / 'local-recovery'
            / 'disable-notifications').is_file():
        return False
    # Lazy import onepush
    from module.notify.notify import handle_notify
    return handle_notify(*args, **kwargs)
