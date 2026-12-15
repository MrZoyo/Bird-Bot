# Changelog

<p align="center">
  <a href="../../README.md"><img src="https://img.shields.io/badge/README-HOME-2EA44F?style=for-the-badge" alt="Back to the English README"></a>
  <a href="../zh-CN/CHANGELOG.md"><img src="https://img.shields.io/badge/LATEST_IN-%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-5865F2?style=for-the-badge&amp;logo=googletranslate&amp;logoColor=white" alt="Read the latest release notes in Simplified Chinese"></a>
</p>

This file preserves the release notes that previously lived at the bottom of `README.md`. Entries describe the code at the time of each release; current runtime behavior is documented in [FEATURES.md](FEATURES.md).

## 2.2.3 — 2026-12-16

Voice rooms visible to `@everyone` now support `/invt`, keyword recruitment and board listings even when the owner blocks individual members or roles. Blocked members may see the recruitment message and room link in public listings. The link grants no permission to view or join the room. Restrictions on separate source channels still apply.

No database migration, configuration changes or dependency updates are required.

## 2.2.2 — 2026-12-13

- Skip private threads and threads under ignored channels. Team-up boards recheck source and voice room visibility on each refresh. Live voice counts are private and scoped to channels the caller can see.
- Check guild membership, current authority and the original category on ticket management actions. Retry archiving without changing the original closure record. Skip automatic moderation when the admin-channel exemption cannot be verified.
- Prevent duplicate giveaway publication, validate the entire duration and reject extensions after the deadline. Refresh a saved extension without adding time again. Fix participant navigation and split long winner lists.
- Count only guild activity, including new reactions on older messages. Preserve voice sessions across reconnects and commit manual adjustments with their audit entries. Enforce signature cooldown slots on concurrent edits.
- Pause private room quotes when booster eligibility is uncertain. Preserve independent room permissions, retire replaced check-in controls and keep invite links with unknown creators. Improve welcome feedback, spy reveals and dice messages.

No schema or dependency changes. Preserve server overrides and merge the new locale keys. Verify `role.signature.helper_role_id` when room bonuses are enabled, or set `privateroom.booster_discount_hours: 0` to disable the bonus. Board sources and voice rooms must be visible to the default role with no explicit view denial.

## 2.2.1 — 2026-12-13

- Serialize entries and withdrawals from both giveaway panels. Close entries at the deadline and allow newcomers into unrestricted draws. Early and scheduled draws save one result before posting it. Delivery failures cannot change the winners. Use `/ga_cancel` to cancel a draw. Deleting its message alone leaves it active.
- Use current ticket permissions at submission and hide new audit channels by default. Both member lookup commands respect voice channel visibility.
- Check private room expiry at the configured local time. Calculate charges from whole seconds, round down to whole points and pause quotes if voice time is unavailable. Fix monthly check-in and streak rankings and prevent duplicate achievement adjustments.
- Preserve soundboard permissions during room locking. Verify missing rooms and role panels before dropping registrations. Skip invite cleanup when access is uncertain and retire old check-in panels on replacement.
- Send mute notices after success and label advance ban notices as pending. Isolate welcome DMs from image failures, retry undelivered spy roles without reshuffling and validate entire dice expressions and roll totals. Include uncategorized rooms in voice statistics and limit log requests to 1–1,000 lines.

No schema or dependency changes. Preserve server overrides and merge locale updates for tickets, private rooms, status, SpyMode, dice and moderation.

## 2.2.0 — 2026-12-12

### Tickets and moderation

- Restore open tickets by thread ID. Archived private threads and failed lookups leave tickets open. A matching thread deletion event closes only tickets that are still open.
- Accept only one claim when moderators handle a ticket concurrently. A rejected request to add a collaborator can be retried after permissions are fixed.
- Check the current temporary ban and its deadline before acting. A replacement ban issued by this bot supersedes the earlier timer. If Discord accepts a manual temporary ban but its deadline cannot be saved, the moderator receives an explicit warning.

### Points and private rooms

- Commit check-ins, make-up check-ins, room purchases and renewals with their point transactions. If checkout fails, the bot tries to remove the channel it just created. Recovered rooms keep their original expiry date. Expiry scans skip renewed rooms.
- Refresh invite links and use counts without consuming pending uses of known links when the leaderboard updates. InviteGuard v4 saves pending rewards at attribution time and retries payments across restarts without crediting the same reward twice.

### Maintenance and upgrade

