# DCGameServerHelper Developer Guide

This file is the detailed project guide for coding agents and maintainers. `AGENTS.md` is intentionally short and points here.

## Agent Workflow

- Read this file first, then inspect the code relevant to the current task.
- When the user asks to continue, fix, refactor, or test, execute directly. Ask only when the requirement is genuinely ambiguous or risky.
- Communicate with the user in Chinese. Keep command, path, and log excerpts concise, and do not expose secrets.
- Per user preference, environment validation, imports, compile checks, tests, `uv`, and dependency checks should be run outside the sandbox with approval/escalation. If the venv is missing packages, install/sync them as part of the task.

## Project Overview

DCGameServerHelper is a Discord bot built on `discord.py`. It uses a modular cog architecture, YAML runtime configuration, locale YAML files for user-facing text, and SQLite for persistent state.

The current refactor target is config 2.0 and package-based cogs. Legacy JSON config files and removed cogs are historical inputs only; the runtime path is YAML + package cogs.

## Repository Structure

- `run.py`: launcher; loads the repository-local `.env` through `runtime_env.load_env_file()` before importing `bot.main.run_bot()`.
- `runtime_env.py`: minimal local `.env` loader used by `run.py`; it resolves relative `DCGSH_DB_KEY_FILE` values from the `.env` file's directory and does not override existing launcher-provided environment variables.
- `bot/main.py`: bot factory, `COG_SPECS`, setup hook, cog loading, logging setup, command sync.
- `bot/cogs/`: active feature packages. Each active cog is a package, not a flat `*_cog.py` module.
- `bot/utils/`: shared helpers, config loader, DB managers, i18n, path helpers, logging format helpers.
- `bot/config/*.yaml.example`: public templates. Operators copy these to `*.yaml`.
- `bot/config/*.yaml`: real local runtime config, gitignored and sensitive.
- `bot/locales/<lang>/<cog>.yaml`: locale files loaded through `bot.utils.i18n.t()`.
- `tools/`: migration, locale check, DB seed, and maintenance scripts.
- `tests/`: pytest smoke coverage for offline-verifiable behavior.
- `data/bot.db`: default local SQLite database, gitignored.
- `backup/`: database backups.
- `.cache/`: local scratch/backup output, not for commits.

## Active Cogs

`bot/main.py::COG_SPECS` is the source of truth. Current active cogs:

- `VoiceStateCog` in `bot.cogs.voice_channel`
- `WelcomeCog` in `bot.cogs.welcome`
- `CreateInvitationCog` in `bot.cogs.create_invitation`
- `InviteGuardCog` in `bot.cogs.invite_guard`
- `DnDCog` in `bot.cogs.games.dnd`
- `CheckStatusCog` in `bot.cogs.check_status`
- `AchievementCog` in `bot.cogs.achievement`
- `SpyModeCog` in `bot.cogs.games.spymode`
- `GiveawayCog` in `bot.cogs.giveaway`
- `RoleCog` in `bot.cogs.role`
- `BackupCog` in `bot.cogs.backup`
- `TicketsCog` in `bot.cogs.tickets`
- `ShopCog` in `bot.cogs.shop`
- `PrivateRoomCog` in `bot.cogs.privateroom`
- `BanCog` in `bot.cogs.ban`
- `TeamupDisplayCog` in `bot.cogs.teamup_display`

NotebookCog, RatingCog, and the old channel-based TicketsCog are removed from runtime. Do not reintroduce tests or active docs for removed cogs unless the user explicitly asks to restore them.

## Configuration

Runtime config is YAML:

- `main.yaml`: token, guild, database path, log paths, locale, feature flags.
- Per-feature YAML files: `voicechannel.yaml`, `tickets.yaml`, `shop.yaml`, etc.
- `Config` in `bot/utils/config.py` loads `bot/config/<name>.yaml`, caches it, validates `main`, and normalizes runtime paths from repo root.
- Relative paths such as `./data/bot.db` resolve from the repository root, not the process CWD.
- Keep both `.yaml.example` templates and local real YAML commented. Comments should explain units, Discord ID targets, DB/locale ownership, and whether a key is currently read by runtime code.
- Unless a feature has its own explicit permission table, "owner / admin" project wording means users who can use the default admin channel (`main.admin_channel_id`) through Discord channel permissions. Commands should reuse `check_channel_validity` for that default boundary.
- Signature change cooldown uses 3 fixed change slots and reads `role.signature.cooldown_days` for the slot reuse window; default is 7 days. `role.signature.max_changes_per_week` is a historical compatibility field and is not read by runtime code. Teamup display visibility uses `display.invitation_expire_minutes` (default 5); this is separate from the room link and invitation lifecycle.

