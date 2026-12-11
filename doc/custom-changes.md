# ALAS 魔改测试分支与官方上游的差异

官方上游为 `LmeSzinc/AzurLaneAutoScript`。共同基线是 `1be8b436e4039c5df2de6aef66df2f9142bf0f66`，即上游合并 PR #6244 的提交。下面列出的运行代码、素材和测试来自该基线之后的快照提交 `53a427b195012a70b29182dabb8262c20b032908`。本说明和 README 入口是后续文档变更。[官方上游](https://github.com/LmeSzinc/AzurLaneAutoScript) · [基线提交](https://github.com/LmeSzinc/AzurLaneAutoScript/commit/1be8b436e4039c5df2de6aef66df2f9142bf0f66) · [与测试分支比较](https://github.com/LmeSzinc/AzurLaneAutoScript/compare/1be8b436e4039c5df2de6aef66df2f9142bf0f66...954708775:benny/alas-custom-test-20261211)

PR #6244 中的日服科研切页、蓝图和明石识别素材，以及更早合入的大世界步数识别 `bf6775621`，都随共同基线继承。本分支额外加入步数识别回归测试。科研的本地逻辑改动是下文的 E 类项目过滤。依赖清单和部署模板也沿用上游。

在有完整基线历史的克隆中可直接复核。

```sh
git log --oneline 1be8b436e4039c5df2de6aef66df2f9142bf0f66..HEAD
git diff --stat 1be8b436e4039c5df2de6aef66df2f9142bf0f66 HEAD
git diff 1be8b436e4039c5df2de6aef66df2f9142bf0f66 HEAD
```

## 出击与日常任务

### 国服主线物资到顶

**上游行为。** 自动搜索有常规油量、物资和队伍检查，没有对这条出击弹窗建立可跨进程恢复的任务挂起。

**分支行为与目的。** 国服官方包的 `alas` 档案在跑 `Main`、`Main2`、`Main3` 的主线或困难主线时，自动搜索同时匹配 1280×720 画面里的提示标题、正文与取消按钮。先记录待退出状态，再取消并核实已到安全主页，避免继续出击或误按其他弹窗的确认。无法验证退出时请求人工接管。挂起期间，调度空闲时原本的关游戏策略会改为留在当前页面，便于复查。

**默认与替换。** 触发条件是游戏弹窗。挂起后每 30 分钟复查，主页连续三次、两种 OCR 读法一致且余额**低于** 530000 才恢复。可通过 `config/local-recovery/material-cap-alas-policy.json` 的 `safe_line` 调整恢复线。可用独立档案避开这条针对 `alas` 的路径，同一档案无专用关闭开关。对照其他实现时，可成组替换出击触发、`alas.py` 调度钩子、状态和识别素材。验证可用三张模板合成画面调用 `material_warning()`，再模拟 `read_balance()` 返回 530000、529999 或无读数，观察延后或放行。[物资保护源码](../module/campaign/material_cap.py) · [出击触发](../module/combat/auto_search_combat.py) · [调度钩子](../alas.py)

### 战败关闭与残局恢复

**上游行为。** 战斗结算有既有的评级、经验和掉落处理。通用页面定位缺少专门接续存量战斗的等待和结算分支，国服这一种战败覆盖层也没有专门的关闭识别。

**分支行为与目的。** 国服战败标题和关闭标签同时匹配才点击关闭，接入自动搜索、结算和通用页面定位。页面定位恢复时最多用约 240 秒处理存量战斗，无点击等待正在进行的战斗，只推进可识别的结算画面，避免把战斗中画面当成领奖页或重新发起出击。

**默认与替换。** 国服战败关闭及通用残局恢复随代码生效，没有独立配置。替换识别方案时可以分别比较国服战败匹配和通用页面定位，保留各自的误触回归。测试覆盖缺少关闭标签、非国服、正在战斗、胜利和未知画面。[战败识别](../module/combat/combat.py) · [页面定位](../module/ui/ui.py) · [战败回归](../tests/os/test_defeat_recovery.py) · [等待回归](../tests/os/test_recovery_combat_wait.py)

### 任务领奖与库存提交

**上游行为。** 任务页优先尝试批量领取，随后沿用通用弹窗确认和领取循环。

**分支行为与目的。** 国服命中库存提交标题时优先取消。标题和天妇罗标签同时命中，才记为已知批领故障。按服务器日期记住该档案的故障，在当天跳过混合批领，改为日常和周常逐项领取。类似画面反复确认、列表无进展、未知弹窗或找不到单领按钮时限制重试；异常领取范围默认冷却 30 分钟。普通油、物资、经验奖励照常独立处理。

