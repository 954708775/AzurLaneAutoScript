"""Build update notes from trusted Git objects. The WebUI only reads local data."""
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path


DEFAULT_CACHE = Path('config/local-recovery/release-notes.json')
UPSTREAM_URL = 'https://github.com/LmeSzinc/AzurLaneAutoScript'
UPSTREAM_HOST_PATTERN = re.compile(re.escape(UPSTREAM_URL) + r'(?:\.git)?\Z')
SHA = re.compile(r'[0-9a-f]{40}\Z')
PR = re.compile(r'^Merge pull request #([0-9]+)\b')
SERVER_TAG = re.compile(r'\[(CN|TW|JP|EN)\]', re.IGNORECASE)
CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]')
SERVERS = {'cn': '国服', 'tw': '台服', 'jp': '日服', 'en': '美服'}
STATUSES = {'unknown', 'current', 'available', 'failed', 'blocked'}
MAX_ITEMS = 30
MAX_HISTORY = 128

LATEST_BASE = 'c9d88ab162389147d5a3532bed67c42dbd084b46'
LATEST_TARGET = '4c00b7dbd68a9be8c88679e5f6c2e370b4bb27b5'
LATEST_DATE = '2026-12-06T23:45:47+08:00'
# Each reviewed explanation is pinned to its exact commit and an affected path.
REVIEWED = {
    '9b6d4d529c85644be15002bf53b363f576a763cf': (
        '大世界商店缺少总数时不会退出',
        '以前只读到剩余数量、没读到总数时可能报错退出。现在会把这次数量读数视为无效。',
        '服务器范围未注明', 'module/os_shop/item.py',
        'Fix: opsi shop counter ocr crashed on results without total',
    ),
    '8f5c4d1695631e39f4d2e35db3a77eb5df902c3a': (
        '台服可以自动打大世界每月首领',
        '以前台服会跳过这项任务。现在可进入每月首领战，并识别困难入口。',
        '台服', 'module/campaign/os_run.py', 'Feat: os boss TW (#6234)',
    ),
    'c9f24c987e1875b6ee65f27c32f868fb608c85d2': (
        '自动关闭游戏画面警告',
        '遇到图形渲染警告弹窗时，脚本会尝试关闭，避免自动流程卡在弹窗上。',
        '国服 / 台服 / 日服 / 美服', 'module/ui/ui.py',
        'Fix: handle OPENGL_WARNING_POPUP (#6164)',
    ),
    'd784e46959d0df7dd6643dc6374c8989b4af0c89': (
        '台服更新数据钥匙按钮识别',
        '台服按钮外观变化后，脚本使用新版画面来识别使用数据钥匙的按钮和提示。',
        '台服', 'assets/tw/handler/USE_DATA_KEY.png', 'Upd: [TW] USE_DATA_KEY (#6202)',
    ),
    '394f37611c4132a8c19a8821bbb6d233020d3f96': (
        '公会后勤会跳过冷却液不足的兑换',
        '冷却液不够时，脚本更容易识别游戏的库存不足提示，并跳过该项兑换。',
        '服务器范围未注明', 'module/guild/logistics.py',
        'Fix: Skip insufficient coolant in guild logistics (#6233)',
    ),
}
AREAS = {
    'campaign': '战役', 'commission': '委托', 'guild': '公会',
    'os_shop': '大世界商店', 'os_handler': '大世界', 'research': '科研',
    'combat': '战斗', 'handler': '游戏界面', 'ui': '游戏界面',
    'webui': '网页界面', 'config': '配置',
}
KINDS = {
    'fix': '修复', 'feat': '新增', 'add': '新增', 'upd': '调整',
    'update': '调整', 'opt': '优化', 'refactor': '整理',
}


class NotesUnavailable(ValueError):
    """The local checkout cannot prove the requested upstream range."""


