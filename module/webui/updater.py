import datetime
import sys
import subprocess
import threading
import time
from typing import Generator, List, Tuple

import requests
from deploy.config import ExecutionError
from deploy.git import GitManager
from deploy.pip import PipManager
from deploy.utils import DEPLOY_CONFIG
from module.base.retry import retry
from module.logger import logger
from module.webui.config import DeployConfig
from module.webui.process_manager import ProcessManager
from module.webui.setting import State
from module.webui.safe_update import UpdatePlan, UpdateBlocked
from module.webui.utils import TaskHandler, get_next_time


class Updater(DeployConfig, GitManager, PipManager):
    def __init__(self, file=DEPLOY_CONFIG):
        super().__init__(file=file)
        self.state = 0
        self.event: threading.Event = None
        self._safe_plan = None
        self.block_reason = ''
        self._update_supervisor = None

    @property
    def managed_updates(self):
        return self._update_supervisor is not None

    @property
    def managed_available(self):
        return self.managed_updates and self._update_supervisor.ready() is True

    def bind_update_supervisor(self, supervisor):
        """Bind an operational in-process capability before update handlers start."""
        if self._update_supervisor is supervisor and self.managed_updates:
            return
        if self.managed_updates or self.event is not None or self._safe_plan is not None:
            raise UpdateBlocked('Update supervisor must be bound before any GUI update handler starts')
        ready = getattr(supervisor, 'ready', None)
        if not callable(ready) or not callable(getattr(supervisor, 'request', None)) or ready() is not True:
            raise UpdateBlocked('Update supervisor is unavailable')
        self._update_supervisor = supervisor
        self.state = 'managed'

    def _delegate_update(self, purpose):
        supervisor = self._update_supervisor
        try:
            if supervisor.ready() is True:
                accepted = supervisor.request('webui', purpose)
                self.state = 'managed_queued' if accepted else 'managed_busy'
                return accepted
        except Exception as error:
            logger.warning('Update supervisor request failed: ' + type(error).__name__)
        self.state = 'managed_unavailable'
        return None

    def _require_legacy_update(self):
        if self.managed_updates:
            raise UpdateBlocked('Updates are owned by the local supervisor')

    @property
    def delay(self):
        self.read()
        return int(self.CheckUpdateInterval) * 60

    @property
    def schedule_time(self):
        self.read()
        t = self.AutoRestartTime
        if t is not None:
            return datetime.time.fromisoformat(t)
        else:
            return None

    def execute_output(self, command) -> str:
        command = command.replace(r"\\", "/").replace("\\", "/").replace('"', '"')
        log = subprocess.run(
            command, capture_output=True, text=True, encoding="utf8", shell=True
        ).stdout
        return log

    def get_commit(self, revision="", n=1, short_sha1=False) -> Tuple:
        """
        Return:
            (sha1, author, isotime, message,)
        """
        ph = "h" if short_sha1 else "H"

        log = self.execute_output(
            f'"{self.git}" log {revision} --pretty=format:"%{ph}---%an---%ad---%s" --date=iso -{n}'
        )

        if not log:
            return None, None, None, None

        logs = log.split("\n")
        logs = list(map(lambda log: tuple(log.split("---")), logs))

        if n == 1:
            return logs[0]
        else:
            return logs

    def _check_update(self) -> bool:
        self._require_legacy_update()
        self.state = "checking"

        if State.deploy_config.GitOverCdn:
            status = self.goc_client.get_status()
            if status == "uptodate":
                logger.info(f"No update")
                return False
            elif status == "behind":
                logger.info(f"New update available")
                return True
            else:
                # failed, should fallback to `git pull`
                pass

        source = "origin"
        for _ in range(3):
            if self.execute(
                f'"{self.git}" fetch {source} {self.Branch}', allow_failure=True
            ):
                break
        else:
            logger.warning("Git fetch failed")
            return "failed"

        log = self.execute_output(
            f'"{self.git}" log --not --remotes={source}/* -1 --oneline'
        )
        if log:
            logger.info(
                f"Cannot find local commit {log.split()[0]} in upstream, skip update"
            )
            return False

        sha1, _, _, message = self.get_commit(f"..{source}/{self.Branch}")

        if sha1:
            logger.info(f"New update available")
            logger.info(f"{sha1[:8]} - {message}")
            return True
        else:
            logger.info(f"No update")
            return False

    def _check_update_(self) -> bool:
        """
        Deprecated
        """
        self._require_legacy_update()
        self.state = "checking"
        r = self.Repository.split("/")
        owner = r[3]
        repo = r[4]
        if "gitee" in r[2]:
            base = "https://gitee.com/api/v5/repos/"
            headers = {}
            token = self.config["ApiToken"]
            if token:
                para = {"access_token": token}
        else:
            base = "https://api.github.com/repos/"
            headers = {"Accept": "application/vnd.github.v3.sha"}
            para = {}
            token = self.config["ApiToken"]
            if token:
                headers["Authorization"] = "token " + token

        try:
            list_commit = requests.get(
                base + f"{owner}/{repo}/branches/{self.Branch}",
                headers=headers,
                params=para,
            )
        except Exception as e:
            logger.exception(e)
            logger.warning("Check update failed")
            return 0

        if list_commit.status_code != 200:
            logger.warning(f"Check update failed, code {list_commit.status_code}")
            return 0
        try:
            sha = list_commit.json()["commit"]["sha"]
        except Exception as e:
            logger.exception(e)
            logger.warning("Check update failed when parsing return json")
            return 0

        local_sha, _, _, _ = self._get_local_commit()

        if sha == local_sha:
            logger.info("No update")
            return 0

        try:
            get_commit = requests.get(
                base + f"{owner}/{repo}/commits/" + local_sha,
                headers=headers,
                params=para,
            )
        except Exception as e:
            logger.exception(e)
            logger.warning("Check update failed")
            return 0

        if get_commit.status_code != 200:
            # for develops
            logger.info(
                f"Cannot find local commit {local_sha[:8]} in upstream, skip update"
            )
            return 0

        logger.info(f"Update {sha[:8]} available")
        return 1

    def check_update(self):
        if self.managed_updates:
            return self._delegate_update('check')
        if self.state in (0, "failed", "finish", "blocked"):
            self.state = self._check_update()

    @retry(ExecutionError, tries=3, delay=5, logger=None)
    def git_install(self):
        self._require_legacy_update()
        return super().git_install()

    @retry(ExecutionError, tries=3, delay=5, logger=None)
    def pip_install(self):
        self._require_legacy_update()
        return super().pip_install()

    def update(self):
        self._require_legacy_update()
        # Installation is only allowed from a validated, pinned plan.
        if self._safe_plan is None:
            raise UpdateBlocked('缺少隔离预检，未执行安装')
        return self._safe_plan.apply()

    def run_update(self):
        if self.managed_updates:
            return self._delegate_update('apply')
        if self.state not in ('failed', 0, 1, 'blocked'):
            return None
        return self._start_update()

    def _block_update(self, reason):
        self.block_reason = str(reason)
        self.state = 'blocked'
        logger.warning('Safe update blocked: ' + self.block_reason)
        if self._safe_plan is not None:
            self._safe_plan.close()
            self._safe_plan = None
        return None

    def _start_update(self):
        self._require_legacy_update()
        self.state = 'preparing'
        try:
            self.read()
            self._safe_plan = UpdatePlan(self.root_filepath, self.git, self.Branch, sys.executable).prepare(self.Repository)
            if self._safe_plan is None:
                self.state = 0
                return True
        except Exception as error:
            return self._block_update(error)
        instances = ProcessManager.running_instances()
        if any(p.config_name != 'alas' or getattr(p, '_recovery_func', 'alas') != 'alas' for p in instances):
            return self._block_update('其他实例或手动工具正在运行，未停止任何实例')
        if self.event is None:
            return self._block_update('缺少安全停止事件，未进入安装')
        names = [p.config_name + '\n' for p in instances]
        self.state = 'start'
        logger.info('Validated update ready; wait for current tasks to reach a safe boundary')
        return self._wait_update(instances, names)

    def _resume_update_instances(self, instances):
        # A user's explicit Stop during maintenance must not be undone.
        allowed = [p for p in instances if getattr(p, '_recovery_reason', '') != 'manual']
        ProcessManager.restart_processes(allowed, self.event)

    def _wait_update(self, instances: List[ProcessManager], names):
        self._require_legacy_update()
        self.state = 'wait'
        self.event.set()
        waiting = instances.copy()
        start_time = time.time()
        while waiting:
            waiting = [p for p in waiting if p.alive]
            if self.state == 'cancel' or time.time() - start_time > 600:
                self.event.clear()
                self._resume_update_instances(instances)
                return self._block_update('更新已取消或等待安全节点超时；未强杀运行任务')
            time.sleep(0.25)
        eligible = [p for p in instances if getattr(p, '_recovery_reason', '') != 'manual']
        names = [p.config_name + '\n' for p in eligible]
        if ProcessManager.running_instances():
            self.event.clear()
            self._resume_update_instances(eligible)
            return self._block_update('预检后出现运行实例，未写入更新')
        return self._run_update(eligible, names)

    def _run_update(self, instances, names):
        self._require_legacy_update()
        self.state = 'run update'
        try:
            success = self.update()
        except Exception as error:
            self.event.clear()
            self._resume_update_instances(instances)
            return self._block_update(error)
        if not success:
            self.state = 'failed'
            self.event.clear()
            self._resume_update_instances(instances)
            return False
        self._safe_plan = None
        if State.restart_event is not None:
            self.state = 'reload'
            with open('./config/reloadalas', mode='w') as output:
                output.writelines(names)
            from module.webui.app import clearup
            self._trigger_reload(2)
            clearup()
        else:
            self.state = 'finish'
            self.event.clear()
            self._resume_update_instances(instances)
        return True

    @staticmethod
    def _trigger_reload(delay=2):
        def trigger():
            # with open("./config/reloadflag", mode="w"):
            #     # app ended here and uvicorn will restart whole app
            #     pass
            State.restart_event.set()

        timer = threading.Timer(delay, trigger)
        timer.start()

    def schedule_update(self) -> Generator:
        th: TaskHandler
        th = yield
        if self.schedule_time is None:
            th.remove_current_task()
            yield
        th._task.delay = get_next_time(self.schedule_time)
        yield
        while True:
            if self.managed_updates:
                self.run_update()
                th._task.delay = get_next_time(self.schedule_time)
                yield
                continue
            self.check_update()
            if self.state != 1:
                th._task.delay = get_next_time(self.schedule_time)
                yield
                continue
            if State.restart_event is None:
                yield
                continue
            if self.run_update() is False and self.state != 'blocked':
                self.state = "failed"
            th._task.delay = get_next_time(self.schedule_time)
            yield

    def cancel(self):
        if not self.managed_updates:
            self.state = "cancel"


updater = Updater()

if __name__ == "__main__":
    pass
    # if updater.check_update():
    updater.update()
