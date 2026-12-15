<p align="center">
  <img src="pics/readme-banner.svg" alt="Bird Bot 横幅：戴着游戏耳机的蓝色小鸟，搭配语音与组队图标" width="100%">
</p>

<h1 align="center">Bird Bot</h1>

<p align="center">
  <strong>面向游戏社区的模块化、自托管 Discord Bot</strong>
</p>

<p align="center">
  <a href="README.md">English</a>
  ·
  <a href="#功能">功能</a>
  ·
  <a href="docs/zh-CN/FEATURES.md">功能参考</a>
  ·
  <a href="docs/zh-CN/ARCHITECTURE.md">架构说明</a>
</p>

<p align="center">
  <a href="docs/zh-CN/CHANGELOG.md">
    <img src="https://img.shields.io/badge/CURRENT_RELEASE-v2.2.3-5865F2?style=for-the-badge&amp;logo=discord&amp;logoColor=white" alt="Bird Bot v2.2.3">
  </a>
  <a href="https://www.python.org/">
    <img src="https://img.shields.io/badge/PYTHON-3.12-3776AB?style=for-the-badge&amp;logo=python&amp;logoColor=white" alt="Python 3.12">
  </a>
  <a href="https://discordpy.readthedocs.io/">
    <img src="https://img.shields.io/badge/DISCORD.PY-2.7.1%2B-5865F2?style=for-the-badge&amp;logo=discord&amp;logoColor=white" alt="discord.py 2.7.1 或更高版本">
  </a>
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/LICENSE-MIT-2EA44F?style=for-the-badge&amp;logo=opensourceinitiative&amp;logoColor=white" alt="MIT 许可证">
  </a>
</p>

<p align="center">
  Bird Bot 将临时语音房、组队工具、成就、积分经济、工单、管理与服务器运维整合在一个模块化服务中。<br>
  用户文案由 locale 包管理，持久化数据保存在运营者本地的 SQLite 数据库、日志和备份中，并可启用 SQLCipher 静态加密。
</p>

<p align="center">
  <a href="https://discord.gg/birdgaming">
    <img src="https://discord.com/api/guilds/1146359014968537089/widget.png?style=banner2" alt="加入 Bird Gaming Discord" width="550">
  </a>
</p>

> 上方链接的 Bird Gaming Discord 是项目的公开样例部署，服务于中文社区；这不代表 Bird Bot 只适用于中文社区。
>
> Bird Bot 当前每个进程只支持一个 Discord 服务器。仓库提供完整的 `zh_CN` 样例 locale，并将其作为回退语言。添加其他语言时，需要提供对应的 `bot/locales/<lang>/` locale 包；slash 命令说明还需要在 `bot/utils/slash_translator.py` 中添加 locale 映射。

## 功能

| 领域 | Bird Bot 提供的功能 |
| --- | --- |
| 语音房与组队 | 临时语音房、房间控制面板、带贴纸的组队邀请和创房提醒、按游戏分组并自动分页的实时组队板 |
| 社区欢迎 | 欢迎图片、欢迎频道消息和可配置的欢迎私信 |
| 成就与身份组 | Components v2 成就进度页；消息、反应、语音时长和签到成就；排行榜；身份组领取面板；个性签名 |
| 积分商店 | 每日签到、补签、余额和交易记录。可独立开启私人房间与渐变昵称月卡 |
| 工单 | 基于 thread 的工单、按类型分配管理员、持久化控件、状态跟踪和统计 |
| 管理 | 永久封禁、临时封禁、禁言、`@everyone` 垃圾消息防护、通知频道和重启后恢复临时封禁 |
| 邀请管理 | 过期邀请清理、邀请归因、批量池化结算、排行榜和可配置积分奖励 |
| 抽奖与游戏 | 持久化抽奖、D&D 骰子表达式和互动式 SpyMode 游戏 |
| 运维 | 日志查看、语音活动报告、自动数据库备份和手动备份 |

对应功能支持持久化 Discord 面板时，Bot 会在重启后恢复面板。部署者可以通过功能开关只加载需要的 cog。

