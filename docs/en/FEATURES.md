# Bird Bot feature reference

<p align="center">
  <a href="../../README.md"><img src="https://img.shields.io/badge/README-HOME-2EA44F?style=for-the-badge" alt="Back to the English README"></a>
  <a href="../zh-CN/FEATURES.md"><img src="https://img.shields.io/badge/READ_IN-%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-5865F2?style=for-the-badge&amp;logo=googletranslate&amp;logoColor=white" alt="Read in Simplified Chinese"></a>
</p>

Last reviewed: 2026-12-12

This document describes every active cog, its runtime behavior, and its slash commands. For installation and the shortest setup path, start with the [project README](../../README.md).

`bot/main.py::COG_SPECS` is the source of truth for active cogs and config dependencies. Slash command names come from the command decorators in each cog; Discord displays localized descriptions and option help from `bot/locales/zh_CN/commands.yaml`.

## Voice rooms and team-up

### VoiceStateCog

Feature key: `voicechannel`
Config: `bot/config/voicechannel.yaml`

VoiceStateCog turns configured entry channels into temporary-room launchers. When a member joins an entry channel, the bot creates a room, moves the member, records the room in SQLite, and removes the room after the last member leaves.

Each managed room receives a control panel with four actions:

- unlock the room;
- lock the room;
- mark the associated team-up invitation as full;
- enable or disable the soundboard permission.

The cog restores recorded panels after restart and removes stale database rows for Discord channels that no longer exist. Entry-channel rules live in SQLite and are managed through commands; `voicechannel.yaml` holds panel colors.

| Command | Purpose |
| --- | --- |
| `/check_temp_channel_records` | List recorded temporary rooms and help identify stale records |
| `/vc_add <channel>` | Register a voice entry channel |
| `/vc_remove [channel] [channel_id]` | Remove an entry channel by selection or raw ID |
| `/vc_list` | List registered entry channels |

### CreateInvitationCog

Feature key: `invitation`
Config: `bot/config/invitation.yaml`

CreateInvitationCog creates team-up messages with a direct link to the author's current voice room. It supports explicit `/invt` calls and automatic detection of team-up phrases in ordinary messages. Automatic detection and `/invt` apply only in the configured guild. They skip private threads, ignored channels and their threads, and hidden voice rooms. Keyword logs record the user, channel and match count.

Automatic detection first requires a marker (`缺`, `等`, `=`, `＝`, or `q`) followed by a count. Only after this base match succeeds does the detector inspect the character before the marker. A standalone `1`, `１`, or `一` selects the gentler single-person prompt. For example, `1q4` and `一等全世界` qualify, while `1等`, `一q`, and the ordinary phrase `稍微一等` do not trigger detection.

Messages of exactly six characters are silently ignored when they contain no equals sign, Chinese character, or whitespace. This compatibility filter does not apply when the message contains `flex`, `rank`, `aram`, or `hks`, case-insensitively.

Invitations can include the author's signature. Outside voice, a keyword match selects the regular or solo prompt card. An explicit `/invt` outside voice uses the regular card. Both cards link to `invitation.default_create_room_channel_id`. Ignore lists exclude specific users and channels from automatic handling.

Only the original author, while still in the room, can click the invitation's **🚫标记已满** button. Members in that room can use its control panel. Both actions end recruitment, remove the invitation buttons and refresh the board without changing the room lock.

Invitation text and displayed signatures remove `@everyone`, `@here`, `<@ID>`, and `<@&ID>`. The `<@!ID>` form remains visible, as do channel links and ordinary `@names` without these filtered sequences. New invitations allow mention notifications only to their author: if A's invitation includes `<@!B>`, B remains visible but the bot cannot notify B. Full-state edits disable all mention notifications. This applies to automatic invitations and `/invt`; the user's source message and saved signature remain unchanged.

| Command | Purpose |
| --- | --- |
| `/invt [title]` | Create a team-up invitation for the current voice room |
| `/invt_checkignorelist` | Show ignored users and channels |
| `/invt_addignorelist <channel>` | Add a text channel to the ignore list |
| `/invt_removeignorelist [channel] [channel_id]` | Remove an ignored channel by selection or raw ID |

### TeamupDisplayCog

Feature key: `teamup_display`
Config: `bot/config/teamup_display.yaml`