Legacy JSON:

- `tools/migrate_config_to_yaml.py` migrates old `config_*.json` into YAML/locale/DB seed outputs.
- `config_tickets_new.json` maps to the current `tickets` target.
- `config_tickets.json` and `config_rating.json` are deprecated source files and are skipped.
- `tools/seed_db.py` loads migrated DB-bound maps into SQLite: `voicechannel.channel_configs` and `tickets.ticket_types`.

Never commit real YAML configs, real JSON configs, `tools/migration_db_seed.json`, or `tools/migration_report.md`.

## Deployment And Production Drift

- Public upstream: https://github.com/MrZoyo/Bird-Bot, branch `main`. Production has separate EU and NA deployments. Read `docs/DEPLOYMENT.md` and the gitignored `ops/production.local.md` inventory before deployment; verify live identities each time.
- The user authorizes the normal release workflow after tests pass: increment the patch version (for example `2.0.11` → `2.0.12`), update release notes, push the release, then update EU and NA sequentially. Use the minimum-downtime procedure in `docs/DEPLOYMENT.md` by default; do not ask for the same routine release approval again.
- Prepare candidate code, dependencies, private backups, and migration rehearsals while the existing bot runs. Stop only for the final backup/code switch/startup. Confirm readiness and preserved customizations on the first host before switching the second. Never run two bot instances against the same production database/token.
- This repository is the generic upstream codebase. Production deployments run a clone of it and intentionally customize user-facing content in place, so a production checkout is not expected to be clean against HEAD.
- Config YAML already follows the template model: only `*.yaml.example` is committed; each deployment writes its own gitignored real `*.yaml`.
- Tracked locale YAML under `bot/locales/` and tracked images under `resources/images/` are default/sample content. Production servers may edit them locally; that drift is expected and correct.
- For new per-server overrides use ignored `local/locales/<lang>/<module>.yaml` and `local/images/`. Preserve existing in-place customizations and back up both directories during upgrades. Keep format fields compatible with the original keys.
- Never run `git checkout -- .`, `git reset --hard`, or any force-overwriting pull over `bot/locales/` or `resources/images/` on a production box. Upgrade with `git stash && git pull && git stash pop` (or an equivalent diff-preserving flow) and keep the server-side text when conflicts appear.
- Direction of sync: generic wording and feature text belong in the repo; server-specific branding stays server-local. When a production-only edit turns out to be generally useful, port it back into the repo instead of leaving it as drift.
- Do not hardcode host environment facts (timezone, server names, entry invite codes) into locale text; derive them at runtime (see the check-in footer `{tz_label}`) or keep them in per-server config.

## Locale And Text

- User-facing text should live in `bot/locales/<lang>/<cog>.yaml`. The repository ships `zh_CN` as its complete sample and fallback locale; deployments may add complete locale packs for other languages.
- Code reads text with `bot.utils.i18n.t("cog.key")`.
- Slash command descriptions and parameter help use locale keys under `bot/locales/<lang>/commands.yaml`; command names remain English. New Discord languages also need a mapping in `bot/utils/slash_translator.py`.
- Run `./.venv/Scripts/python.exe -X utf8 tools/check_locales.py` after adding or moving locale keys.
- `welcome_text` is the current explicit exception: it may embed real Discord URLs/custom emoji IDs, so it remains in ignored `welcome.yaml` and has a sanitized `.yaml.example` form.
- Welcome DM copy, Shop modal labels, PrivateRoom modal labels, Achievement rank UI text, and InviteGuard reward notification DM copy (`invite_guard.notification.*`) are locale-backed. Their YAML config should only carry runtime data such as IDs, colours, image paths, prices, limits, and time formats.
- `/rank` category buttons use the Discord Button `emoji` field for colored circles; keep the canonical mapping in `bot/cogs/achievement/rank_locale.py` and strip any locale emoji prefix before assigning the button label. Do not keep or regenerate `rank:` UI text in `bot/config/achievements.yaml`.
- Achievement definitions, role pick-up option names, and ranking type names remain YAML content metadata because they are coupled to thresholds, type ids, and role ids. Treat these as content/config data, not generic UI chrome.

