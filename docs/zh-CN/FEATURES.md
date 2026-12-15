# Bird Bot 功能参考

<p align="center">
  <a href="../../README.zh-CN.md"><img src="https://img.shields.io/badge/README-%E4%B8%AD%E6%96%87%E9%A6%96%E9%A1%B5-2EA44F?style=for-the-badge" alt="返回中文 README"></a>
  <a href="../en/FEATURES.md"><img src="https://img.shields.io/badge/READ_IN-ENGLISH-5865F2?style=for-the-badge&amp;logo=googletranslate&amp;logoColor=white" alt="Read in English"></a>
</p>

最后检查：2026-12-12

本文介绍每个现役 cog 的运行行为和 slash 命令。安装与最短初始化流程见[中文 README](../../README.zh-CN.md)。

`bot/main.py::COG_SPECS` 是现役 cog 及配置依赖的权威来源。Slash 命令名称来自各 cog 的命令装饰器；Discord 显示的本地化说明和选项帮助来自 `bot/locales/zh_CN/commands.yaml`。

## 语音房与组队

### VoiceStateCog

功能键：`voicechannel`
配置：`bot/config/voicechannel.yaml`

VoiceStateCog 将配置的入口频道变为临时语音房启动器。成员进入入口频道后，Bot 创建房间、移动成员、将房间写入 SQLite，并在最后一名成员离开后删除房间。

每个托管房间都有包含四个操作的控制面板：

- 解锁房间；
- 锁定房间；
- 将关联的组队邀请标记为满员；
- 启用或禁用音效板权限。

Cog 会在重启后恢复已记录的面板，并清理 Discord 中已不存在频道对应的数据库记录。入口频道规则保存在 SQLite 中并通过命令管理；`voicechannel.yaml` 保存面板颜色。

| 命令 | 用途 |
| --- | --- |
| `/check_temp_channel_records` | 列出已记录临时房间，帮助定位过期记录 |
| `/vc_add <channel>` | 注册语音入口频道 |
| `/vc_remove [channel] [channel_id]` | 通过频道选择或原始 ID 移除入口频道 |
| `/vc_list` | 列出已注册入口频道 |

### CreateInvitationCog

功能键：`invitation`
配置：`bot/config/invitation.yaml`

CreateInvitationCog 创建带有作者当前语音房直达链接的组队消息。它支持显式 `/invt` 调用，也支持在普通消息中自动检测组队短语。仅处理配置服务器内的邀请。自动检测和 `/invt` 均跳过私有讨论串、忽略频道及其子讨论串，也不会发布隐藏语音房链接。关键词日志仅记录用户、频道和匹配数量。

自动检测首先要求命中“标记 + 人数”：标记可以是 `缺`、`等`、`=`、`＝` 或 `q`。只有这个基本条件成立后，才检查标记前的字符；独立的 `1`、`１` 或 `一` 会选择更柔和的单人提示。例如 `1q4`、`一等全世界` 会命中，而 `1等`、`一q` 和常见用法 `稍微一等` 都不会触发。

长度恰好为 6 个字符，且不含等号、中文或空格的消息会静默忽略。消息包含 `flex`、`rank`、`aram` 或 `hks` 时不应用这条兼容过滤，匹配不区分大小写。

邀请可以包含作者签名。普通消息命中关键词但发起人不在语音房时，机器人会按上面的规则选择普通或单人提醒卡片。`/invt` 在房外使用普通卡片。两者都提供「⚡ 创建公共房间！」按钮，直达 `invitation.default_create_room_channel_id`。忽略列表可以排除指定用户和文字频道。

邀请上的「🚫标记已满」要求发起人仍在原房间。房间控制面板的满员入口要求操作者在该房间。两者都会结束当前招募、移除旧邀请按钮并刷新看板，房间锁定状态不变。

邀请文本和展示的签名会移除 `@everyone`、`@here`、`<@ID>`、`<@&ID>`，保留 `<@!ID>`、频道链接及不含上述过滤片段的普通 `@名字`。新邀请只允许通知发起人：例如 A 的组队内容包含 `<@!B>`，机器人仍显示 B，但不会通知 B。满员编辑禁用全部提及通知。这些规则同时适用于自动识别和 `/invt`，用户原消息和已保存的签名不变。