TeamupDisplayCog maintains one or more live boards for active team-up invitations. Boards group entries by the game types stored in SQLite, use direct room links, and refresh every two minutes. Each refresh checks the source and voice room again. For the voice room, only the effective `View Channel` permission of `@everyone` matters. Denials for individual members or roles do not prevent listing. Public boards show recruitment messages and room links, and Discord still enforces room permissions. A separate source channel must be visible to the default role and have no explicit view denial. Invitations can stay in restricted text channels without appearing on boards. A cache miss temporarily hides the entry.

Each room has at most one active invitation. Boards show invitations published within the last five minutes, controlled by `display.invitation_expire_minutes`. Republishing in the same room restarts that window; expired entries disappear on the next refresh without ending the invitation or disabling its full buttons. Both full buttons use the same persistent lifecycle. Full, replacement, or room deletion ends the invitation and removes its buttons. Completed, successfully synchronized history is retained for 14 days. The background refresh interval remains fixed at two minutes; `display.refresh_interval_minutes` is a compatibility field.

Each game lists newest teams first. Entries include the filtered, length-limited request, current room occupancy, author and relative time. Join buttons link directly to voice channels without creating invites. On an empty board, the button to the right of the prompt links to `invitation.default_create_room_channel_id`. The button is omitted when no entry is configured.

Each Components V2 message fits up to 10 complete teams. A page breaks sooner if it would exceed 40 components or 4,000 UTF-16 text units. Game headings repeat with the full group count on subsequent pages. The original board link stays in place. Additional messages are tracked in `teamup_display_pages`, reused in order across restarts, and removed when no longer needed. Discord cannot convert V2 messages back to embeds. Plan for a replacement board before reverting to an older renderer.

Invitations, prompts and boards use Discord-hosted stickers available in the current guild matching the names in `resources/images/teamup/manifest.json`. The repository includes 31 GIFs with frame counts and checksums. The bot does not upload those files to the guild sticker list. New invitations and prompts pick randomly. Board art stays stable for the latest invitation or, when empty, the UTC day. Invitations and reminders fall back to the author avatar, then the bot avatar. Boards fall back to the bot avatar. Without an avatar, the thumbnail is omitted.

Boards apply the invitation text filter when rendering each entry, including historical records. Creating or refreshing a board disables all mention notifications, including retained `<@!ID>` mentions.

| Command | Purpose |
| --- | --- |
| `/teamup_init <channel>` | Create or register a display board |
| `/teamup_type_add <channel> <game_type>` | Map a source channel to a game type |
| `/teamup_type_delete [channel] [channel_id]` | Remove a game-type mapping |
| `/teamup_type_list` | List game-type mappings |

## Onboarding and community state

### WelcomeCog

Feature key: `welcome`
Config: `bot/config/welcome.yaml`

WelcomeCog reacts to member joins with a configurable welcome-channel message, a generated image containing the member avatar and member count, and an optional DM. Fonts and images come from `resources/`; generic DM copy comes from the locale file.

`welcome_text` is intentionally deployment-owned config because it often includes real server URLs and custom emoji IDs. A failed DM does not prevent the public welcome message.

| Command | Purpose |
| --- | --- |
| `/testwelcome [member] [member_number]` | Preview the welcome flow for a selected member and count |

### AchievementCog

Feature key: `achievements`
Config: `bot/config/achievements.yaml`

AchievementCog records reactions, messages, voice time, and check-in statistics. It exposes member progress, monthly views, category rankings, a button-driven `/rank` panel, and audited administrator adjustments. Only events in the configured guild count. On reconnect, ongoing voice sessions retain their start times. Missing sessions begin when the member is observed online. Each manual adjustment commits with its audit entry.

The current, non-monthly `/achievements` page uses a Components v2 container with native separators between achievement categories. Its large thumbnail uses the queried user's custom avatar first, then the bot's custom avatar, then the user's default Discord avatar. Dated monthly views remain embeds.

Achievement definitions and their role IDs live in `achievements.yaml`. Categories tied to disabled features are hidden at runtime. In particular, `checkin_sum` and `checkin_combo` disappear when ShopCog is disabled. Retired giveaway achievement categories remain hidden even when GiveawayCog is enabled.