- Separate invite accounting from leaderboard rendering and moderation timers from command handling. Room purchases and renewals share one quote builder. Ticket buttons and slash commands share the same service while retaining their permission rules.
- Verify online SQLite and SQLCipher backups before rotating older snapshots. Preserve registered Discord commands if an enabled cog fails to load. Support per-server overrides in `local/locales/` and `local/images/`.
- Upgrading from 2.1.1 requires no new dependencies. [Rehearse the migration](../DEPLOYMENT.md) on a backup copy. Historical invite counts generate no payouts. Keep the `invite_pending_rewards` table on rollback so the next upgrade can retry pending payments.

## 2.1.1 — 2026-12-12

- Add Firefly (`#C1FA70` → `#35E887`) to the gradient name pass. Current pass holders can switch for free without changing the expiry date.
- Set `gradient.role_ids.firefly` to show a 2×2 banner and four color buttons in one row on the existing shop message. The scene, role icon and banner ship with this release. Omit the key or set it to `0` to keep the three-color layout.
- Upgrading from 2.1.0 requires no new dependencies or database migrations.

## 2.1.0 — 2026-12-12

### Points shop

- Switch room sales and gradient name passes on or off independently. Existing shops keep selling rooms by default and refresh in place.
- One 31-day pass unlocks Glacier, Sunset and Nebula. Switch for free, click the active color to restore the previous appearance, or renew manually. The default prices are 600 points and 500 for sponsors. The panel calculates savings from configured prices. Expired roles are removed automatically.
- Ship three scenes, matching role icons and a shop banner. Color buttons use application emojis and retain text labels if an emoji is unavailable.

### Team-up and rankings

- Members outside voice get a room creation card with a separate prompt for solo players. Invitations, prompts and boards can use 31 archived guild stickers, falling back to avatars or plain text.
- Group teams by game and fit up to ten per message, starting another page sooner if component or text limits require it. Each team has a direct room link on the right. Empty boards show the configured room creation button there. Marking a team full ends recruitment and leaves the room unlocked if it was open.
- Retire `/achievement_ranking`. Use `/rank [date]` for all-time, monthly and per-category rankings.

### Upgrade and validation

- No new runtime dependencies from 2.0.12. Back up the database, keys and customizations before merging templates and translations. Startup adds tables for passes and extra board pages. Converting the original board to Components V2 prevents reverting that message to an embed. See the [deployment and rollback guide](../DEPLOYMENT.md).
- Add [GitHub Actions CI](../../.github/workflows/ci.yml) for lock, dependency, code, locale and offline test checks. Regression coverage includes duplicate charges, expired roles, page growth and cleanup, and restart recovery.

## 2.0.12 — 2026-11-14

- Break lifetime and monthly invite ties by the earliest time reaching the current total, for both individual and pooled credits.
- Track lifetime credit time independently of member joins and leaves. An additive startup migration recovers available history; unknown historical times sort after known times at the same total.
- Preserve frozen monthly winners and rewards. Historical opening balances retain their original import timestamp.
- Add regression coverage for ordering, historical migration, and monthly reward freezing. Back up the encrypted database and rehearse the migration before deployment; dependencies, config, and locales are unchanged.
- Document upstream and production entry points, with [online preparation and a brief process switch](../DEPLOYMENT.md) as the default release procedure.

## 2.0.11 — 2026-10-12

- Restore only tickets marked open in the database at startup. Exclude closed history before counting or batching recovery, so closed tickets no longer cause button requests or batch delays.
- Prevent duplicate recovery across repeated or concurrent ready events. Preserve successful recovery work and allow failed operations to retry; report completed button updates separately from registered views.
- Resolve uncached open threads through Discord, skipping automatically archived threads without treating a cache miss as failed recovery or closing their database records.
- Preserve `/tickets_refresh_buttons` as an explicit administrator repair operation for open and closed tickets, keeping closed-ticket controls disabled.
- Add regression coverage for active-ticket selection, repeated and concurrent recovery, retry behavior, and manual refresh. Upgrading from 2.0.10 requires no schema, dependency, config, or locale changes.

## 2.0.10 — 2026-10-12

- Prevent team-up invitations from relaying `@everyone`, `@here`, user mentions in `<@ID>` form, and role mentions in `<@&ID>` form. Apply the same filtering to automatic replies, `/invt` titles, displayed signatures, full-state titles, and team-up board entries.
- Retain `<@!ID>` for display. New invitation messages allow notifications only to the invitation author; full-state edits and board creation or refresh disable all mention notifications.
- Store filtered text for new invitations and filter historical content when rendered. Keep saved signatures and existing invitation rows intact; users' original Discord messages are unchanged.
- Add regression coverage for filtering, retained nickname mentions, publication payloads, signatures, historical content, and full-state and board updates. Upgrading from 2.0.9 requires no schema, dependency, config, or locale changes.

