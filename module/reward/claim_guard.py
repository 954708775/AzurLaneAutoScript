"""Local state for the game's broken bulk mission-claim interaction."""
import json
import re
import time
from datetime import datetime
from pathlib import Path

from module.config.utils import server_time_offset
from module.webui.local_recovery import atomic_json


class MissionClaimGuard:
    def __init__(self, profile='alas', path=None, clock=None, day=None):
        if not re.fullmatch(r'[A-Za-z0-9_-]+', profile):
            raise ValueError('invalid profile')
        self.path = path or (Path(__file__).resolve().parents[2] / 'config/local-recovery'
                             / ('reward-claim-' + profile + '.json'))
        self.clock = clock or time.time
        self.day = day or (lambda: (datetime.now() - server_time_offset()).date().isoformat())
        try:
            self.data = json.loads(self.path.read_text())
            if self.data.get('schema') != 1:
                raise ValueError('unknown guard schema')
        except FileNotFoundError:
            self.data = {'schema': 1, 'scopes': {}}
        except (OSError, ValueError):
            # Preserve corrupt evidence and suspend mission claims only.
            self.data = {'schema': 1, 'invalid': True, 'scopes': {}}

    def bulk_disabled(self):
        return self.data.get('invalid', False) or self.data.get('bulk_day') == self.day()

    def blocked(self, scope):
        return (self.data.get('invalid', False)
                or self.clock() < self.data.get('scopes', {}).get(scope, {}).get('until', 0))

    def block_bulk(self, reason):
        if self.data.get('invalid'):
            return
        self.data.update(bulk_day=self.day(), reason=reason, observed_at=self.clock())
        atomic_json(self.path, self.data)

    def defer(self, scope, reason, seconds=1800):
        if self.data.get('invalid'):
            return
        self.data.setdefault('scopes', {})[scope] = {
            'reason': reason, 'until': self.clock() + seconds, 'observed_at': self.clock()}
        atomic_json(self.path, self.data)