| Command | Purpose |
| --- | --- |
| `/achievements [member] [date]` | Show achievement progress, optionally for a month such as `2026-08` |
| `/increase_achievement <member> [reactions] [messages] [time_spent]` | Add progress after confirmation |
| `/decrease_achievement <member> [reactions] [messages] [time_spent]` | Remove progress after confirmation |
| `/check_ach_ops` | Review manual achievement operations |
| `/rank [date]` | View the top 10 in every category or the top 40 in one category, optionally for a month (YYYY-MM) |

### RoleCog

Feature key: `role`
Config: `bot/config/role.yaml`, `bot/config/achievements.yaml`

RoleCog creates persistent pickup panels for achievement, zodiac, MBTI, and gender roles. It validates configured role IDs before publishing a panel and supports optional starter roles.

The signature subsystem checks voice-time eligibility through achievement data. Each user has three fixed signature-change slots; `role.signature.cooldown_days` controls when a used slot becomes available again. `role.signature.max_changes_per_week` is retained for compatibility but is not read by runtime code.

| Command | Purpose |
| --- | --- |
| `/create_role_pickup <channel>` | Create the achievement-role panel |
| `/create_starsign_pickup <channel>` | Create the zodiac-role panel |
| `/create_mbti_pickup <channel>` | Create the MBTI-role panel |
| `/create_gender_pickup <channel>` | Create the gender-role panel |
| `/create_signature_pickup <channel>` | Create the signature panel |
| `/signature_permission_toggle <user_id> <disable>` | Enable or disable signatures for one user |
| `/signature_clear <user_id>` | Clear a user's signature and change history |
| `/signature_set_requirement <minutes>` | Set the voice-time requirement |
| `/signature_check <user_id>` | Inspect a user's signature status |

## Economy and private rooms

### ShopCog

Feature key: `shop`
Config: `bot/config/shop.yaml`

ShopCog provides a point balance, transaction history, daily check-in, and makeup check-in. The public check-in panel is persistent and shows each user private feedback for check-in and query actions. Replacing a panel retires the old buttons in that channel. Panels in other channels remain active.

The example config awards 10 points for a daily check-in, charges 50 points per makeup check-in, and permits three makeup check-ins per month. Deployments can change all three values. Makeup validation prevents dates before the first manual check-in and recalculates streak data after a successful write.

Each user can check in once per local date. Makeup confirmation rechecks the date, monthly allowance, and balance. The record, streak, allowance and points transaction commit together. Retrying after a failed write or submitting two forms for the same date results in at most one charge.

Panel refresh is retry-safe: transient Discord HTTP or permission failures keep a panel active, while a confirmed missing channel or message deactivates it. Daily state advances only after Discord accepts the panel edit.

| Command | Purpose |
| --- | --- |
| `/create_checkin_embed <channel>` | Create and register a check-in panel |
| `/balance_change <user>` | Adjust a balance through the administrator form |
| `/balance_history [user]` | Browse transaction history |
| `/checkin_history <user>` | Review one user's check-in details |

### PrivateRoomCog

#### Points shop

Leave both `main.features.privateroom` and `main.features.shop` enabled. Edit each deployment's `bot/config/privateroom.yaml` and restart. Existing panels update in place. Do not reset rooms to refresh the shop.

| Setting | Default | Effect |
|---|---|---|
| `shop_enabled` | `true` | Show room purchase, renewal and restoration |
| `gradient.enabled` | `false` | Show gradient purchases, switching, removal and renewal |
| `gradient.role_ids` | All zero | Set distinct role IDs for `glacier`, `sunset` and `nebula`. Omit `firefly` or set it to `0` to keep three colors |
| `gradient.sponsor_role_id` | 0 | Zero uses `role.signature.helper_role_id` |
| `gradient.duration_days`, `gradient.price`, `gradient.sponsor_price` | 31, 600, 500 | Days per term, standard price and sponsor price for both purchases and renewals |