## 2.0.9 — 2026-09-23

- 2026-10-01 fix: restore the five-minute display window for team-up boards, renewed by same-room republication. Preserve invitation records, full buttons, and restart recovery. Bound board text while keeping complete entries and reporting omissions. Version remains 2.0.9; no schema or dependency changes.
- Restore the original raw Discord channel link in active invitations. Version 2.0.8 unintentionally changed it to a named Markdown link while saving the room name.
- Store the name in the invitation record instead. Preserve the latest deletion-event name before editing the message so retries and restarts can recover it.
- Add an idempotent migration for nullable `voice_channel_name`; existing invitation state and counts are preserved. Back up the database before upgrading. Dependencies, invite leaderboard style, and the 30-hour booster benefit are unchanged.

## 2.0.8 — 2026-09-23

- Preserve voice-room names when invitations end: fetch uncached channels, use the channel object supplied by deletion events, and save readable names in new invitation messages.
- Show channel IDs when legacy names cannot be recovered, mark confirmed deleted channels, and retain retries for transient lookup failures.
- Increase the default private-room booster bonus to 30 voice hours in both shop text and purchase/renewal discounts. Explicit settings still take precedence; zero disables the bonus.
- Retain the existing user-mention style for invite leaderboards. Previously ended messages are not rewritten.
- No dependency or schema changes are required from 2.0.7. Set `booster_discount_hours: 30` in the deployment's `privateroom.yaml` and deploy the new invitation locale keys while preserving server-specific wording.

## 2.0.7 — 2026-09-17

- Replaced `/ga_description` with `/ga_change <giveaway_id>`. Its private confirmation panel edits the prize, description, provider, winner count, total duration, entry requirements, and image on the original activity.
- Keep existing participants eligible when requirements change. New entries, including people who leave and rejoin, use the updated requirements. Duration remains relative to the original publication time.
- Reject expired activities and stale drafts. Serialize edits, endings, extensions, and panel refreshes; restore settings after a failed message edit without overwriting participant records.
- Reference uploaded giveaway images by attachment filename so editing, refreshing, or ending an activity does not display the image twice. Image uploads acknowledge the interaction before downloading the file.
- Added 16 regression cases; all 215 offline tests pass. No dependency or schema changes are required when upgrading from 2.0.6. Preserve server locale overrides, back up the database and key, and validate the candidate before the brief process switch.

## 2.0.6 — 2026-09-13

- Made room invitation buttons persistent across restarts and removed their ten-minute callback expiry. Full ends one invitation; the room remains available for another round.
- Added explicit pending, active, and ended invitation states. Each room has at most one active invitation, and display boards retain it until full, replacement, or room deletion.
- Unified both full-button paths around an exact invitation ID. Room members can end the current invitation without being its original poster; stale clicks cannot end a newer invitation.
- Publish the new message before atomically replacing the previous invitation. Persist message synchronization and bound retries so partial failures can recover without repeating an uncertain send.
- Added migration of identifiable legacy invitations and compatibility feedback for old messages whose records no longer exist. Back up encrypted databases and rehearse the migration before switching; do not run the old expiry cleaner against the new lifecycle data.
- Added acknowledgement diagnostics and safe aborts for expired interactions. The cause of intermittent Discord `10062` errors remains unconfirmed; this release does not claim to eliminate network or gateway delays.
- Validated 199 offline tests, encrypted database migration, real Discord message readbacks, and user clicks after a restart and about 16 minutes, including ordinary-message replacement and the room control panel.

## 2.0.5 — 2026-09-12

- Excluded bot accounts from invite leaderboards, including bots with historical invite counts. Human inviters fill the remaining places in the existing count and user-ID order.
- Resolve uncached accounts through Discord so departed human inviters remain eligible. Accounts that cannot be resolved are skipped for that refresh and retried on the next one.
- Added a shared panel with lifetime rankings above the current month's Top 10, a divider, and the previous month's settled champion beside the update time.
- Added monthly settlement at 00:00 on the first day in `Europe/Berlin`, with daylight-saving transitions and startup catch-up. Additional rewards are 200, 150, and 100 points for the top three, and 60 points for places four through ten.
- First activation imports existing lifetime invite totals into that month's opening balance once. Later months contain only new attribution credits; existing lifetime counts and Shop balances are preserved.
- Added additive migrations for monthly credit, settlement, and notification records, plus unique Shop reward transaction keys to prevent duplicate payments. The `tzdata` dependency supplies portable IANA timezone data.
- Added placement-specific reward images and DMs that show the settled rank and additional points. Failed or interrupted notifications preserve payment records.
- Expanded tests for historical bots, monthly boundaries, pooled credits, concurrent count changes, opening-balance import, account lookup failures, payment recovery, reward images, and the combined panel.

