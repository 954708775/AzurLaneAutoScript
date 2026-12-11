# ALAS 魔改测试分支

这个分支基于上游 `1be8b436e4039c5df2de6aef66df2f9142bf0f66`。包含国服主线物资上限退出和延后、战败与残留结算恢复、任务奖励防误触、委托与科研保护、关闭活动时保留关卡选择，以及 WebUI 的安全更新和维护交接。

逐项核对上游行为、修改目的、回归入口和可独立开关或替换的项，见[和官方上游的差异与修改目的](custom-changes.md)。

## 启动

1. 使用适合目标平台的 ALAS Python 3.7 环境。从零安装可参考上游的 `requirements.txt` 和 `deploy/docker/Dockerfile`。实跑回归使用 macOS 上的 x86_64 CPython 3.7.6（Apple Silicon 经 Rosetta），NumPy 1.16.6、OpenCV 4.6.0.66、PyAV 10.0.0。macOS 安装 PyAV 时如需从源码构建，使用同架构的 FFmpeg 开发库和 pkg-config。
2. 在克隆目录新建 `config/deploy.yaml`，添加以下设置。若已有此文件，合并字段即可。 `GitExecutable` 可使用 PATH 上的 Git。

   ```yaml
   Repository: https://github.com/954708775/AzurLaneAutoScript.git
   Branch: benny/alas-custom-test-20261211
   GitExecutable: git
   AutoUpdate: false
   CheckUpdateInterval: 0
   AutoRestartTime: null
   ```

3. 运行 `python gui.py --host 127.0.0.1 --port 22267`，打开本机 WebUI，配置自己的新档案和模拟器连接，再手动启动任务。用其他测试方案时可换端口及档案。

## 可选的本地机制

- 物资保护适用于国服官方包的 `alas` 档案和主线任务，可靠读到余额低于 530000 时解除挂起。要调整恢复线，可新建 `config/local-recovery/material-cap-alas-policy.json`，内容如 `{"safe_line": 530000}`。这次快照的活动关卡逻辑仅保留关闭活动时的选择，国服活动物资双线候选尚未并入。
- 如需暂停所有外部通知，创建空文件 `config/local-recovery/disable-notifications`。物资、奖励和更新组件生成本地状态时，通知仍按自己的配置处理。
- 普通 WebUI 可单独运行。要接入自己的守护进程，`module/webui/local_recovery.py` 提供本地文件桥接。可用 `{"enabled": false, "root": "<当前克隆目录的绝对路径>"}` 作为 `config/local-recovery/policy.json` 的起点。托管 WebUI 适配器位于 `module/webui/managed/`，需要使用 fork 的 POSIX Python 和自行配置的外部控制进程。控制进程可通过 `ALAS_MANAGED_MODE_FILE` 显式指定其启动门禁文件。
- 自用的 watchdog、更新控制器、启动代理、模拟器标识、档案、恢复状态、截图和历史回执均属于本机部署。此分支中的回归画面由仓库识别素材合成。

## 回归验证

```sh
python -m unittest discover -s tests/os -v
python -m unittest discover -s tests/config -v
```

托管 WebUI 测试在 POSIX 上使用回环地址和临时端口。其模拟游戏 worker 用例需要额外的隔离夹具。运行上游完整套件可在 Python 3.7 下安装 `pytest==7.4.4`。上游截图比对用例还需要本地 `collection/` 截图库。