1. Give the bot Manage Roles and create a two-color gradient role for each color option without permissions or channel grants. Keep them below the bot and moderation roles and above ordinary colors. Solid and holographic roles are ineligible.
2. Set [`gradient.role_ids`](../../bot/config/privateroom.yaml.example) to distinct role IDs separate from the sponsor role. Check the prices and duration, then enable `gradient.enabled`. The shop displays the difference between the two prices, 100 points by default. Room voice discounts do not apply to passes.
3. For a new shop selling rooms, create the category with `/privateroom_init` before publishing with `/privateroom_setup <channel>`. Existing panels refresh automatically. Never use `/privateroom_reset` to refresh a panel.

[Shop artwork](../../resources/images/shop) includes a scene and role icon for each color. Three colors use `gradient-roles.png`. For Firefly, create a `#C1FA70` → `#35E887` role, upload `firefly-icon.png` in server settings and set `gradient.role_ids.firefly`. The panel then uses `gradient-roles-4.png` with four buttons in one row. The bot reuses or creates a `shop_<color>` application emoji for each enabled color (for example `shop_firefly`). Text buttons still work if emojis are unavailable.

Click a color to get a private quote. Confirmation rechecks sponsor eligibility, pricing, duration and balance. An active pass allows free switching. Click the selected color again to restore the previous appearance without losing time. Renew manually from the private receipt to extend the current expiry. Disabling a product hides its controls while expiry processing continues. Pass cleanup retries every minute. A gradient-only shop requires no room category.

#### Private rooms

Feature key: `privateroom`
Config: `bot/config/privateroom.yaml`, `bot/config/role.yaml`

PrivateRoomCog sells time-limited private voice rooms through Shop balances. It creates the configured Discord channel structure, stores ownership and expiry in SQLite, applies voice-activity and booster discounts, and removes expired rooms.

Boosters receive 30 extra voice hours by default when calculating purchase and renewal discounts. Override this with `privateroom.booster_discount_hours`, or set it to zero to disable the bonus. Eligibility uses the role configured in `role.signature.helper_role_id`. Quotes use the member supplied with the interaction. If eligibility or last month’s voice time cannot be verified, quoting pauses. New installations need AchievementCog to initialize monthly records.

The example config grants 31 days for a purchase, allows renewal during the final seven days, and extends a renewal by 31 days. A normal renewal extends from the stored `end_date`; a stale active room whose date has already passed extends from the current time, so the user is not charged for elapsed days.

Room registration, payment and the ledger entry commit together. The bot rechecks capacity and funds after Discord creates the channel. If checkout fails, the bot tries to delete that new channel. If cleanup also fails, it logs the room and owner for manual review.

Free recovery preserves the original expiry. It requires an active, unexpired term and confirmation from Discord that the old channel is gone. Cache misses, permission failures and network errors do not authorize a replacement. Administrators must review older inactive records because some reflect revoked access. Recovery cannot restore deleted chat history.

Renewal confirmation applies to the quoted room and expiry. The new expiry, debit and ledger entry commit together. Receipts show the saved date. Cleanup rechecks the room and expiry before deletion and retries transient failures on the next scan.

| Command | Purpose |
| --- | --- |
| `/privateroom_init` | Create and register the private-room category |
| `/privateroom_setup <channel>` | Publish the points shop panel |
| `/privateroom_reset` | After confirmation, delete the room category, its channels, shop messages and room records |
| `/privateroom_fix <user> <days>` | Set the remaining validity of an active room |
| `/privateroom_list` | List active rooms |
| `/privateroom_ban <user>` | Revoke the current room and remaining term. Future purchases remain available |

## Tickets and moderation

### TicketsCog

Feature key: `tickets`
Config: `bot/config/tickets.yaml`

TicketsCog uses private Discord threads. Ticket types, panel locations, thread records, and type-specific administrators live in SQLite; `tickets.yaml` supplies the global role and user administrator lists.

The cog provides modal confirmation, pending/accepted/closed states, automatic administrator membership, DM notifications with jump links, persistent controls, and statistics. DM failures do not stop ticket creation or closure.

Claiming a ticket requires global or matching ticket-type admin rights. Only one claim can succeed. Participants can add collaborators and use the original panel to close a ticket. The `/tickets_close` command requires admin rights. If Discord explicitly rejects an addition, the bot releases the new membership record so the user can retry. Check actual membership after a timeout or server error. Type management checks permissions and the original type at submission. After an archive failure, administrators can repeat `/tickets_close` to disable controls and archive the thread while preserving the original closer and reason.