## Database

- Main DB path comes from `main.db_path`, usually `data/bot.db`.
- All runtime SQLite connections must go through `bot.utils.db_connect.connect_database()` so SQLCipher encryption is applied consistently when `DCGSH_DB_KEY` or `DCGSH_DB_KEY_FILE` is set.
- Production encrypted deployments should set `DCGSH_DB_REQUIRE_ENCRYPTION=1`; keys must stay in environment/secret files, never YAML, logs, docs, or git.
- Local bot startup may use the ignored repository-root `.env` loaded by `run.py`; the local test pattern is `.env` pointing `DCGSH_DB_KEY_FILE` at an ignored `.local_secrets/*.key` file. Do not write the key value into docs, YAML, logs, or git.
- First-run key generation is explicit only: set `DCGSH_DB_KEY_FILE=/secure/path/db.key` and `DCGSH_DB_CREATE_KEY_FILE=1`; after the file is created, keep and back up that file securely and remove the create flag so a missing key fails loudly.
- Existing plaintext databases are migrated with `python -m tools.encrypt_database`; back up the plaintext source first and protect or delete that plaintext backup after validation.
- Use feature DB managers in `bot/utils/*_db.py`; do not put raw SQL in cogs unless there is already an established local exception.
- Several managers use persistent async connections. If a one-shot script creates one, close it explicitly before exiting.
- DB schema migrations use `bot/utils/schema_migrations.py` where needed.
- Before touching the local or production DB, back it up.
- Online backups use `bot.utils.db_backup.create_database_backup`. For paid state changes shared with Shop, use `ShopDatabaseManager.write_transaction` and `apply_balance_change` on the same connection. Keep Discord I/O outside the write transaction.
- PrivateRoom renewal semantics: a normal renewal extends from the current `end_date`; a stale active room whose `end_date` is already in the past extends from the current time, so a user is never charged for days that have already elapsed.

## Logging Rule

All bot logs should identify Discord entities with both name and id:

- Users/members: `display_name / username (id)` via `bot.utils.fmt_user` when nickname/display name and username differ; `display_name (id)` when they are identical.
- Channels/threads: `name (id)` via `bot.utils.fmt_channel`.
- Roles: `name (id)` via `bot.utils.fmt_role`.
- Guilds: `name (id)` via `bot.utils.fmt_guild`.
- If only a raw id is available, log `unknown (id)`.
- Numeric ids must use ASCII parentheses: `(1234567890)`, not `（1234567890）`.

This applies to root logs, `keyword_detection`, `room_activity`, cog logs, DB manager warnings, and future maintenance scripts. Do not log only a bare username, channel name, mention, or id when a Discord object is available.

## Team Invitation Full-State UI

The "room full" state for team invitation messages has one shared implementation:

- Use `bot.cogs.create_invitation.full_message.update_invitation_message_to_full()`.
- The group-channel full button and the room control panel full button must call the shared helper.
- Full state should use the `invitation.roomfull_title` and `invitation.invite_embed_content_edited` locale keys, red embed color, preserved fields/thumbnail, no stale footer/timestamp, and no buttons.

Do not fork a second full-message formatting path in another cog.

Room invitations are owned by `CreateInvitationCog.lifecycle` and `InvitationDatabaseManager`:

- Each voice room has at most one active invitation; the database enforces this with a partial unique index.
- Full means ending one invitation, not locking the voice room. Invitation buttons target an exact invitation id; room-panel buttons resolve the room's current invitation. Keep each entry's existing permission check.
- New invitations replace the previous generation atomically after sending the new message. A stale click must never end a newer generation.
- The display board reads active invitations published within `display.invitation_expire_minutes` (default 5). Same-room republication restarts this window; the next two-minute refresh hides expired entries without ending invitations or disabling buttons. Rendering preserves complete entries within Discord's text limits and reports omitted entries. Completed, successfully synchronized history is retained for 14 days.
- Dynamic invitation buttons are registered in `cog_load`; defer before database/network work. Ended-message updates are durable, idempotent, and retried at most three times. Report partial synchronization instead of unconditional success.
- Follow `docs/refactoring/ROOM_INVITATION_LIFECYCLE.md` for migration and regression coverage.