**默认与替换。** 初始仍允许正常批领，防护状态写入 `config/local-recovery/reward-claim-<档案>.json`。继承的 `Reward_CollectMission` 与 `Reward_CollectWeeklyMission` 分别控制日常和周常整项领取，默认都为真，不能用来只关闭误触防护。比较替代方案时把任务领奖、状态和提交弹窗模板一起换，用新档案区分状态。回归包含正常确认、故障日回退、日切和损坏状态。[任务领奖](../module/reward/reward.py) · [批领状态](../module/reward/claim_guard.py) · [领奖回归](../tests/os/test_reward_bulk_bug.py)

### 委托油满与科研消耗

- **委托油满。** 上游捕获 `OilMaxed` 后尝试运行后宅食物流程消耗油。本分支在已有 `Dorm_Feed=false` 时把委托延后 30 分钟并结束本次任务，避免关闭喂食后仍触发该流程。默认值仍为 `true`，开启时沿用原有恢复路径。此行为可单独用已有后宅设置对照。[委托实现](../module/commission/commission.py) · [委托回归](../tests/os/test_safe_resume.py)
- **科研。** 上游按项目实际消耗与箱子库存筛选，允许满足条件的 E 类项目。本分支在 `Research_UsePart=do_not_use` 时直接过滤 E 类，包括强制选项目的分支，避免间接开箱或拆装备。默认 `always_use` 沿用上游；使用其他现有值可避开这条附加过滤。此规则与委托设置独立。[科研选择实现](../module/research/selector.py) · [科研回归](../tests/os/test_safe_resume.py)

### 关闭活动时保留关卡选择

**上游行为。** 配置更新发现旧活动 ID 不在当前服务器列表时，可能在写入其他设置时将其替换为当前首选活动。

**分支行为与目的。** `Event` 系列及 `GemsFarming` 的调度在写入前后均明确关闭时，保留符合 `event_YYYYMMDD_<服务器>` 格式的旧 ID，避免无关保存改掉选择。重新启用时按当前支持的选项解析。显式调试绑定可以用当前活动执行，同时保留磁盘上的旧选择。Raid 和 Coalition 仍使用原有选项更新策略。

**默认与替换。** 条件来自任务已有的 `Scheduler.Enable`，没有新的迁移开关。可以用一个关闭任务的临时配置，对照无关写入、重新启用及显式绑定三种场景。替换迁移逻辑时需同时检查配置更新与运行时绑定。[配置迁移](../module/config/config_updater.py) · [运行时绑定](../module/config/config.py) · [活动回归](../tests/config/test_disabled_event_selection.py)

### 图像边界与大世界步数回归

上游的图像包围盒扫描对满足宽度条件的 `uint8` 行直接尝试 64 位视图。分支额外检查数组是否 C 连续，切片或翻转产生的非连续图像改用逐行归约，避免 NumPy 视图转换出错。该修复无设置，可单独替换并用 ROI、负步长和连续图像对照。大世界步数核心代码来自上游，本分支只增加模板读数和兼容性回归。[包围盒实现](../module/base/utils.py) · [包围盒回归](../tests/os/test_bbox_runtime_compat.py) · [步数回归](../tests/os/test_walk_counter_native_safety.py)

## WebUI、更新与值守

### 普通 WebUI 的安全更新

**上游行为。** WebUI 先等 worker 退出，等待十分钟可强制停止，然后执行 Git 安装与 pip。普通 Git 安装路径可执行 `reset --hard`。

**分支行为与目的。** 先在临时副本对配置的 `origin/<Branch>` 目标提交检查本地改动、配置迁移和八组关键回归，才等待标准 `alas` worker 退出。来源不符、分叉、暂存改动、冲突、依赖变化、超过 60 个变更文件、活动更新策略启用或关键回归缺失均会阻止应用。配置预检只容许前后都关闭的任务变更活动 ID。应用时重新检查并只做 fast-forward，不执行 pip；取消或等待超时不强杀，也不恢复已手动停止的实例。重载清单即使为空也优先于启动参数，避免重新启动已停实例。

**默认与替换。** 模板仍为 `AutoUpdate: true`、`CheckUpdateInterval: 5`、`AutoRestartTime: 03:50`、`EnableReload: true`。试其他更新方案可在部署设置里用 `AutoUpdate: false`、`CheckUpdateInterval: 0`、`AutoRestartTime: null` 分别关闭部署安装器更新、后台轮询、计划更新，再由自己的方案管理测试副本。打开 WebUI 更新页仍会检查更新，手动安装仍走本分支安全预检。预检需要已有的 `config/alas.json`、本机 Git 及与 `origin` 一致的仓库配置。[安全更新源码](../module/webui/safe_update.py) · [更新状态](../module/webui/updater.py) · [预检回归](../tests/os/test_safe_update.py) · [更新状态回归](../tests/os/test_updater_state.py)