Startup recovery selects only tickets marked open in the database. Closed records do not enter its count, message-update queue, or batch delays. Within one cog instance, repeated or concurrent ready events preserve completed recovery work and retry failed operations. Logs distinguish registered views from successful message updates.

At startup the bot registers buttons on existing open tickets before looking up uncached threads by ID. Archived threads stay open and their messages remain untouched. Their original buttons work when the thread is unarchived. Failed lookups, including a 404, leave the ticket open for another attempt on the next READY event. Existing tickets recover even when the main panel is unavailable.

When Discord reports a private thread deletion in the configured guild, the bot closes the open ticket matching both the thread and its parent channel. It records `thread_deleted` as the reason and preserves any earlier manual closure. Deletions missed while the bot was offline can leave tickets in the open count pending review.

Administrators can still use `/tickets_refresh_buttons` to repair open and closed ticket controls. This covers an interrupted closure where the database is already closed but the Discord button update failed. The command skips archived or unavailable threads and disables every button on closed tickets; it does not reopen them. Startup recovery does not reopen or remove closed history.

| Command | Purpose |
| --- | --- |
| `/tickets_init [ticket_channel] [info_channel]` | Initialize the system, creating channels when omitted |
| `/tickets_add_user <user>` | Add a member to the current ticket |
| `/tickets_stats` | Show ticket statistics |
| `/tickets_admin_list` | Show global administrator configuration |
| `/tickets_admin_add_role <role>` | Add a global administrator role |
| `/tickets_admin_remove_role <role>` | Remove a global administrator role |
| `/tickets_admin_add_user <user>` | Add a global administrator user |
| `/tickets_admin_remove_user <user>` | Remove a global administrator user |
| `/tickets_accept` | Accept the current ticket |
| `/tickets_close [reason]` | Close the current ticket |
| `/tickets_refresh_buttons` | Repair controls for existing open and closed tickets |
| `/tickets_refresh_main` | Refresh the main ticket panel |
| `/tickets_add_type` | Add a ticket type through a modal |
| `/tickets_edit_type` | Edit ticket metadata, guide, color, or administrators |
| `/tickets_delete_type` | Delete a ticket type and refresh the main panel |

### BanCog

Feature key: `ban`
Config: `bot/config/ban.yaml`

BanCog provides permanent bans, scheduled temporary bans, Discord timeouts, and an optional automatic defense against unauthorized `@everyone` spam. It persists active temporary bans, restores their timers after restart, records moderator actions, and sends configurable notifications.

A replacement ban issued by the bot supersedes the earlier timer. If the guild is temporarily unavailable, the bot keeps the record for a later scan. A moderator receives a warning if a manual ban succeeds but the bot cannot save the deadline. After an unban request fails, check Discord and the audit log before acting. A later sanction may belong to another moderator.

Feature access uses the role and user lists in `ban.yaml`. The notification channel and temporary-ban return link can be updated through commands. Durations accept values such as `30m`, `12h`, `7d`, and `2w`; Discord limits timeouts to 28 days. Spam defense is disabled by default. Its example duration is one day, and it deletes the previous hour of message history. Older `delete_message_days` settings remain compatible. The defense exempts the guild owner, Discord administrators, configured Ban administrators, and members who can send messages in `main.admin_channel_id`. Temporary-ban DMs remind users who clicked a malicious advertisement to enable multi-factor authentication before rejoining. If the configured admin channel is unavailable and the exemption cannot be verified, automatic moderation skips the action and logs a warning.

| Command | Purpose |
| --- | --- |
| `/ban <user> <reason> [delete_message_days]` | Permanently ban a member |
| `/tempban <user> <duration> <reason> [delete_message_days]` | Ban a member until the parsed duration expires |
| `/mute <user> <duration> <reason>` | Apply a Discord timeout |
| `/ban_list_tempbans` | List active temporary bans |
| `/ban_admin_list` | Show administrator and notification settings |
| `/ban_admin_add_role <role>` | Grant moderation access to a role |
| `/ban_admin_delete_role <role>` | Revoke moderation access from a role |
| `/ban_admin_add_user <user>` | Grant moderation access to a user |
| `/ban_admin_delete_user <user>` | Revoke moderation access from a user |
| `/ban_set_notification_channel <channel>` | Set the moderation notification channel |
| `/ban_remove_notification_channel` | Clear the notification channel |
| `/ban_set_invite_link <invite_link>` | Set the return link used in temporary-ban DMs |
| `/ban_remove_invite_link` | Clear the return link |