| 命令 | 用途 |
| --- | --- |
| `/invt [title]` | 为当前语音房创建组队邀请 |
| `/invt_checkignorelist` | 显示被忽略的用户和频道 |
| `/invt_addignorelist <channel>` | 将文字频道加入忽略列表 |
| `/invt_removeignorelist [channel] [channel_id]` | 通过频道选择或原始 ID 移除忽略频道 |

### TeamupDisplayCog

功能键：`teamup_display`
配置：`bot/config/teamup_display.yaml`

TeamupDisplayCog 为现役组队邀请维护一个或多个实时展示板。展示板按照 SQLite 中保存的游戏类型分组，使用房间直达链接，并每两分钟刷新一次。每次刷新都会重新检查来源和语音房。语音房只检查 `@everyone` 的「查看频道」权限，单独屏蔽成员或身份组不影响招募。公开组队板会显示招募内容和房间链接，Discord 仍按房间权限控制访问。邀请来自其他频道时，该频道须对默认身份组可见，且不能有明确禁止查看的权限覆盖。来源受限时，邀请可留在原频道。缺少缓存时暂时隐藏对应条目。

每个房间最多有一条活跃邀请。展示板只显示最近五分钟发布的邀请，可通过 `display.invitation_expire_minutes` 调整；同房间重新发布会重新计时，到期后在下一次刷新时下榜。下榜不结束邀请或禁用满员按钮；两个满员入口共用邀请生命周期处理，邀请回复按钮支持重启后继续操作。满员、新邀请替换或房间删除会结束邀请并移除旧回复按钮。已结束且消息同步完成的历史记录保留 14 天。`display.refresh_interval_minutes` 是兼容字段，后台刷新间隔固定为两分钟。

看板按游戏分组，组内最新招募在前。每队显示经过过滤和长度限制的招募消息、房内当前人数、发起人昵称和相对时间。右侧「进房」使用 Discord 语音频道直链，不创建邀请。暂无招募时，建房按钮放在空板提示右侧，直达 `invitation.default_create_room_channel_id`。未配置入口时省略按钮。

每条 Components V2 看板消息最多展示 10 队。每条消息还受 40 个组件和 4,000 个 UTF-16 文本单元限制。分组较多或文字较长时会提前分页，跨页重复分组标题和整组队数。附页记录在 `teamup_display_pages`，重启后按消息顺序复用，缩页时只回收该看板的多余附页。首条消息沿用原链接。转为 V2 的消息无法改回 Embed，回退旧版前需重新规划展示板入口。

招募、提醒和看板按 `resources/images/teamup/manifest.json` 中的名称匹配本服可用贴纸，使用 Discord 托管的原图链接。新邀请和提醒随机选图。看板按最新邀请固定选图，空板按 UTC 日期选图。仓库附带 31 张原版 GIF 和帧数、校验值清单。图片文件本身不会上传到服务器的贴纸列表。没有可用贴纸时，邀请和提醒优先使用发起人头像，再尝试机器人头像。看板直接尝试机器人头像。没有头像时省略缩略图。

看板渲染每条内容时都会应用邀请文本过滤，包括历史记录。创建和刷新看板均禁用全部提及通知，保留的 `<@!ID>` 也不会通知对应用户。

| 命令 | 用途 |
| --- | --- |
| `/teamup_init <channel>` | 创建或注册展示板 |
| `/teamup_type_add <channel> <game_type>` | 将来源频道映射到游戏类型 |
| `/teamup_type_delete [channel] [channel_id]` | 移除游戏类型映射 |
| `/teamup_type_list` | 列出游戏类型映射 |

## 欢迎与社区状态

### WelcomeCog

功能键：`welcome`
配置：`bot/config/welcome.yaml`

WelcomeCog 在成员加入时发送可配置的欢迎频道消息、包含成员头像和成员数量的生成图片，以及可选私信。字体和图片来自 `resources/`；通用私信文案来自 locale 文件。

