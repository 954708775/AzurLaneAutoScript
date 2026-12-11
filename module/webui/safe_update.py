"""Patch-preserving web updater: validate before stopping workers, ff-only apply.

No dependency installation, hard reset, stash, account changes, or game control.
"""
import errno
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path

if os.name == 'nt':
    import msvcrt
else:
    import fcntl


class UpdateBlocked(Exception):
    pass


REPAIR_TESTS = ('test_walk_counter_native_safety.py', 'test_defeat_recovery.py',
                'test_recovery_combat_wait.py', 'test_safe_resume.py', 'test_reward_bulk_bug.py',
                'test_safe_update.py', 'test_updater_state.py', 'test_bbox_runtime_compat.py')
DEPENDENCIES = ('requirements', 'pyproject.toml', 'setup.py', 'setup.cfg', 'Pipfile',
                'poetry.lock', 'uv.lock', 'environment.yml', 'deploy/pip.py')


def fingerprint(path):
    if path.is_symlink():
        raise UpdateBlocked('本地修复含符号链接，需人工检查：' + str(path))
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def run(command, cwd, timeout=40, allowed=(0,)):
    try:
        environment = os.environ.copy()
        environment.pop('PYTHONPATH', None)
        environment['PYTHONDONTWRITEBYTECODE'] = '1'
        result = subprocess.run(command, cwd=str(cwd), capture_output=True, timeout=timeout, env=environment)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise UpdateBlocked('安全更新检查未完成：' + type(error).__name__)
    if result.returncode not in allowed:
        raise UpdateBlocked('安全更新命令未完成：' + ' '.join(str(x) for x in command[1:3]))
    return result


def compatible_paths(local, incoming, untracked):
    overlap = set(local) & set(incoming)
    if overlap:
        raise UpdateBlocked('上游与本地修复重叠，未停止实例：' + ', '.join(sorted(overlap)))
    for name in incoming:
        if any(name == p.rstrip('/') or name.startswith(p.rstrip('/') + '/')
               or p.startswith(name.rstrip('/') + '/') for p in untracked):
            raise UpdateBlocked('上游路径与本地未跟踪成果冲突：' + name)
    if any(p.startswith(DEPENDENCIES) or '/requirements' in p for p in incoming):
        raise UpdateBlocked('上游依赖或依赖安装器有变化，需单独预检')
    if len(incoming) > 60:
        raise UpdateBlocked('本批更新超过60个文件，需先检查完整差异')


def migration_changes(before, after, path=()):
    if isinstance(before, dict) and isinstance(after, dict):
        changes = []
        for key in sorted(set(before) | set(after)):
            changes.extend(migration_changes(before.get(key), after.get(key), path + (key,)))
        return changes
    return [] if before == after else [(path, before, after)]


def validate_migration(before, after):
    changes = migration_changes(before, after)
    for path, old, new in changes:
        # Schema may select the latest event only for a disabled existing task.
        allowed = (len(path) == 3 and path[1:] == ('Campaign', 'Event')
                   and before.get(path[0], {}).get('Scheduler', {}).get('Enable') is False
                   and after.get(path[0], {}).get('Scheduler', {}).get('Enable') is False)
        if not allowed:
            raise UpdateBlocked('配置迁移超出关闭活动的ID登记：' + '.'.join(path))
    return [{'path': '.'.join(p), 'before': a, 'after': b} for p, a, b in changes]