### InviteGuardCog

Feature key: `invite_guard`
Config: `bot/config/invite_guard.yaml`

InviteGuardCog combines invite cleanup with an invite leaderboard. The cleanup task scans the configured guild, deletes old invites outside the code and creator whitelists, and supports dry-run mode. The example config uses a three-day maximum age and a 24-hour interval. Cleanup preserves links with missing creator information or temporarily unverifiable exemptions.

The leaderboard compares cached and current Discord invite `uses` values when members join. It stores inviter totals, member attribution locks, join/leave counts, and invite-link metadata. Rejoins do not grant another reward.

Joins settle in a short batch window. Scheduled and manual refreshes fill in missing invite counts and preserve pending changes for known codes. After a lookup failure the next successful refresh establishes a starting point for later joins. A single matching code gives per-member attribution. Multiple eligible codes with matching totals add to each inviter's `pooled_count`. Unreliable attribution earns no points.

Attribution and pending reward amounts commit together. The next settlement, scheduled leaderboard refresh or restart retries outstanding payments using a unique transaction key. Upgrades do not pay out historical counts. The brief queue before attribution lives in memory. A failed DM after payment cannot cause another credit.

Successful attribution can credit Shop points even while ShopCog is disabled; the data remains available when ShopCog is enabled again. With a valid leaderboard panel, the cog can DM each rewarded inviter a summary, image, and direct panel link. DM or image failures never roll back attribution or points.

The same panel shows the lifetime leaderboard above the current month's top ten. The update line names the previous month's champion. Both rankings exclude bots. Ties favor the member who reached the total first, then the lower user ID.

Monthly accounting uses the IANA zone in `monthly_timezone`, defaulting to `Europe/Berlin`. First activation imports existing lifetime totals into the activation month once. Subsequent single and pooled attribution records monthly credits in the same transaction as lifetime counts, using attribution time to determine the calendar month. The opening month and import state survive restarts; changing the zone later requires a separate migration.

At local midnight on the first day of each month, the previous month's champion receives 200 points, second place 150, third place 100, and places four through ten 60 each, in addition to per-invite rewards. Winners are frozen before payment; unique transaction keys prevent duplicate credits after retries or restarts. Startup catches up missed month boundaries. Empty months have no champion or rewards. Transient account lookup failures defer settlement instead of changing the winners.

Monthly DMs reuse the reward notification switch and leaderboard link, and identify monthly points as an additional reward. First, second, third, and fourth through tenth place use `invitation_no1.png`, `invitation_no2.png`, `invitation_no3.png`, and `invitation_no4-10.png` from `resources/images/`. Delivery failures preserve awarded points. Notification outcomes are stored as `sent` or `failed`; a process interruption during sending leaves a `sending` record for operator review instead of automatically sending a duplicate.

| Command | Purpose |
| --- | --- |
| `/invite_sync` | Refresh invite-link state and the leaderboard panel |
| `/invite_check_user <member>` | Inspect invite totals and attribution state |
| `/invite_create_embed <channel>` | Create the Components v2 leaderboard panel |

Discord does not reveal the invite code in `on_member_join`. Attribution can remain unknown or ambiguous when the bot was offline, lacks invite-list permission, sees a vanity or Discovery join, or receives inconsistent deltas.

## Giveaways and games

### GiveawayCog

Feature key: `giveaway`
Config: `bot/config/giveaway.yaml`

GiveawayCog uses a modal-based draft flow for prize details, duration, provider, activity requirements, winner count, and an optional image. Published giveaways use persistent join controls and private join/leave feedback.

Giveaway state, participants, and winners live in SQLite. The cog restores active giveaway controls after restart, supports cancellation and early ending, and isolates individual DM failures while contacting winners. Unrestricted draws can run independently. Entry requirements need AchievementCog. Check the activity and channel before retrying an uncertain publication. `/ga_time_extend` accepts positive minutes only before the deadline. If the extension was saved but the panel failed to update, use the refresh button. Repeating the command adds more time.