`welcome_text` 有意保留为部署专属配置，因为其中通常含有真实服务器 URL 和自定义 emoji ID。私信发送失败不会阻止公开欢迎消息。

| 命令 | 用途 |
| --- | --- |
| `/testwelcome [member] [member_number]` | 使用指定成员和人数预览欢迎流程 |

### AchievementCog

功能键：`achievements`
配置：`bot/config/achievements.yaml`

AchievementCog 记录反应、消息、语音时长和签到统计。它提供成员进度、月度视图、分类排行榜、按钮驱动的 `/rank` 面板，以及带审计记录的管理员调整。仅统计配置服务器内的活动。重连时保留仍在语音房的会话起点，缺少记录时从当前确认在线的时刻开始。管理员调整和操作记录在同一事务提交。

当前的非月度 `/achievements` 页面使用 Components v2 容器，并以原生分割线区分成就分类。右上角大头像依次使用被查询用户的自定义头像、Bot 的自定义头像、用户的 Discord 默认头像。指定月份的视图继续使用 embed。

成就定义和对应身份组 ID 保存在 `achievements.yaml`。与已禁用功能关联的分类会在运行时隐藏。ShopCog 禁用时，`checkin_sum` 和 `checkin_combo` 不显示；已停用的抽奖成就分类即使 GiveawayCog 启用也保持隐藏。

| 命令 | 用途 |
| --- | --- |
| `/achievements [member] [date]` | 显示成就进度，可指定 `2026-08` 等月份 |
| `/increase_achievement <member> [reactions] [messages] [time_spent]` | 确认后增加进度 |
| `/decrease_achievement <member> [reactions] [messages] [time_spent]` | 确认后减少进度 |
| `/check_ach_ops` | 查看手动成就操作记录 |
| `/rank [date]` | 点击「全部排名」查看各分类前 10 名，点击分类查看前 40 名，可指定月份（YYYY-MM） |

### RoleCog

功能键：`role`
配置：`bot/config/role.yaml`、`bot/config/achievements.yaml`

RoleCog 创建成就、星座、MBTI 和性别身份组的持久化领取面板。发布面板前会验证配置的身份组 ID，并支持可选初始身份组。

签名子系统通过成就数据检查语音时长资格。每个用户有三个固定的签名修改槽位；`role.signature.cooldown_days` 控制已用槽位何时重新可用。`role.signature.max_changes_per_week` 只为兼容旧配置保留，运行时代码不会读取。

| 命令 | 用途 |
| --- | --- |
| `/create_role_pickup <channel>` | 创建成就身份组面板 |
| `/create_starsign_pickup <channel>` | 创建星座身份组面板 |
| `/create_mbti_pickup <channel>` | 创建 MBTI 身份组面板 |
| `/create_gender_pickup <channel>` | 创建性别身份组面板 |
| `/create_signature_pickup <channel>` | 创建签名面板 |
| `/signature_permission_toggle <user_id> <disable>` | 启用或禁用指定用户的签名 |
| `/signature_clear <user_id>` | 清空用户签名和修改记录 |
| `/signature_set_requirement <minutes>` | 设置语音时长要求 |
| `/signature_check <user_id>` | 查看用户签名状态 |

## 积分经济与私人房

### ShopCog

功能键：`shop`
配置：`bot/config/shop.yaml`

ShopCog 提供积分余额、交易记录、每日签到和补签。公开签到面板为持久化面板，每个用户会收到只对自己可见的签到和查询反馈。在同一频道重建面板会停用该频道旧入口。其他频道的面板仍然有效。

示例配置中，每日签到奖励 10 积分，每次补签消耗 50 积分，每月最多补签三次。部署者可以修改这三个值。补签校验会阻止早于首次手动签到的日期，并在写入成功后重新计算连续签到。

同一用户同一天只记一次。补签提交时重新核对日期、当月额度和余额。签到记录、连续天数、额度变更与积分流水一起提交，失败可以重试。重复提交同一日期的确认框只扣一次。

面板刷新可以安全重试：短暂的 Discord HTTP 或权限失败会保持面板有效；只有确认频道或消息不存在时才停用。Discord 接受面板编辑后才推进每日状态。