## Team Invitation Keyword Detection

- Keep the existing marker-plus-count grammar as the mandatory first gate for automatic team-up detection.
- Only after a valid marker-plus-count match may the detector inspect the character before the marker for a standalone `1`, `１`, or `一` current-party count.
- `1q4` and `一等全世界` are single-person examples. `稍微一等`, `1等`, and `一q` must not trigger because they lack the required marker-plus-count match.
- The six-character silent-ignore compatibility filter remains active. `flex`, `rank`, `aram`, and `hks` bypass it case-insensitively.

## Discord Interaction Tests

Prefer local fake / fixture tests for Discord interaction handlers before adding more manual test-server steps:

- Fake only the attributes and methods a handler actually uses, such as `interaction.user`, `followup.send`, `response.defer`, channel/message `send` or `edit`, and DB manager calls.
- Assert interaction responses, embed/view output, DB side effects, and ordering of critical operations.
- Do not use user tokens, selfbot behavior, or a second bot as the primary slash/button/modal automation strategy.
- Keep real staging guild E2E tests for behavior that needs Discord itself: permissions, command sync, persistent views after restart, rate limits, DM delivery, and client-visible UI.
- PrivateRoom renewal flow tests must preserve the current rule: write and read back the persisted `end_date` before charging or sending success notifications.

## Development Commands

Use the project venv. On this machine the working interpreter is:

```bash
./.venv/Scripts/python.exe
```

Common checks:

```bash
./.venv/Scripts/python.exe -m pytest -q
./.venv/Scripts/python.exe -m ruff check bot tests tools
./.venv/Scripts/python.exe -m compileall bot tests tools
./.venv/Scripts/python.exe -X utf8 tools/check_locales.py
./.venv/Scripts/python.exe -m pip check
uv lock --check
uv sync --frozen --dry-run --extra test --extra lint --python 3.12.3
```

## Testing Strategy

Test the intended outcome. When a requirement is clarified, update the original expectation. Do not add a separate test that only rejects a previous mistaken implementation. Reuse an existing flow or parameterize it for equivalent inputs. Keep distinct coverage for permissions, concurrency, retries, migrations and data integrity.

Current pytest smoke coverage includes:

- Config templates and runtime cog metadata.
- Locale key integrity.
- Log helper formatting.
- Static logging callsite scan for obvious raw Discord `.id` / `.name` / `.display_name` usage.
- UI metadata smoke for locale-backed Shop, PrivateRoom, Welcome DM, Achievement rank controls, and Components v2 panels.
- Ban fake interaction flow for tempban permission, duplicate-active checks, Discord ban failure, DB record, scheduling, notification ordering, the one-hour spam-message deletion default, and legacy `delete_message_days` compatibility.
- Shop fake interaction flow for daily check-in and makeup check-in modal charging order.
- Shop check-in panel refresh recovery: transient Discord HTTP / permission failures stay active for retry, only missing messages are deactivated, and daily state advances per panel only after a successful message edit.
- Modal text inputs target discord.py 2.7.1+: wrap inputs with `discord.ui.Label` instead of using deprecated `discord.ui.TextInput(label=...)`.
- Tickets fake interaction flow for confirmation modal, ticket creation, accept, and close handler ordering.
- PrivateRoom renewal date calculation, including stale active rooms left behind when the daily expiration task did not run.
- PrivateRoom fake interaction renewal flow, including persisted `end_date` readback before charging and failure without charge when DB readback is still expired.
- VoiceChannel fake interaction flow for Lock / Unlock / Soundboard / Full control-panel buttons.
- Giveaway fake interaction flow for draft publish, optional image payloads, personal join / leave feedback, cancel, and early end ordering.
- Giveaway editing uses `/ga_change` and the draft controls. Only confirmed settings are saved; total duration remains relative to the original start time. Existing participants stay eligible when requirements change; leaving and rejoining uses the new requirements. Tests cover stale drafts, expired activities, images, failed message edits, and concurrent ending. Keep settings writes separate from participant/winner columns and serialize message refreshes, edits, and endings with the giveaway lock.
- Role / Signature fake interaction flow for achievement role pickup and signature modal writes.
- Achievement / Rank fake interaction flow for manual operation confirmation, rank type buttons, the Components v2 achievement list, native category separators, and avatar fallback order.
- CreateInvitation keyword-flow coverage for marker-plus-count gating, single-person prompts, false-positive avoidance, and six-character `hks` handling.
- Welcome / Games fake interaction flow for Welcome DM, SpyMode, and DnD roll response.
- CheckStatus / Backup fake interaction flow for Where Is, voice status, log tail, and manual backup.
- InviteGuard cleanup and leaderboard logic for expired invite deletion, dry-run, invite-code whitelist, creator whitelist, missing `created_at`, per-invite failure isolation, invite-link sync, member-join attribution, rejoin lockout, Components v2 leaderboard refresh/create commands, and Shop point rewards for valid invites.
- InviteGuard settles concurrent joins in batches. The attribution baseline belongs to settlement, so scheduled and manual leaderboard refreshes preserve unconsumed uses. Locked rejoining members participate in the batch but cannot earn duplicate credit. Validate direct and pooled counts, ignored and ambiguous joins, missed or delayed synchronization, and in-flight arrivals. InviteGuard v4 commits pending points with attribution and retries payment through a stable Shop transaction key. Historical counts do not trigger payments.
- InviteGuard reward notification DM: after reward points are actually credited, the inviter receives a Components v2 DM (Container with locale-backed title/body, separators, `resources/images/invite_reward.png` MediaGallery attachment, total-invite-count footer, plus a top-level ActionRow link button jumping to the leaderboard panel message). Sending is gated on `reward_notification_enabled` and a valid leaderboard panel (runtime or configured channel + message id); notification failures (Forbidden, HTTPException, missing image) never affect attribution or points. Covered: DM view structure and link URL, invalid-panel and disabled-config skips, pooled per-inviter `body_pooled` summary notifications, Forbidden isolation, zero-points skip, and attribution-then-points-then-DM ordering.
- InviteGuard monthly leaderboard: a shared panel shows the current top ten, lifetime rankings, and the previous calendar month's settled champion. The initial lifetime totals are imported into the activation month once; later credits use attribution timestamps and are stored atomically with lifetime counts. `Europe/Berlin` midnight boundaries handle DST, frozen monthly results survive restarts, Shop transaction keys prevent duplicate payouts, and notification claims prevent automatic duplicate DMs after an uncertain send. Tests cover opening-balance import, year/DST boundaries, bot filtering, Top 10 rewards, offline catch-up, account lookup failures, payment recovery, and DM failure isolation.
- Temporary JSON-to-YAML migration smoke.
- Background loop offline guard.
- Offline DB manager smoke for retained modules.
- Shared team invitation full-state formatting for legacy embed messages and Components v2 panels.
- Explicit gateway-intent selection, SQLCipher database encryption helpers, and first-run DB key-file generation.
- Feature-linked achievement visibility: if `main.features.shop` is false, `checkin_sum` / `checkin_combo` disappear from achievement displays, rank buttons, and Role achievement pickup. Giveaway achievement categories are retired and remain hidden even when GiveawayCog is enabled.

Current P3-9 status:

- Done: current fake interaction flow list is complete for PrivateRoom, Shop, Tickets, Ban, VoiceChannel, Giveaway, Role / Signature, Achievement / Rank, Welcome / Games, CheckStatus / Backup, and InviteGuard.
- Current results and verification scope are recorded in [the reliability plan](docs/refactoring/RELIABILITY_PLAN.md).
- Next default target: targeted real test-server validation for new changes / side-effect paths only when explicitly approved.
- Add more fake interaction tests only for new bugs, payload replay work, or new features.

Real Discord behavior still needs test-server validation for slash commands, permission failures, persistent views, buttons, Discord rate limits, DMs, command sync, and UI screenshots/logs where relevant.

## Refactor And Safety Rules

- Prefer existing package/cog patterns over new abstractions.
- Keep edits scoped to the requested module unless shared behavior is clearly involved.
- Use `logging` instead of `print` in runtime code.
- Avoid bare `except:`.
- Do not revert user changes in a dirty worktree.
- Do not commit or print secrets.
- Do not use `old_function/` as an active runtime dependency. Use the `legacy-old-files-archive` branch for old implementation reference.
- If adding a new active cog, update `COG_SPECS`, config templates, locale files, tests/checklist, and documentation together.