| Command | Purpose |
| --- | --- |
| `/ga_create` | Open the giveaway draft |
| `/check_giveaway` | Export current giveaway records |
| `/ga_cancel <giveaway_id>` | Cancel an active giveaway |
| `/ga_end <giveaway_id>` | End a giveaway and choose winners |
| `/ga_time_extend <giveaway_id> <time>` | Extend the end time |
| `/ga_participant <giveaway_id>` | List participants |
| `/ga_change <giveaway_id>` | Preview and save changes through an edit panel |
| `/ga_sendtowinner <giveaway_id> <message>` | Send a message to the winners |

`/ga_change` replaces `/ga_description` and opens a private edit panel in the admin channel. Edit the prize, description, provider, winner count, total duration, entry requirements, or image, then confirm to update the original message. Cancelling or closing the draft leaves the activity unchanged. Submitting the image form without a file removes the image.

Total duration is measured from the original publication time; the panel also shows the resulting deadline. Ended or expired giveaways cannot be edited, and the new deadline must remain in the future. If another administrator changes the activity first, reopen the draft before saving.

New requirements apply to subsequent entries. Existing participants keep their entry and eligibility to win. A participant who leaves and rejoins must meet the new requirements. Saving preserves the activity ID, original publication time, creator, and existing entries.

### DnDCog

Feature key: `dnd`
Config: none

DnDCog evaluates dice expressions containing signed constants and dice terms. Standard dice such as `d6` roll from 1 through 6; a zero-prefixed term such as `d06` rolls from 0 through 6. Expressions can contain multiple terms, and `5#3+4d6` repeats an expression five times.

A call allows up to 100 repetitions and 100 dice across all terms and repetitions, with up to 1,000 sides per die. Expressions are limited to 200 characters and replies to 2,000 characters.

| Command | Purpose |
| --- | --- |
| `/dnd_roll <expression> [x]` | Roll an expression once or repeat it `x` times |

### SpyModeCog

Feature key: `spymode`
Config: none

SpyModeCog creates a two-team signup panel for members of the command author's voice channel. The author selects the team size and spies per team, starts the game after signup, and the bot sends secret roles through DMs before the reveal stage. If a DM fails, the host can retry delivery of the original roles to the remaining players. A separate reveal button becomes available once everyone has received a role.

| Command | Purpose |
| --- | --- |
| `/spymode [team_size] [spy]` | Create a game; defaults to five players and one spy per side |

## Operations

### CheckStatusCog

Feature key: `checkstatus`
Config: none beyond `main.yaml`

CheckStatusCog samples aggregate voice activity every ten minutes and stores the counts in SQLite. Operators can inspect the current voice state, generate day/month/year charts, or read the configured main, keyword, and room-activity logs. `/where_is` and the `Where Is` member context menu return private voice-location results with a jump button. Live counts are private and include only channels visible to the caller. Up to 23 active categories are listed, with all visible categories included in totals. Long member lists show how many names were omitted. Historical charts retain guild-wide totals.

| Command | Purpose |
| --- | --- |
| `/print_voice_status <date>` | Plot stored activity for `YYYY-MM-DD`, `YYYY-MM`, or `YYYY` |
| `/check_log <x> [log_type]` | Return the last `x` lines from the selected log |
| `/check_voice_status` | Show current voice-channel occupancy |
| `/where_is <member>` | Privately locate a member in voice |

### BackupCog

Feature key: `backup`
Config: none beyond `main.yaml`

BackupCog takes snapshots every six hours, starting on the next six-hour boundary in the host's local time. Automatic and manual backups keep the last 20 matching snapshots in `backup/db_backup/` and `backup/db_backup_manual/` respectively.

Both paths use SQLite online backup and include committed WAL changes. Each snapshot is reopened and checked for integrity before publication. SQLCipher deployments encrypt the snapshot with the same key. Keep a separate protected copy of the key.

| Command | Purpose |
| --- | --- |
| `/backup_now` | Create a manual database backup |

## Removed runtime features

NotebookCog, RatingCog, and the old channel-based TicketsCog are not registered at runtime and must not appear in active config templates or the Discord command picker. Historical implementations and sanitized legacy templates live on the `legacy-old-files-archive` branch; see [LEGACY_ARCHIVE.md](LEGACY_ARCHIVE.md).