class UpdatePlan:
    def __init__(self, root, git, branch, python):
        self.root, self.git, self.branch, self.python = Path(root), git, branch, python
        self.lock = None
        self.stage = None

    def command(self, *args, **kwargs):
        return run([self.git] + list(args), self.root, **kwargs)

    def text(self, *args):
        return self.command(*args).stdout.decode().strip()

    def close(self):
        if self.lock:
            self.lock.close(); self.lock = None

    def policy_check(self):
        policy = self.root / 'config/local-recovery/event-policy.json'
        if policy.exists() and json.loads(policy.read_text()).get('enabled'):
            raise UpdateBlocked('新增活动分支状态已变，请先核对策略；本轮未改活动开关')

    def migration_check(self):
        source = self.root / 'config/alas.json'
        shutil.copy2(source, self.stage / 'config/alas.json')
        script = (
            "import json; from pathlib import Path; from module.config.config_updater import ConfigUpdater; "
            "v=json.loads(Path('config/alas.json').read_text()); "
            "Path('migration-result.json').write_text(json.dumps(ConfigUpdater().config_update(v),default=str))"
        )
        run([self.python, '-c', script], self.stage, timeout=30)
        before = json.loads((self.stage / 'config/alas.json').read_text())
        after = json.loads((self.stage / 'migration-result.json').read_text())
        return validate_migration(before, after)

    def prepare(self, repository, fetch=True):
        lock_dir = self.root / 'config/local-recovery'; lock_dir.mkdir(exist_ok=True)
        self.lock = (lock_dir / 'safe-update.lock').open('a+b')
        try:
            if os.name == 'nt':
                self.lock.seek(0)
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.close()
            if error.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                raise UpdateBlocked('已有安全更新在进行，未重复执行') from error
            raise
        try:
            self.policy_check()
            remote = self.text('remote', 'get-url', 'origin').rstrip('/')
            normalize = lambda s: s[:-4] if s.endswith('.git') else s
            if normalize(remote) != normalize(repository.rstrip('/')):
                raise UpdateBlocked('origin与已配置仓库不一致，未更换远端')
            if fetch:
                self.command('fetch', '--no-tags', 'origin', self.branch)
            self.base = self.text('rev-parse', 'HEAD')
            self.target = self.text('rev-parse', 'origin/' + self.branch)
            if self.base == self.target:
                self.close(); return None
            ancestor = self.command('merge-base', '--is-ancestor', self.base, self.target, allowed=(0, 1))
            if ancestor.returncode:
                raise UpdateBlocked('本地分支与上游分叉，未强制覆盖')
            if self.text('diff', '--cached', '--name-only'):
                raise UpdateBlocked('存在用户暂存成果，更新未开始')
            self.local = self.text('diff', '--name-only', 'HEAD').splitlines()
            self.incoming = self.text('diff', '--name-only', self.base, self.target).splitlines()
            untracked = self.text('ls-files', '--others', '--exclude-standard', '--directory').splitlines()
            compatible_paths(self.local, self.incoming, untracked)
            stamp = time.strftime('%Y%m%d-%H%M%S') + '-' + self.target[:10]
            self.backup = self.root / 'config/repair-backups/safe-update' / stamp
            self.backup.mkdir(parents=True, mode=0o700)
            self.patch = self.command('diff', '--binary', 'HEAD').stdout
            (self.backup / 'local.patch').write_bytes(self.patch)
            extra = self.text('ls-files', '--others', '--exclude-standard', '--',
                              'module', 'tests', 'assets', 'config/local-git-guard.py').splitlines()
            extra = [p for p in extra if not p.endswith('.DS_Store')]
            self.protected = {p: fingerprint(self.root / p) for p in self.local + extra}
            for name in self.protected:
                source = self.root / name
                if source.is_file():
                    dest = self.backup / 'original' / name
                    dest.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(source, dest)
            self.backup_config()
            self.stage = Path(tempfile.mkdtemp(prefix='alas-safe-update-')).resolve()
            archive = self.backup / 'upstream.tar'
            self.command('archive', '--format=tar', '--output', str(archive), self.target, timeout=60)
            with tarfile.open(archive) as tar:
                for member in tar:
                    dest = os.path.realpath(str(self.stage / member.name))
                    if os.path.commonpath([str(self.stage), dest]) != str(self.stage) or not (member.isfile() or member.isdir()):
                        raise UpdateBlocked('隔离归档包含不安全路径')
                    tar.extract(member, str(self.stage))
            if self.patch:
                run([self.git, 'apply', '--check', str(self.backup / 'local.patch')], self.stage)
                run([self.git, 'apply', str(self.backup / 'local.patch')], self.stage)
            for name in extra:
                dest = self.stage / name; dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.root / name, dest)
            disabled = self.stage / 'config/local-recovery'; disabled.mkdir(parents=True, exist_ok=True)
            (disabled / 'policy.json').write_text(json.dumps({'enabled': False, 'root': str(self.stage)}))
            (disabled / 'event-policy.json').write_text(json.dumps({'enabled': False}))
            shutil.copy2(self.root / 'config/deploy.yaml', self.stage / 'config/deploy.yaml')
            self.receipt = {'base': self.base, 'target': self.target, 'stage': str(self.stage),
                            'files': self.incoming, 'protected': self.protected,
                            'status': 'isolated_validation', 'dependency_changes': []}
            for name, expected in self.protected.items():
                if fingerprint(self.stage / name) != expected:
                    raise UpdateBlocked('隔离副本未完整保留修复：' + name)
            with (self.backup / 'tests.txt').open('w') as output:
                for pattern in REPAIR_TESTS:
                    if not (self.stage / 'tests/os' / pattern).exists():
                        raise UpdateBlocked('关键本地回归缺失：' + pattern)
                    result = run([self.python, '-m', 'unittest', 'discover', '-s', 'tests/os', '-p', pattern, '-v'],
                                 self.stage, timeout=60)
                    text = (result.stdout + result.stderr).decode(errors='replace')
                    output.write(text + '\n')
                    if 'skipped=' in text or 'skipped ' in text:
                        raise UpdateBlocked('关键回归有跳过，未停止实例')
            self.receipt['migration'] = self.migration_check()
            self.receipt['status'] = 'validated_before_worker_stop'
            self.save_receipt()
            return self
        except Exception:
            self.close(); raise

    def save_receipt(self):
        (self.backup / 'receipt.json').write_text(json.dumps(self.receipt, ensure_ascii=False, indent=2))

    def backup_config(self):
        directory = self.backup / ('config-' + str(time.time_ns()))
        directory.mkdir(mode=0o700)
        for source in (self.root / 'config').iterdir():
            if source.is_file() and source.suffix in ('.json', '.yaml'):
                shutil.copy2(source, directory / source.name)
        for name in ('policy.json', 'event-policy.json', 'reward-claim-alas.json'):
            source = self.root / 'config/local-recovery' / name
            if source.exists(): shutil.copy2(source, directory / name)

    def apply(self):
        try:
            self.policy_check()
            if self.text('rev-parse', 'HEAD') != self.base or self.command('diff', '--binary', 'HEAD').stdout != self.patch:
                raise UpdateBlocked('预检后本地代码已变化，未覆盖并发修改')
            if self.text('diff', '--cached', '--name-only'):
                raise UpdateBlocked('预检后出现暂存成果，未更新')
            for name, expected in self.protected.items():
                if fingerprint(self.root / name) != expected:
                    raise UpdateBlocked('预检后修复已变化：' + name)
            fresh = self.text('ls-files', '--others', '--exclude-standard', '--directory').splitlines()
            compatible_paths(self.local, self.incoming, fresh)
            self.receipt['migration'] = self.migration_check()
            self.backup_config()
            self.command('merge', '--ff-only', self.target)
            for name, expected in self.protected.items():
                if fingerprint(self.root / name) != expected:
                    raise UpdateBlocked('更新后修复指纹异常，请核对备份：' + name)
            self.receipt.update(status='applied_ff_only', local_commit=self.text('rev-parse', 'HEAD'))
            self.save_receipt()
            return True
        finally:
            self.close()


def update_text(key, language):
    catalog = json.loads(Path(__file__).with_name('safe_update_i18n.json').read_text(encoding='utf-8'))
    return catalog.get(language, catalog['en-US'])[key]


def update_startup_instances(default):
    # A reload receipt (even empty) is authoritative; do not undo manual Stop
    # by reusing the launcher's original --run list after an update.
    return [] if Path('./config/reloadalas').exists() else default
