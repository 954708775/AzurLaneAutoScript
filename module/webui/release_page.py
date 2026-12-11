"""Managed update overview, using the coordinator's local release receipt."""
from pywebio.output import put_button, put_collapse, put_table, put_text, toast, use_scope

from module.config.server import VALID_CHANNEL_PACKAGE, VALID_PACKAGE, VALID_SERVER
from module.config.utils import filepath_config, read_file
from module.webui.release_notes import read_overview
from module.webui.utils import Switch


SERVERS = {'cn': '国服', 'tw': '台服', 'jp': '日服', 'en': '美服'}
STATUS = {
    'unknown': '还没有检查记录',
    'current': '已是最新版本',
    'available': '发现新版本',
    'checking': '正在检查更新',
    'staging': '正在验证新版本',
    'installing': '等待安全时机或正在安装',
    'failed': '最近一次检查或安装失败',
    'blocked': '新版本未通过检查',
    'rolled_back': '安装失败，已恢复原版本',
}


def game_server(profile):
    if not profile:
        return None
    try:
        package = read_file(filepath_config(profile)).get('Alas', {}).get('Emulator', {}).get('PackageName')
        if package in VALID_SERVER:
            return SERVERS[package]
        if package in VALID_PACKAGE:
            return SERVERS[VALID_PACKAGE[package]]
        if package in VALID_CHANNEL_PACKAGE:
            return SERVERS[VALID_CHANNEL_PACKAGE[package][0]]
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return None


def heading(text):
    return put_text(text).style('font-size:1.14rem;font-weight:650;margin-top:1.15rem')


def date_text(timestamp):
    return timestamp[:16].replace('T', ' ') if isinstance(timestamp, str) and timestamp else '未记录'


def note_rows(notes, server):
    known = set(SERVERS.values())
    items = [item for item in notes.get('items', []) if item.get('verified')]
    strongest = [item for item in items if item.get('scope') == server or item.get('scope') not in known]
    other = [item for item in items if item.get('scope') in known and item.get('scope') != server]
    for group, title in ((strongest, ('先看' + server + '与共用改动') if server else '共用或未注明服务器的改动'),
                         (other, '其他服务器' if server else '各服专属改动')):
        if not group:
            continue
        put_text(title).style('font-weight:650;margin-top:.8rem')
        for item in group:
            scope = item.get('scope')
            label = ('仅' + scope + ' · ') if scope in known else ''
            if scope == '服务器范围未注明':
                label = '服务器范围未注明 · '
            put_text(label + item.get('title', item['text'])).style('font-weight:650;margin:.6rem 0 .15rem')
            if item.get('detail'):
                put_text(item['detail']).style('margin:.1rem 0 .55rem;white-space:normal')
    if not items:
        put_text('暂时没有可确认的玩家说明。可在技术详情查看上游原文。')
    elif not any(item.get('scope') in known and item.get('scope') == server for item in items) and server:
        put_text('没有查到' + server + '专属改动。').style('opacity:.8')
    if notes.get('more') or any(not item.get('verified') for item in notes.get('items', [])):
        put_text('还有改动未能确认对玩家的影响，原文放在技术详情。').style('opacity:.8')


def technical(notes, updater):
    outputs = []
    for label, release in (('已安装', notes.get('current')), ('待更新', notes.get('pending'))):
        if not release:
            continue
        outputs.append(put_text('%s · %s 至 %s' % (label, release['base'][:10], release['target'][:10])))
        if release.get('source'):
            outputs.append(put_text(release['source']))
        for item in release.get('items', []):
            outputs.append(put_text('%s · %s' % (item['sha'][:10], item.get('subject', item['text']))))
    headers = ['版本', '提交', '作者', '时间', '说明']
    rows = []
    for label, ref in (('本地', ''), ('上游缓存', 'origin/' + updater.Branch)):
        entry = updater.get_commit(ref, short_sha1=True)
        if len(entry) == 4:
            rows.append([label, *(field or '—' for field in entry)])
    if rows:
        outputs.append(put_table(rows, header=headers))
    history = updater.get_commit('origin/' + updater.Branch, n=20, short_sha1=True)
    rows = [entry for entry in history if isinstance(entry, (list, tuple)) and len(entry) == 4]
    if rows:
        outputs.append(put_table(rows, header=headers[1:]))
    if notes.get('message'):
        outputs.append(put_text(notes['message']))
    return outputs


def show_managed_update(updater, task_handler, profile):
    server = game_server(profile)

    def snapshot():
        return read_overview(), updater.state, updater.managed_available

    def request(install):
        current = read_overview()
        if install and not current.get('installable'):
            toast('当前没有可提交的安装请求。', color='warning')
            return
        accepted = updater.run_update() if install else updater.check_update()
        toast('已提交给更新协调器。' if accepted else '更新协调器暂时未接收请求。')

    def draw(state):
        if state == -1:
            return
        notes, local, available = state
        status = notes['status']
        with use_scope('managed_release_page', clear=True):
            put_text('自动更新 · ' + ('运行中' if available else '协调器暂不可用')).style(
                'font-weight:650;margin-bottom:.3rem')
            put_text(STATUS.get(status, STATUS['unknown']) + ' · 最近检查 ' + date_text(notes.get('checked_at')))
            if local == 'managed_queued' and status in ('unknown', 'checking', 'staging', 'installing'):
                put_text('手动请求已提交。')
            if server:
                put_text('当前服务器 · ' + server).style('opacity:.82')
            heading('这次更新改了什么')
            installed, pending = notes.get('current'), notes.get('pending')
            if pending:
                put_text('待更新 · ' + date_text(pending.get('released_at'))).style('font-weight:650')
                if status in ('failed', 'blocked', 'rolled_back'):
                    put_text('这个版本尚未安装，仍在使用下面的已安装版本。')
                note_rows(pending, server)
            if installed:
                if pending:
                    heading('已安装版本')
                put_text(('已安装 · ' if not pending else '') + date_text(installed.get('released_at')))
                note_rows(installed, server)
            else:
                put_text('暂未保存已安装版本的说明。')
            put_text('本机修复 · 由本机维护，和上游改动分开验证。').style('margin-top:.8rem;opacity:.85')
            actions = [put_text('检查更新仅查询和验证版本。安装更新会提交请求，由协调器在安全时机处理。'),
                       put_button('检查更新', onclick=lambda: request(False), color='secondary', disabled=not available)]
            if notes.get('installable'):
                actions.append(put_button('请求安装', onclick=lambda: request(True), color='secondary', disabled=not available))
            put_collapse('手动操作', actions)
            put_collapse('技术详情与提交记录', technical(notes, updater)).style('overflow-wrap:anywhere')

    with use_scope('managed_release_page'):
        pass
    switch = Switch(status=draw, get_state=snapshot, name='managed_release_page')
    switch.switch()
    task_handler.add(switch.g(), delay=2, pending_delete=True)