def _git(root, *args):
    environment = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    environment.update(GIT_NO_REPLACE_OBJECTS='1', GIT_OPTIONAL_LOCKS='0',
                       GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='', LC_ALL='C')
    try:
        result = subprocess.run(
            ['git', '-C', str(root), *args], stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env=environment, timeout=8, check=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise NotesUnavailable('无法读取本地 Git 记录') from error
    return result.stdout.decode('utf-8', errors='replace').rstrip('\n')


def _text(value, limit=220):
    return CONTROL.sub(' ', value).strip()[:limit] if isinstance(value, str) else ''


def _reviewed_item(sha):
    title, detail, scope, path, subject = REVIEWED[sha]
    return dict(sha=sha, text=title, title=title, detail=detail, scope=scope, path=path,
                subject=subject, verified=True)


def _item(sha, subject, paths):
    if sha in REVIEWED:
        item = _reviewed_item(sha)
        if item['subject'] == subject and item['path'] in paths:
            return item
    scopes = {part.lower() for part in SERVER_TAG.findall(subject)}
    scope = ' / '.join(SERVERS[part] for part in SERVERS if part in scopes) or '服务器范围未注明'
    areas = {AREAS[parts[1]] for path in paths for parts in [path.split('/')]
             if len(parts) > 1 and parts[0] == 'module' and parts[1] in AREAS}
    category = KINDS.get(subject.partition(':')[0].lower(), '调整')
    title = ' / '.join(sorted(areas)) + ' · ' + category if areas else '上游变更'
    return dict(sha=sha, text=title, title=title, detail='', scope=scope,
                path='、'.join(_text(path, 140) for path in paths[:4]),
                subject=_text(subject), verified=False)


def _latest():
    return dict(base=LATEST_BASE, target=LATEST_TARGET, released_at=LATEST_DATE,
                source='上游最后一批更新', pr='6237', more=0,
                items=[_reviewed_item(sha) for sha in REVIEWED])


def build_notes(root, base, target):
    """Read an exact first-parent range. The update coordinator supplies pinned SHAs."""
    root = Path(root)
    if not all(isinstance(sha, str) and SHA.fullmatch(sha) for sha in (base, target)) or base == target:
        raise NotesUnavailable('更新范围无效')
    remotes = _git(root, 'remote', 'get-url', '--all', 'origin').splitlines()
    if len(remotes) != 1 or not UPSTREAM_HOST_PATTERN.fullmatch(remotes[0]):
        raise NotesUnavailable('上游来源不匹配')
    # Reject divergent or unexpectedly large ranges rather than mix an unrelated branch.
    span = base + '..' + target
    chain = _git(root, 'rev-list', '--first-parent', '--max-count=' + str(MAX_HISTORY + 1),
                 span).splitlines()
    if not chain or len(chain) > MAX_HISTORY or _git(root, 'rev-parse', chain[-1] + '^1') != base:
        raise NotesUnavailable('无法核实连续的上游更新范围')
    subjects = _git(root, 'log', '--no-merges', '--topo-order', '--reverse',
                    '--format=%H%x00%s', span).splitlines()
    # Squash commits show normally. For merge PRs the child changes appear instead of the merge title.
    items = []
    for line in subjects[-MAX_ITEMS:]:
        sha, _, subject = line.partition('\0')
        if not SHA.fullmatch(sha):
            continue
        raw = _git(root, 'diff-tree', '--no-commit-id', '--name-only', '-z', '--no-ext-diff',
                   '-r', sha, '--')
        paths = [path for path in raw.split('\0') if path]
        items.append(_item(sha, subject, paths))
    subject = _git(root, 'show', '-s', '--format=%s', target)
    pr = PR.match(subject) if len(chain) == 1 else None
    source = '上游最后一批更新' if pr else '上游提交范围'
    return dict(base=base, target=target, items=items, source=source,
                released_at=_git(root, 'show', '-s', '--format=%cI', target),
                pr=pr.group(1) if pr else None, more=max(0, len(subjects) - MAX_ITEMS))


def _notes(value):
    if not isinstance(value, dict):
        return None
    if any(not isinstance(value.get(key), str) or not SHA.fullmatch(value[key])
           for key in ('base', 'target')):
        return None
    items = value.get('items')
    if not isinstance(items, list):
        return None
    result = {}
    for key in ('base', 'target', 'source', 'released_at', 'pr'):
        result[key] = _text(value.get(key))
    result['more'] = value['more'] if type(value.get('more')) is int and 0 <= value['more'] else 0
    result['items'] = []
    for item in items[:MAX_ITEMS]:
        if not isinstance(item, dict):
            continue
        fields = ('sha', 'text', 'title', 'detail', 'scope', 'path', 'subject')
        clean = {key: _text(item.get(key), 800 if key == 'path' else 220) for key in fields}
        if SHA.fullmatch(clean['sha']):
            clean['verified'] = item.get('verified') is True
            result['items'].append(clean)
    return result


def publish_overview(cache_path, current=None, pending=None, status='unknown', checked_at=None,
                     message='', installable=False, installed=None):
    """Atomically persist the coordinator's result without modifying user profiles."""
    path = Path(cache_path)
    current, pending = _notes(current), _notes(pending)
    installed = installed or (current and current['target']) or (pending and pending['base'])
    value = dict(schema=1, current=current, pending=pending,
                 installed=installed if isinstance(installed, str) and SHA.fullmatch(installed) else None,
                 status=status if isinstance(status, str) and status in STATUSES else 'unknown',
                 checked_at=_text(checked_at), message=_text(message),
                 installable=installable is True)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', prefix='.release-notes-',
                                     dir=str(path.parent), delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(str(temporary), str(path))
            directory = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if temporary.exists():
                temporary.unlink()


def read_overview(root=None, cache_path=None):
    """Load the local receipt; an unrelated or stale cache cannot offer installation."""
    root = Path(root) if root is not None else Path(__file__).resolve().parents[2]
    path = Path(cache_path) if cache_path is not None else root / DEFAULT_CACHE
    try:
        head = _git(root, 'rev-parse', 'HEAD')
    except NotesUnavailable:
        head = ''
    try:
        with path.open(encoding='utf-8') as stream:
            raw = json.loads(stream.read(256 * 1024))
    except (OSError, ValueError):
        raw = None
    cached = raw if isinstance(raw, dict) and raw.get('schema') == 1 else {}
    current = _notes(cached.get('current'))
    pending = _notes(cached.get('pending'))
    status = cached.get('status', 'unknown')
    installed = cached.get('installed') or (current and current['target'])
    if not head or installed != head:
        pending, status, cached = None, 'unknown', {}
    if not current or current['target'] != head:
        current = _latest() if head == LATEST_TARGET else None
    if not pending or pending['base'] != head or pending['target'] == head or status == 'current':
        pending = None
    if not isinstance(status, str) or status not in STATUSES or (status == 'available' and pending is None):
        status = 'unknown'
    return dict(current=current, pending=pending, status=status, installed=head,
                checked_at=_text(cached.get('checked_at')), message=_text(cached.get('message')),
                installable=(status == 'available' and pending is not None
                             and cached.get('installable') is True))