| 命令 | 用途 |
| --- | --- |
| `/create_checkin_embed <channel>` | 创建并注册签到面板 |
| `/balance_change <user>` | 通过管理员表单调整余额 |
| `/balance_history [user]` | 浏览交易记录 |
| `/checkin_history <user>` | 查看指定用户的签到明细 |

### PrivateRoomCog

#### 积分商店

保持 `main.features.privateroom` 和 `main.features.shop` 开启，各服独立编辑 `bot/config/privateroom.yaml` 后重启。原有商店消息会原地更新，无需重置房间或重新发帖。

| 配置项 | 默认值 | 用途 |
|---|---|---|
| `shop_enabled` | `true` | 展示私人房间，允许购买、续费和误删恢复 |
| `gradient.enabled` | `false` | 展示渐变昵称，允许开通、切换、关闭和续费 |
| `gradient.role_ids` | 全部为 0 | 冰川 `glacier`、落日 `sunset`、星云 `nebula` 为必填项。萤火 `firefly` 可省略或设为 `0` |
| `gradient.sponsor_role_id` | 0 | 设为 0 时使用 `role.signature.helper_role_id` |
| `gradient.duration_days`、`gradient.price`、`gradient.sponsor_price` | 31、600、500 | 每期天数、普通积分价、赞助积分价，开通和续费同价 |

1. 为机器人授予管理身份组权限。为每款配色创建无权限、无额外频道访问权的双色渐变身份组。把它们放在机器人和版主之下、普通颜色之上。纯色和全息身份组均不能用于发放月卡。
2. 将各不相同的身份组 ID 填入 [`gradient.role_ids`](../../bot/config/privateroom.yaml.example)，与赞助身份分开。确认价格和天数后开启 `gradient.enabled`。折扣按普通价减去赞助价计算，默认优惠 100 积分。房间的语音时长抵扣不适用于月卡。
3. 初次发布时，若要售卖房间，先用 `/privateroom_init` 创建房间分类。用 `/privateroom_setup <channel>` 发布商店。已有面板会自动更新，勿用 `/privateroom_reset` 做界面刷新。

[商店素材](../../resources/images/shop)包含各款场景和身份图标。三色使用 `gradient-roles.png`。为萤火设置 `#C1FA70` → `#35E887` 渐变、上传 `firefly-icon.png` 并填写 `gradient.role_ids.firefly` 后，商店改用 `gradient-roles-4.png` 和一排四个按钮。机器人为已启用的配色复用或创建 `shop_<配色键>` 应用表情（如 `shop_firefly`）。表情不可用时仍可点击文字按钮。

点击色名可查看仅自己可见的开通确认。确认时重新核对赞助身份、价格、期限和积分余额。持卡用户点击其他颜色可免费切换，再点同色恢复原色，期限不变。个人回执可进入续费确认，续期从原到期时间延长，不自动扣款。关闭商品会隐藏对应控件，已有房间和月卡仍按期清理。月卡每分钟检查一次，失败会重试。仅卖月卡时无需先创建房间分类。

#### 私人房间

功能键：`privateroom`
配置：`bot/config/privateroom.yaml`、`bot/config/role.yaml`

PrivateRoomCog 使用 Shop 余额出售限时私人语音房。它创建配置的 Discord 频道结构，在 SQLite 中保存所有权和到期时间，应用语音活跃度与 Booster 折扣，并清理到期房间。

助力用户默认额外计入 30 小时语音时长，用于购买和续费折扣。`privateroom.booster_discount_hours` 可覆盖该值，设为 0 可关闭加成；助力身份由 `role.signature.helper_role_id` 指定的角色判断。报价优先使用当前交互的成员身份。无法确认助力资格或读取上月时长时暂停报价。首次部署需由成就模块初始化月度数据表。

示例配置中，购买获得 31 天使用期，可在最后七天续费，每次续费延长 31 天。正常续费从已保存的 `end_date` 延长；如果现役房间的日期已经过期，则从当前时间延长，避免向用户收取已经过去的天数。