## 2.0.4 — 2026-08-16

- Refined automatic team-up detection so the existing marker-plus-count grammar must match before the bot checks for a leading single-person count. Forms such as `1q4` and `一等全世界` receive the gentler prompt without misreading `稍微一等`, `1等`, or `一q`.
- Reworded the normal outside-voice response to a shorter room-creation prompt and added the gentler single-person response.
- Preserved the six-character silent-ignore filter while exempting messages containing `hks`, case-insensitively, alongside the existing `flex`, `rank`, and `aram` exceptions.
- Migrated the current `/achievements` list to Components v2 with native category separators and a large avatar thumbnail. The thumbnail falls back from the queried user's custom avatar to the bot's custom avatar, then to the user's default Discord avatar.
- Added regression coverage for team-up detection, six-character handling, Components v2 achievement layout, and avatar fallback order.

## 2.0.3 — 2026-08-15

- Added an optional defense that automatically applies a one-day temporary ban when a non-administrator sends a real `@everyone` mention.
- Exempted the guild owner, Discord administrators, configured Ban administrator users and roles, and members who can send messages in the configured administrator channel.
- Deleted the previous hour of message history by default while retaining compatibility with legacy `delete_message_days` settings.
- Reused temporary-ban DMs, persistence, notifications, scheduling, and automatic unbans; a failed database write now immediately rolls back the Discord ban.
- Added an account-security reminder to temporary-ban DMs and expanded regression coverage for exemptions, false positives, permission failures, persistence rollback, and repeat temporary bans.

## 2.0.2 — 2026-08-02

- Fixed check-in panels becoming permanently inactive after a transient Discord API failure during refresh or startup recovery.
- Deactivated check-in panel records only when Discord confirms that the channel or message no longer exists; permission and other HTTP failures remain retryable.
- Advanced daily rollover state per panel only after that panel message was edited successfully, preventing displayed dates and stored dates from diverging.
- Added regression coverage for transient HTTP failures, missing messages, successful edit-before-reset ordering, and per-panel daily-stat resets.

## 2.0.1 — 2026-07-04

- Added InviteGuard to silently clean active Discord invites older than the configured retention window.
- Added dry-run support, invite-code and creator whitelists, scheduled cleanup, and cleanup summaries.
- Added invite attribution storage and a Components v2 Top 15 invite leaderboard with viewer-local relative update time and bot avatar thumbnail.
- Added `/invite_sync`, `/invite_check_user`, and `/invite_create_embed` operator commands.
- Added configurable Shop point rewards for newly counted valid invites; the default is 60 points.
- Added pooled invite attribution with batch settlement and serialized invite-cache access.
- Added inviter reward DMs with a Components v2 layout, reward image, and leaderboard link when a valid panel exists.
- Documented required Discord invite permissions and the convention that default owner/admin access maps to `main.admin_channel_id`.

## 2.0.0 — 2026-06-27

- Completed the config 2.0 runtime migration: YAML configuration, locale-backed UI text, package-based cogs, and database-backed mutable feature data are now the active runtime path.
- Removed runtime registration for NotebookCog, RatingCog, and the old channel-based TicketsCog; historical code moved to `legacy-old-files-archive`.
- Added fake Discord interaction-flow tests for retained modules.
- Changed stale PrivateRoom renewals to extend from the current time instead of charging for already-expired days.
- Standardized Discord entity logging with name and ID formatting.
- Added migration tooling for pre-config-2.0 JSON deployments and expanded public YAML template documentation.
- Retired giveaway-related achievement categories while keeping GiveawayCog active.

## 1.9.1 — 2026-04-14

- Locked the Python runtime and dependency environment with `.python-version` and the project lock files.
- Added role-ID preflight validation before creating achievement, zodiac, MBTI, and gender pickup panels.
- Allowed optional `achievement_start_role_id` and `social_start_role_id` values in RoleCog.
- Hid feature-linked achievement content when its related module is disabled.
- Changed `/tickets_init` follow-up messages to public responses.
- Fixed VoiceStateCog startup ordering so `temp_channels` exists before cleanup begins.
- Updated BanCog task creation for current runtime compatibility and cleaner task cleanup.