按命令查看具体行为和注意事项，请阅读[功能参考](docs/zh-CN/FEATURES.md)。运行时边界和共享模块见[架构说明](docs/zh-CN/ARCHITECTURE.md)。

## 预览

[渐变昵称月卡](docs/zh-CN/FEATURES.md#privateroomcog)支持冰川、落日、星云和可选的萤火。月卡有效期内可免费切换所有已启用的配色。

![冰川、落日、星云、萤火四款渐变昵称配色](resources/images/shop/gradient-roles-4.png)

| 组队面板 | 成就面板 | 排行榜面板 |
| --- | --- | --- |
| ![组队面板](pics/discord-intent-review/teamup-panel.png) | ![成就面板](pics/discord-intent-review/achievement-panel.png) | ![排行榜面板](pics/discord-intent-review/rank-panel.png) |

## 环境要求

- Python 3.12 或更高版本；仓库通过 `.python-version` 固定使用 Python 3.12.3
- 使用 [`uv`](https://docs.astral.sh/uv/) 管理锁定环境
- 一个带 Bot 用户的 Discord 应用
- 已启用 Discord **Server Members Intent** 和 **Message Content Intent**
- 主机能够写入配置的数据库、日志和备份路径

Bird Bot 不申请 Presence Intent。最简单的初始权限配置是同时使用 `bot`、`applications.commands` scope 和 Administrator 权限。完成所有已启用功能的验证后，运营者可以收紧权限；InviteGuard、临时语音房、工单、管理和身份组分配仍需对应的 Discord 权限。

## 快速开始

### 1. 创建 Discord Bot

在 [Discord Developer Portal](https://discord.com/developers/applications) 中：

1. 创建应用并添加 Bot 用户。
2. 在 Bot 设置中启用 **Server Members Intent** 和 **Message Content Intent**。
3. 使用 `bot` 和 `applications.commands` scope 邀请 Bot。
4. 记录 Bot token、服务器 ID 和管理员频道 ID，供配置使用。

如果应用需要提交 Discord 特权 Intent 审核，请阅读 [Discord 权限申请指南](docs/zh-CN/DISCORD_INTENT_APPLICATION_GUIDE.md)。

### 2. 安装项目

```bash
git clone https://github.com/MrZoyo/Bird-Bot.git
cd Bird-Bot
uv sync --python 3.12.3
```

直接依赖定义在 `pyproject.toml` 中，`uv.lock` 用于复现环境。`requirements.lock` 只是兼容性导出文件，请勿手动编辑。

### 3. 创建本地配置

复制主配置模板和计划启用功能的模板：

```bash
cp bot/config/main.yaml.example bot/config/main.yaml
cp bot/config/voicechannel.yaml.example bot/config/voicechannel.yaml
```

在 PowerShell 中将 `cp` 替换为 `Copy-Item`。

编辑 `bot/config/main.yaml`，至少设置：

- `token`
- `guild_id`
- `admin_channel_id`
- 数据库和日志路径（默认值不适合当前部署时）
- `features` 下的每个开关

禁用所有尚未配置的功能。启用的 cog 如果缺少必需配置或配置为空，会在启动时跳过，相关命令也不会注册。

真实的 `bot/config/*.yaml` 文件包含部署 ID 和敏感信息，因此已被 git 忽略。只提交脱敏后的 `*.yaml.example` 模板。

### 4. 启动 Bot

```bash
uv run python run.py
```

Bird Bot 启动时会加载已启用的 cog，恢复持久化视图和后台任务。只有全部启用项都加载成功时才同步命令。缺配置或加载失败时，请检查日志，修复后重启。管理员频道内的 `!synccommands` 也执行相同的完整性检查。

## 配置

`bot/main.py::COG_SPECS` 是现役 cog 及其必需配置文件的权威来源。

| 功能键 | Cog | 必需本地配置 |
| --- | --- | --- |
| `voicechannel` | 临时语音房 | `voicechannel.yaml` |
| `welcome` | 欢迎图片、频道消息和私信 | `welcome.yaml` |
| `invitation` | 组队关键词检测与邀请 | `invitation.yaml` |
| `invite_guard` | 邀请清理、归因、排行榜和奖励 | `invite_guard.yaml` |
| `dnd` | D&D 骰子 | 无 |
| `checkstatus` | 日志和语音状态工具 | 无 |
| `achievements` | 成就与排行榜 | `achievements.yaml` |
| `spymode` | SpyMode 游戏 | 无 |
| `giveaway` | 抽奖 | `giveaway.yaml` |
| `role` | 身份组领取与签名 | `role.yaml`、`achievements.yaml` |
| `backup` | 数据库备份 | 无 |
| `tickets` | 基于 thread 的工单 | `tickets.yaml` |
| `shop` | 签到与积分经济 | `shop.yaml` |
| `privateroom` | 积分商店、私人房间与渐变昵称月卡 | `privateroom.yaml`、`role.yaml` |
| `ban` | 封禁、临时封禁和禁言 | `ban.yaml` |
| `teamup_display` | 组队展示板 | `teamup_display.yaml` |

配置遵循四条规则：

1. `./data/bot.db` 等相对路径从仓库根目录解析，而不是从进程工作目录解析。
2. 用户可见文案放在 `bot/locales/<lang>/`；运行时 ID、路径、颜色、价格、限制和内容元数据放在 YAML 配置中。
3. 可变的初始化数据（包括语音房入口规则和工单类型）保存在 SQLite 中，并通过 Discord 命令管理。
4. `welcome_text` 保留在 `welcome.yaml`，因为部署通常会在其中嵌入服务器专用 URL 和自定义 emoji ID。

## 首次 Discord 初始化

Bot 上线后，只初始化已启用的功能：

| 功能 | 常用初始化命令 |
| --- | --- |
| 临时语音房 | `/vc_add`、`/vc_list`、`/vc_remove` |
| 组队展示板 | `/teamup_init`、`/teamup_type_add`、`/teamup_type_list` |
| 工单 | `/tickets_init`、`/tickets_add_type`、`/tickets_admin_list` |
| 签到经济 | `/create_checkin_embed` |
| 积分商店 | 出售房间时先运行 `/privateroom_init`，再用 `/privateroom_setup <channel>` 发布面板。只卖月卡时跳过第一步 |
| 身份组与签名面板 | `/create_role_pickup`、`/create_starsign_pickup`、`/create_mbti_pickup`、`/create_gender_pickup`、`/create_signature_pickup` |
| 邀请排行榜 | `/invite_create_embed`、`/invite_sync` |
| 欢迎流程 | `/testwelcome` |

Discord 命令选择器会显示 slash 命令说明和选项帮助。部分管理命令只能在 `main.admin_channel_id` 中运行，或要求功能专属的身份组和用户权限。

## 数据、隐私与加密

Bird Bot 只保存已启用功能所需的状态，包括 Discord ID、面板位置、成就、余额、工单、管理记录、邀请归因、日志和备份。项目本身不会把这些数据发送到其运营的托管服务。

不要把以下文件提交到版本库或发到支持频道：

- `bot/config/*.yaml`
- `.env` 和 `.local_secrets/`
- `data/*.db`
- 日志和数据库备份
- SQLCipher 密钥

数据库加密由以下环境变量控制：

| 变量 | 用途 |
| --- | --- |
| `DCGSH_DB_KEY` | 直接提供 SQLCipher 密码 |
| `DCGSH_DB_KEY_FILE` | 从文件读取密码 |
| `DCGSH_DB_CREATE_KEY_FILE=1` | 密钥文件不存在时生成一次 |
| `DCGSH_DB_REQUIRE_ENCRYPTION=1` | 未配置加密密钥时拒绝启动 |

`run.py` 会读取仓库根目录下被忽略的 `.env`，但不会覆盖启动器已经提供的变量。生产部署应使用主机环境变量或 secret manager。

投入生产前请阅读[隐私与数据处理说明](docs/zh-CN/PRIVACY.md)，其中包含完整数据清单、保留规则、备份说明和从明文 SQLite 迁移到 SQLCipher 的流程。

## 升级部署

升级前备份 `main.db_path` 指向的数据库。如果启用了加密，请一并备份对应的 SQLCipher 密钥文件。Bot 运行期间请使用在线备份，确保包含预写日志中已提交的数据。

本服定制可放进 Git 忽略的 `local/locales/<lang>/` 和 `local/images/`。文案只需填写要覆盖的键，图片按相对路径逐个覆盖。升级前备份这两个目录。[定制示例和兼容规则](docs/zh-CN/ARCHITECTURE.md#生产环境定制)

如果生产服务器仍在 `bot/locales/` 或 `resources/images/` 中直接修改已跟踪的文件，升级时保留这些修改。

```bash
git stash push -m "production overrides"
git pull --ff-only
git stash pop
uv sync --frozen --python 3.12.3
```

检查上游配置模板变化，并把相关新键应用到本地 YAML。重启 Bot，检查启动日志中是否有跳过的 cog 或迁移错误。

需要时，数据库 schema 迁移会在启动阶段执行。生产 checkout 包含服务器专用 locale 或图片修改时，切勿使用 `git reset --hard` 或其他强制覆盖式更新。

### 从 2.2.2 升级到 2.2.3

语音房只要对 `@everyone` 可见，房主单独屏蔽成员或身份组后仍可使用 `/invt`、关键词组队和组队板。被屏蔽的人可能在公开招募中看到招募内容和房间链接，链接不会赋予查看或连接权限。独立来源频道的展示限制保持不变。

无需迁移数据库、更改配置或更新依赖。

### 从 2.2.1 升级到 2.2.2

无需迁移数据库或更新依赖。保留本服定制并合并新增文案。启用私人房助力加成时，请确认 `role.signature.helper_role_id` 有效，关闭加成可设置 `privateroom.booster_discount_hours: 0`。确认需要上组队板的来源和语音房对默认身份组可见，且没有明确禁止查看的权限覆盖。

### 从 2.2.0 升级到 2.2.1

无需迁移数据库或更新依赖。保留本服定制，合并工单、私人房、状态查询、内鬼局、骰子和临封预告的文案更新。

### 从 2.1.1 升级到 2.2.0

- 在备份副本上演练[升级与回退](docs/DEPLOYMENT.md)。InviteGuard v4 新增 `invite_pending_rewards` 表，保存新归因的待发奖励。历史计数保持不变，不触发补发。回退时保留新表，以便再次升级后重试待发奖励。
- 合并 `bot/locales/zh_CN/` 下 `main.yaml`、`backup.yaml`、`shop.yaml`、`privateroom.yaml`、`tickets.yaml` 和 `ban.yaml` 的新增文案，核对 `commands.yaml` 的私人房撤销说明。重启后检查命令同步和未结工单按钮。Bot 离线期间删除的讨论串可能仍有对应的未结工单，请单独核对。

### 从 2.1.0 升级到 2.1.1

如需启用萤火，按[商店说明](docs/zh-CN/FEATURES.md#privateroomcog)创建身份组并设置 `gradient.role_ids.firefly`。原三色配置可继续使用，无需迁移数据库。

### 从 2.0.12 升级到 2.1.0

- **商店**默认只卖房间。按[积分商店说明](docs/zh-CN/FEATURES.md#privateroomcog)配置三个渐变身份组后，再开启月卡。已有面板会自动更新，切勿用 `/privateroom_reset` 刷新。
- **组队板**会在原消息中转为 Components V2，保留链接并自动分页。Discord 无法把该消息转回 Embed，请先阅读[部署与回退说明](docs/DEPLOYMENT.md)。[组队板配置](docs/zh-CN/FEATURES.md#teamupdisplaycog)包含贴纸回退和空板入口。
- **升级前**先备份数据库、密钥和本地定制。相关模块启动时会新增 `shop_gradient_passes` 和 `teamup_display_pages` 两张表。原 `/achievement_ranking` 用户请改用 `/rank [date]`。

### 早期版本升级记录

2.0.12 修正邀请总榜和月榜同分排序：更早达到当前邀请数的人优先。升级前备份加密数据库，启动时自动应用 InviteGuard v3 新增列迁移；已结算月榜不重算。生产发布默认遵循[最小停机部署流程](docs/DEPLOYMENT.md)。

2.0.11 启动时只恢复未关闭工单的控件，已关闭历史不再进入恢复队列或增加分批等待。重复或并发触发 ready 事件时保留已成功的恢复结果，失败操作仍可重试。`/tickets_refresh_buttons` 继续支持修复未关闭和已关闭工单的控件。从 2.0.10 升级无需数据库迁移、依赖、配置或 locale 变更，详见[工单说明](docs/zh-CN/FEATURES.md#ticketscog)。

2.0.10 修复组队回复借机器人转发全体或身份组提及的问题。邀请文本和展示的签名会移除 `@everyone`、`@here`、`<@ID>`、`<@&ID>`，保留 `<@!ID>` 显示。新邀请只允许通知发起人；满员更新和组队看板禁用全部提及通知。历史内容在渲染时清理。从 2.0.9 升级无需数据库迁移、依赖、配置或 locale 变更，详见[组队邀请说明](docs/zh-CN/FEATURES.md#createinvitationcog)。

2.0.9 恢复满员前原来的 Discord 频道链接外观，将名称单独保存在可空的 `voice_channel_name` 列，保留删除房间和重启后的名称恢复。启动时自动进行新增列迁移，升级前备份数据库；依赖及 30 小时助力福利保持不变。

2.0.8 修复房间删除或缓存缺失后，结束邀请丢失房间名称的问题；私人房间助力用户默认增加 30 小时语音时长。已有部署需将运行配置的 `privateroom.booster_discount_hours` 改为 `30`，并随代码部署新增邀请 locale 键，保留服务器定制文案。从 2.0.7 升级无需增加依赖或迁移数据库；邀请排行榜继续使用原来的提及样式。

2.0.7 用 `/ga_change` 确认面板替代 `/ga_description`，可修改进行中的抽奖并保留已有报名；新门槛只约束之后的报名。同时修复编辑消息后上传图片重复显示的问题。从 2.0.6 升级无需增加依赖或迁移数据库。代码与新增 locale 键须一起部署，启动后确认命令同步已注册 `/ga_change` 并移除 `/ga_description`。详见[抽奖功能说明](docs/zh-CN/FEATURES.md#giveawaycog)。

2026-10-01 修复保持版本 2.0.9，恢复组队展示板五分钟下榜。同房间重新发布会重新计时，到期后在下一次两分钟刷新时移除，不结束邀请或禁用满员按钮。看板超出容量时保留完整条目并提示未显示数量。代码与新增 `teamup_display.messages.overflow` locale 键须一起部署，保留服务器文案；无需数据库迁移或依赖更新。

2.0.6 增加持久化房间邀请生命周期和启动迁移。邀请保持活跃直到满员、新邀请替换或房间删除，展示时限独立控制；两个满员入口共用邀请状态，邀请按钮支持重启后继续使用。切换前在加密备份上演练迁移，保留服务器专用文案，并在旧进程停止后迁移。旧版到期清理器与新状态不兼容；迁移完成后若启动失败，应保留当前数据库并按[邀请升级说明](docs/refactoring/ROOM_INVITATION_LIFECYCLE.md)修复前进。偶发 Discord `10062` 已增加应答诊断，其具体延迟原因仍待确认。

从 2.0.5 之前版本升级时，还需留意：2.0.5 包含月度邀请排行和InviteGuard/Shop增量迁移。切换前应安装锁定的 `tzdata` 依赖，并在私有数据库备份上验证新版。`monthly_enabled: true` 为默认值，首次启动会将现有累计邀请数一次性计入启用月份，以后各月只统计新增。确认 `monthly_timezone: Europe/Berlin` 并保留已有排行榜频道和消息ID。结算和私信规则见[InviteGuard功能说明](docs/zh-CN/FEATURES.md#inviteguardcog)。

为缩短停机，先在旧进程运行期间获取代码、准备依赖、验证备份并完成隔离测试；仅在切换代码和执行启动迁移时停止旧进程，然后立即通过该部署现有的服务或启动器恢复。确认Discord登录、模块加载、数据库完整性、邀请迁移、定制文案和面板恢复后，再更新下一台服务器。仅在邀请迁移尚未提交时可以直接回退代码；迁移后应保留当前数据库并按邀请恢复说明处理。数据库接受新活动后，不要用旧备份覆盖。

## 从 2.0 之前的 JSON 配置迁移

Config 2.0 使用 YAML、locale 文件和数据库中的可变初始化数据。请使用旧配置和数据库的副本测试迁移：

```bash
uv run python tools/migrate_config_to_yaml.py
# 检查 tools/migration_report.md 和生成的 YAML/locale 输出。
uv run python tools/seed_db.py
```

迁移会将旧的 `config_tickets_new.json` 数据映射到当前工单系统，并跳过已移除的 RatingCog 和旧 TicketsCog 来源。迁移输出可能包含真实 Discord ID，因此已被 git 忽略。

## 项目结构

```text
.
├── run.py                    # 加载本地环境并启动 Bot
├── bot/
│   ├── main.py               # Bot 工厂、功能注册、cog 加载和命令同步
│   ├── cogs/                 # 现役功能包
│   ├── config/               # 公开 *.yaml.example 和本地 ignored *.yaml
│   ├── locales/              # 用户可见的 locale 文案
│   └── utils/                # 配置、数据库、i18n、日志、媒体和共享工具
├── resources/                # 运行时字体和图片
├── docs/                     # 功能与架构等详细文档
├── tools/                    # 迁移、加密、locale 检查和维护工具
├── tests/                    # 离线 pytest 和模拟 Discord 交互测试
├── data/                     # 本地数据库和日志；运行时文件被忽略
└── backup/                   # 自动和手动数据库备份
```

每个现役 cog 都是 `bot/cogs/` 下的一个包。运行时数据库访问统一通过 `bot.utils.db_connect.connect_database()`，让明文 SQLite 和 SQLCipher 部署共用同一连接路径。

## 开发

安装测试和 lint 依赖：

```bash
uv sync --frozen --extra test --extra lint --python 3.12.3
```

按以下顺序运行本地检查。

```bash
uv lock --check
uv pip check --python .venv
uv run --no-sync python -m ruff check bot tests tools
uv run --no-sync python -m compileall -q bot tests tools
uv run --no-sync python -X utf8 tools/check_locales.py
uv run --no-sync python -m pytest -q
```

公开仓库的 [CI 工作流](.github/workflows/ci.yml) 在推送到 `main`、向 `main` 发起拉取请求或手动触发时运行。自动化测试使用临时数据库和模拟 Discord 交互。权限、命令同步、重启后的持久化视图、rate limit、私信和客户端渲染仍需在测试服务器验证。

贡献前请阅读 `CLAUDE.md`。它定义了当前架构、日志格式、迁移规则、测试命令和安全要求。现役文档与测试应始终和 `bot/main.py::COG_SPECS` 一致；NotebookCog、RatingCog 和旧的 channel-based TicketsCog 已停用。

## 文档

| 文档 | 用途 |
| --- | --- |
| [功能参考](docs/zh-CN/FEATURES.md) | 现役 cog 的详细行为、命令、默认值和注意事项 |
| [架构说明](docs/zh-CN/ARCHITECTURE.md) | 运行流程、数据归属、数据库层、UI 和扩展点 |
| [更新日志](docs/zh-CN/CHANGELOG.md) | 最新版本中文摘要和英文完整历史入口 |
| [隐私与数据处理](docs/zh-CN/PRIVACY.md) | 存储数据、特权 Intent、保留规则、备份和 SQLCipher |
| [Discord 权限申请指南](docs/zh-CN/DISCORD_INTENT_APPLICATION_GUIDE.md) | Discord 特权 Intent 申请填写说明 |
| [旧实现归档说明](docs/zh-CN/LEGACY_ARCHIVE.md) | 旧实现和旧模板的归档位置 |

## 许可证

Bird Bot 使用 [MIT License](LICENSE)。