购买时，房间登记、扣款和流水一起提交。等待 Discord 建房期间如果余额或剩余名额发生变化，Bot 会在提交前再次核对。提交失败会尝试删除本次新建的频道，删除失败时在日志中留下频道和房主信息，供管理员核对。

误删恢复免费，沿用原到期日。只有仍生效、未到期的记录，且 Discord 确认原频道已不存在时，才能恢复。缓存缺失、权限不足和网络故障都不会直接触发重建。旧库的停用记录可能来自管理员撤销，须由管理员核对。恢复只重建频道，无法找回已删除的聊天记录。

续费确认只适用于当时选定的房间和期限。续费、扣款和交易流水一起提交，成功回执显示实际保存的日期。过期清理会在删除前再次确认房间和期限，遇到临时错误则留到下轮重试。

| 命令 | 用途 |
| --- | --- |
| `/privateroom_init` | 创建私人房分类并保存分类 ID |
| `/privateroom_setup <channel>` | 发布积分商店面板 |
| `/privateroom_reset` | 确认后删除房间分类及其中的频道、商店消息和房间记录 |
| `/privateroom_fix <user> <days>` | 设置现役房间的剩余有效期 |
| `/privateroom_list` | 列出现役房间 |
| `/privateroom_ban <user>` | 撤销当前私人房间和剩余使用期。不会设置永久禁购 |

## 工单与管理

### TicketsCog

功能键：`tickets`
配置：`bot/config/tickets.yaml`

TicketsCog 使用私密 Discord thread。工单类型、面板位置、thread 记录和类型专属管理员保存在 SQLite 中；`tickets.yaml` 提供全局管理员身份组和用户列表。

Cog 提供 modal 确认、待处理/已接单/已关闭状态、自动添加管理员成员、包含跳转链接的私信通知、持久化控件和统计。私信失败不会中断工单创建或关闭。

接单需要对应类型的管理员权限或全局权限。同一工单只能由一位管理员接单成功。参与者可在工单内添加协作者，也可通过原消息按钮关闭工单。`/tickets_close` 仍限管理员使用。Discord 明确拒绝加人时会撤回本次登记，可以排除权限问题后重试。超时或服务端异常时应先核对实际成员列表。提交分类管理表单时重新检查权限和原分类。已结单但归档失败时，管理员可重新运行 `/tickets_close` 补做按钮禁用和归档，原关闭人和原因保持不变。

启动恢复只查询数据库中标记为未关闭的工单，已关闭记录不进入恢复计数、消息更新队列或分批等待。同一个 cog 实例内，重复或并发 ready 事件保留已完成的恢复结果，并允许失败操作重试。日志区分已注册的控件和实际成功的消息更新。

启动时先为未结工单注册原消息的按钮，再按需查询未缓存的 thread。已归档的工单保持未结，Bot 不编辑消息，解除归档后原按钮即可使用。如果查询失败（包括 404），工单保持未结，等下一次 READY 重试。入口面板缺失时，已有工单仍能独立恢复。

Bot 收到本服私有 thread 的删除事件后，按 thread ID 和父频道匹配未关闭的工单，记录关闭原因为 `thread_deleted`。人工结单的原因和操作人会保留。Bot 离线期间错过删除事件的工单可能仍计入未关闭统计，需要另行核实。

管理员仍可使用 `/tickets_refresh_buttons` 修复未关闭和已关闭工单的控件，例如数据库已经关闭、Discord 按钮更新却失败的中断情况。命令会跳过已归档或不可用的 thread，把已关闭工单的所有按钮设为禁用，不会重新打开工单。启动恢复不会重新打开或移除已关闭历史。