另有可单独选用的 `config/local-git-guard.py`。把它配置为 `GitExecutable` 时，它从 PATH 找 Git，并在受跟踪文件有改动或检查失败时拦截直接调用的 `reset --hard`。未跟踪文件不在这个包装器的保护范围。改用 `GitExecutable: git` 即可绕过包装器，WebUI 安全预检仍有效。[Git 包装器](../config/local-git-guard.py) · [包装器回归](../tests/os/test_safe_resume.py)

### 调度维护和可替换的托管控制器

**上游行为。** 普通 GUI 启动 worker、按更新事件等待退出，并使用常规更新界面。

**分支行为与目的。** 将维护暂停放在调度边界，核对进程身份、阻止维护期间新启动，并允许已经停在边界的 worker 正常退出。取消维护时保留手动停止决定。macOS worker 使用 `spawn`，避免继承 GUI 线程中的日志锁，其他平台沿用默认进程启动方式。可选的托管适配器在通过源码摘要校验后启动 WebUI，初始封住 worker 启动，并把检查和安装请求交给控制器。控制器不可用时，托管页不会改走普通更新流程。

**默认与替换。** 普通 `python gui.py` 独立可用。托管模式需要支持 `fork` 启动方式的 POSIX Python、文件摘要清单、继承的锁和控制管道。替换控制器时，由新控制器实现相同的启动、维护和恢复协议。可选的 `ALAS_MANAGED_MODE_FILE` 只提供普通直启的门禁。托管页按服务器展示缓存的更新说明，安装按钮还要求缓存与当前 HEAD、待更新起点及验证状态吻合。生成官方更新摘要时，`origin` 必须是官方仓库，与直接克隆 fork 的默认远端不同。内置的历史条目仅在匹配其目标 SHA 时使用。[维护源码](../module/webui/maintenance.py) · [托管入口](../module/webui/managed/gui.py) · [更新说明源码](../module/webui/release_notes.py) · [维护回归](../tests/os/test_maintenance_bridge.py) · [托管回归](../tests/os/test_managed_gui_adapter.py) · [更新说明回归](../tests/os/test_update_release_notes.py)

### 文件恢复桥和通知

- **文件恢复桥。** 上游没有这组本地健康和恢复文件。分支以约 5 秒间隔写健康记录，并核对服务和 worker 身份、120 秒请求时限及停止原因，供外部 watchdog 请求重启普通 `alas` worker。维护进行时或用户手动停止后拒绝恢复。默认关闭，只有 `config/local-recovery/policy.json` 中 `enabled` 为真且根目录匹配当前克隆时才启用。文件消费者可以独立替换，控制字段见源码；维护期间拒绝恢复等行为可结合维护回归核对。[恢复桥源码](../module/webui/local_recovery.py) · [维护回归](../tests/os/test_maintenance_bridge.py)
- **通知。** 上游由配置和通知提供方决定派送。分支增加独立的本地关闭开关，便于隔离测试。默认仍按原通知配置，创建空文件 `config/local-recovery/disable-notifications` 会在加载提供方前阻止经 `handle_notify()` 派送的通知。该开关可独立添加或移除，创建恢复目录本身不影响通知。[通知入口](../module/notify/__init__.py) · [通知回归](../tests/os/test_recovery_combat_wait.py)

## 本机部署与验证范围

- 外部 watchdog、系统启动代理、更新控制器、真实托管清单与恢复回执留在原部署。克隆可以直接使用普通 WebUI，也可接自己的托管控制器。部署级自动重启、外部定时更新与跨进程恢复链需另行接入。
- 模拟器连接、档案、登录及通知凭据、策略和运行状态、历史修复备份、完整实机画面、历史日志、虚拟环境和本机依赖导出均由原部署保管。使用自己的测试档案和模拟器连接。已交付 8 张识别素材，相关回归使用这些素材与上游素材合成画面。
- 国服活动物资双线策略仍是独立候选。测试分支的物资挂起只覆盖上述主线范围。关闭活动时的选择保留不能替代活动物资保护。

在 Python 3.7 环境下可跑 `python -m unittest discover -s tests/os -v` 和 `python -m unittest discover -s tests/config -v`。代码快照验证时，新增用例 87 项通过，一项托管模拟 worker 用例因缺少额外夹具跳过。全量套件因缺少上游 `collection/` 截图库出现的 130 项失败与共同基线逐项一致。独立 WebUI 回环启动及主线物资挂起与释放的模拟通过。Windows、模拟器实机及 macOS 从零安装尚待验证。[启动说明](custom-test-branch.md)