## 1.9.0 — 2026-04-14

- Added feature toggles for per-module loading.
- Disabled modules and modules without valid config now skip cleanly without startup errors.
- Skipped modules no longer register their commands.

## 1.8.4 — 2026-01-11

### Bug fixes

- Fixed a PrivateRoom renewal path that could allow indefinite renewals in specific states.
- Added an in-room reminder when the user has disabled DMs and a room can be renewed.

## 1.8.3 — 2025-12-19

- Extended the makeup check-in application window to 180 days.
- Removed synchronization buttons and bottom prompts for full or already-complete parties.
- Enhanced `/print_voice_status` with daily/monthly peaks and yearly monthly charts.
- Removed duplicate guild-level command synchronization after restart or manual sync.

## 1.8.2b — 2025-10-23

- Fixed a PrivateRoom creation error and removed unused database methods and tables.
- Enabled automatic command synchronization for all commands.

## 1.8.1b — 2025-10-21

- Added a separate room-activity log for control-panel creation and team-up cleanup events.
- Added PrivateRoom renewal reminder DMs.
- Simplified `/check_log` with a log-type selector.
- Removed legacy database migration compatibility code and streamlined initialization.

## 1.8.0b — 2025-10-10

- Added the interactive voice-room control panel with unlock, lock, full, and soundboard actions.
- Added dynamic room-type colors and panel recovery after restart.
- Added automatic team-up full-state updates with database message tracking.

## 1.7.0b — 2025-09-09

- Added the interface-based daily check-in system with automatic panel refresh.
- Reworked channel-selection commands to use Discord's native channel selectors.
- Added hybrid channel selection and raw-ID removal for deleted channels.

## 1.6.5b — 2025-08-20

- Fixed room creation failures caused by blocked user IDs.
- Removed the old ticket system and its migration code.
- Added automatic cleanup for tickets whose channels no longer exist.

## 1.6.4b — 2025-08-13

- Fixed private-ticket permission handling.
- Fixed one-click archiving for old tickets.
- Added a temporary conversion command for non-private tickets in the new system.

## 1.6.3b — 2025-07-08

- Fixed achievement checks crashing when a user had many achievements.

## 1.6.2b — 2025-07-06

- Rebuilt AchievementCog and RoleCog around separated database and logic layers.
- Added total-check-in and consecutive-check-in achievement categories.
- Fixed the Accept button showing the wrong status in closed tickets.

## 1.6.1 — 2025-07-04

- Fixed TeamupDisplay rendering and removed the unwanted `@` section.
- Restored the legacy `/tickets_archive` command at the time; the old ticket system is no longer active in config 2.0.

## 1.6.0b — 2025-07-02

- Added the TeamupDisplay system with a two-minute refresh, game-type categorization, cleanup, and native Discord time/channel links.
- Removed the Rating system; its data was preserved but its commands were discontinued.

## 1.5.2b — 2025-06-30

- Fixed BanCog database uniqueness errors and ban logging.

## 1.5.1b — 2025-06-29

- Fixed automatic processing of expired temporary bans.
- Added `/ban_list_tempbans` and improved startup recovery of temporary bans.

## 1.5.0b — 2025-06-29

- Added BanCog with permanent bans, temporary bans, Discord timeouts, role/user administrator lists, notifications, persistence, and restart recovery.
- Updated the new thread-based ticket command structure.
- Marked the old channel-based ticket system as deprecated.

## 1.4.1b2 — 2025-06-17

- Fixed closed-ticket number display.

## 1.4.1b — 2025-06-17

- Added one-month PrivateRoom extensions.
- Added monthly makeup check-ins paid with Shop points.

## 1.4.0b — 2025-06-16

- Introduced the thread-based ticket system with modal confirmations, persistent controls, type-specific administrators, DM notifications, and rate-limited administrator additions.
- Added separate main and keyword-detection logs with configurable paths and UTF-8 support.

## Historical terminology

Older entries use names such as `Tickets_New_Cog`, `Rating_Cog`, and JSON config filenames. Those names describe historical releases only. See [LEGACY_ARCHIVE.md](LEGACY_ARCHIVE.md) for the archived implementation branch and [FEATURES.md](FEATURES.md) for the current runtime.