| 命令 | 用途 |
| --- | --- |
| `/tickets_init [ticket_channel] [info_channel]` | 初始化系统；未指定时创建频道 |
| `/tickets_add_user <user>` | 将成员加入当前工单 |
| `/tickets_stats` | 显示工单统计 |
| `/tickets_admin_list` | 显示全局管理员配置 |
| `/tickets_admin_add_role <role>` | 添加全局管理员身份组 |
| `/tickets_admin_remove_role <role>` | 移除全局管理员身份组 |
| `/tickets_admin_add_user <user>` | 添加全局管理员用户 |
| `/tickets_admin_remove_user <user>` | 移除全局管理员用户 |
| `/tickets_accept` | 接受当前工单 |
| `/tickets_close [reason]` | 关闭当前工单 |
| `/tickets_refresh_buttons` | 修复现有未关闭和已关闭工单的控件 |
| `/tickets_refresh_main` | 刷新主工单面板 |
| `/tickets_add_type` | 通过 modal 添加工单类型 |
| `/tickets_edit_type` | 编辑工单元数据、说明、颜色或管理员 |
| `/tickets_delete_type` | 删除工单类型并刷新主面板 |

### BanCog

功能键：`ban`
配置：`bot/config/ban.yaml`

BanCog 提供永久封禁、定时临时封禁、Discord timeout，以及可选的未授权 `@everyone` 垃圾消息自动防护。它持久化现役临时封禁，在重启后恢复计时器，记录管理员操作，并发送可配置通知。

同一成员的新处罚会使旧计时器失效。服务器暂时不在缓存中时，未发起解封的记录留待后续扫描。若 Discord 已执行手动临封但登记失败，管理员会收到核对提示。自动解封请求出错时请检查 Discord 当前封禁和操作日志，避免误撤销其他管理员后续作出的处罚。

功能访问权限由 `ban.yaml` 中的身份组和用户列表控制。通知频道和临时封禁返回链接可以通过命令更新。时长支持 `30m`、`12h`、`7d`、`2w` 等格式；Discord 将 timeout 限制为 28 天。垃圾消息防护默认关闭，示例封禁时长为一天，并删除过去一小时的消息记录。旧 `delete_message_days` 配置保持兼容。服务器所有者、Discord 管理员、配置的 Ban 管理员，以及可在 `main.admin_channel_id` 发言的成员不受防护规则影响。临时封禁私信会提醒误点恶意广告的用户在重新加入前启用多因素认证。若已配置管理频道但当前无法确认豁免资格，自动防护会跳过这次处罚并记录警告。

| 命令 | 用途 |
| --- | --- |
| `/ban <user> <reason> [delete_message_days]` | 永久封禁成员 |
| `/tempban <user> <duration> <reason> [delete_message_days]` | 封禁成员直到指定时长结束 |
| `/mute <user> <duration> <reason>` | 应用 Discord timeout |
| `/ban_list_tempbans` | 列出现役临时封禁 |
| `/ban_admin_list` | 显示管理员和通知设置 |
| `/ban_admin_add_role <role>` | 向身份组授予管理权限 |
| `/ban_admin_delete_role <role>` | 撤销身份组的管理权限 |
| `/ban_admin_add_user <user>` | 向用户授予管理权限 |
| `/ban_admin_delete_user <user>` | 撤销用户的管理权限 |
| `/ban_set_notification_channel <channel>` | 设置管理通知频道 |
| `/ban_remove_notification_channel` | 清除通知频道 |
| `/ban_set_invite_link <invite_link>` | 设置临时封禁私信使用的返回链接 |
| `/ban_remove_invite_link` | 清除返回链接 |

### InviteGuardCog

功能键：`invite_guard`
配置：`bot/config/invite_guard.yaml`

InviteGuardCog 将邀请清理与邀请排行榜结合。清理任务扫描配置的服务器，删除不在邀请码和创建者白名单中的过期邀请，并支持 dry-run。示例配置使用三天最大有效期和 24 小时间隔。缺少创建者信息或暂时无法确认豁免权限时保留链接。

成员加入时，排行榜会比较缓存和当前 Discord invite 的 `uses` 值。Cog 保存邀请者总数、成员归因锁、加入/离开计数和邀请链接元数据。成员重新加入不会再次奖励。

新成员在一个短暂窗口内批量结算。定时和手动同步仅补齐缺失的邀请码计数，保留已知码尚未结算的增量。查询中断后，下一次成功同步会为后续归因建立起点。一个邀请码可准确归因时按人记账，多个码且增量与人数吻合时按邀请者汇总到 `pooled_count`。无法可靠归因的加入不发积分。

归因入账时同时保存待发积分及当时的金额。支付失败会在下次结算、榜单定时刷新或重启后重试，同一笔奖励只入账一次。升级前的历史计数不会触发补发。归因前的短时队列只保存在内存中，到账后私信投递失败不会重复付款。

即使 ShopCog 已禁用，成功归因仍可写入 Shop 积分；重新启用 ShopCog 后数据继续可用。如果存在有效排行榜面板，Cog 可以向每位获得奖励的邀请者发送包含摘要、图片和面板直达链接的私信。私信或图片失败不会回滚归因和积分。

同一面板上方显示总榜，下方显示当月前 10 名。“更新于”右侧显示上月冠军。两个榜单都排除机器人，邀请总数相同时优先显示较早达到该总数的成员，时间相同时按用户 ID 升序排列。

月榜使用 `monthly_timezone` 指定的 IANA 时区，默认为 `Europe/Berlin`。首次启用时，现有累计邀请数一次性计入启用月份；之后单人和池化归因在增加总数的同一事务中记录新增积分对应的邀请数，以归因入账时间划分自然月。首次导入及其月份会持久化，重启不会重复导入。修改已启用的时区需要单独迁移。

每月1日当地00:00结算上月：冠军200积分、亚军150积分、季军100积分，第4–10名各60积分；这是逐次邀请奖励之外的月榜奖励。月初冻结获奖名单，积分流水使用唯一奖励键，重启或重试不会重复到账；离线错过的月份会在启动后补结算。空月份无冠军、无奖励。无法确认候选人账号时延后结算，避免误发名次奖励。

月榜私信沿用奖励通知开关及榜单链接，并明确说明月榜积分是额外奖励。冠军、亚军、季军和第4–10名分别使用 `resources/images/` 下的 `invitation_no1.png`、`invitation_no2.png`、`invitation_no3.png` 和 `invitation_no4-10.png`。私信失败不影响积分；发送结果保存为 `sent` / `failed`。发送过程中进程中断会保留 `sending` 状态供运营核查，避免自动重试造成重复私信。

| 命令 | 用途 |
| --- | --- |
| `/invite_sync` | 刷新邀请链接状态和排行榜面板 |
| `/invite_check_user <member>` | 查看邀请总数和归因状态 |
| `/invite_create_embed <channel>` | 创建 Components v2 排行榜面板 |

Discord 不会在 `on_member_join` 中提供邀请码。Bot 离线、缺少邀请列表权限、成员通过 vanity/Discovery 加入或增量不一致时，归因可能保持 unknown 或 ambiguous。

## 抽奖与游戏

### GiveawayCog

功能键：`giveaway`
配置：`bot/config/giveaway.yaml`

GiveawayCog 使用基于 modal 的草稿流程填写奖品、时长、提供者、活跃要求、中奖人数和可选图片。发布后的抽奖使用持久化参加控件和私密的参加/退出反馈。

抽奖状态、参与者和中奖者保存在 SQLite 中。Cog 会在重启后恢复现役抽奖控件，支持取消和提前结束，并在联系中奖者时隔离单个私信失败。无门槛抽奖可独立运行。设置参与门槛需启用成就模块。发布结果不明确时先核对活动和频道消息。`/ga_time_extend` 仅接受正分钟数，到期后无法重开。若延期已保存而面板更新失败，请使用回执中的刷新按钮，重复执行延期命令会再次增加时长。

| 命令 | 用途 |
| --- | --- |
| `/ga_create` | 打开抽奖草稿 |
| `/check_giveaway` | 导出当前抽奖记录 |
| `/ga_cancel <giveaway_id>` | 取消现役抽奖 |
| `/ga_end <giveaway_id>` | 结束抽奖并选择中奖者 |
| `/ga_time_extend <giveaway_id> <time>` | 延长结束时间 |
| `/ga_participant <giveaway_id>` | 列出参与者 |
| `/ga_change <giveaway_id>` | 打开编辑面板，预览并保存活动修改 |
| `/ga_sendtowinner <giveaway_id> <message>` | 向中奖者发送消息 |

`/ga_change` 替代 `/ga_description`，在管理频道打开仅操作者可见的编辑面板。可修改奖品、说明、提供者、中奖人数、总时长、参与门槛和图片，点击“确认保存修改”后更新原活动消息；关闭或放弃草稿不会修改活动。图片表单留空提交可移除图片。

总时长从原发布时间起计算，面板同时显示预计结束时间；已结束或到期的活动不能编辑，修改后的结束时间也必须晚于当前时间。另一位管理员先修改活动后，旧草稿需要重新载入。

门槛修改只适用于之后的报名，已报名者保留参与和中奖资格，不会被重新筛除。主动退出后再次报名则按新门槛检查。保存不改变活动 ID、原发布时间、原发布者或已有报名记录。

### DnDCog

功能键：`dnd`
配置：无

DnDCog 计算由带符号常数和骰子项组成的表达式。`d6` 等标准骰子生成 1 到 6；`d06` 等以零开头的骰子生成 0 到 6。表达式可以包含多个项，`5#3+4d6` 会重复执行表达式五次。

每次调用最多重复 100 次，所有项和重复次数合计最多 100 颗骰子，每颗骰子最多 1,000 面。表达式不超过 200 个字符，回执不超过 2,000 个字符。

| 命令 | 用途 |
| --- | --- |
| `/dnd_roll <expression> [x]` | 执行一次表达式，或重复 `x` 次 |

### SpyModeCog

功能键：`spymode`
配置：无

SpyModeCog 为命令发起者所在语音频道的成员创建双队报名面板。发起者选择队伍人数和每队间谍数，报名后开始游戏；Bot 在揭晓阶段前通过私信发送秘密身份。私信失败时暂停开局，再次点击只给未送达者补发原身份。所有人收到身份后，发起人使用新的揭晓按钮公布结果。

| 命令 | 用途 |
| --- | --- |
| `/spymode [team_size] [spy]` | 创建游戏；默认每队五人、每队一名间谍 |

## 运维

### CheckStatusCog

功能键：`checkstatus`
配置：除 `main.yaml` 外无其他配置

CheckStatusCog 每十分钟采样一次聚合语音活动并写入 SQLite。运营者可以查看当前语音状态、生成日/月/年图表，或读取配置的主日志、关键词日志和房间活动日志。`/where_is` 和 `Where Is` 成员 context menu 会私密返回语音位置和跳转按钮。实时统计仅向查询者展示其可见的语音频道，最多列出 23 个活跃分类，总计包含其余可见分类。成员列表过长时提示省略人数。历史图表仍为本服聚合数据。

| 命令 | 用途 |
| --- | --- |
| `/print_voice_status <date>` | 绘制 `YYYY-MM-DD`、`YYYY-MM` 或 `YYYY` 的活动图 |
| `/check_log <x> [log_type]` | 返回指定日志的最后 `x` 行 |
| `/check_voice_status` | 显示当前语音频道人数 |
| `/where_is <member>` | 私密查找成员所在语音频道 |

### BackupCog

功能键：`backup`
配置：除 `main.yaml` 外无其他配置

BackupCog 每六小时创建一次在线快照，首次运行对齐主机本地时间下一个六小时整点。自动和手动备份分别在 `backup/db_backup/` 和 `backup/db_backup_manual/` 保留最近 20 份，轮转仅处理符合备份命名规则的文件。

手动与定时备份共用 SQLite 在线备份接口，包含快照时已提交的 WAL 数据。新文件重新打开并通过完整性检查后才发布。SQLCipher 部署沿用原密钥加密备份，请另行妥善保存密钥。

| 命令 | 用途 |
| --- | --- |
| `/backup_now` | 创建手动数据库备份 |

## 已移除的运行时功能

NotebookCog、RatingCog 和旧的 channel-based TicketsCog 未注册到运行时，不应出现在现役配置模板或 Discord 命令选择器中。历史实现和脱敏旧模板位于 `legacy-old-files-archive` 分支，详情见[中文旧实现归档说明](LEGACY_ARCHIVE.md)。
