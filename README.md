<p align="center">
  <img src="pics/readme-banner.svg" alt="Bird Bot — a blue bird wearing gaming headphones, with voice and team-up icons" width="100%">
</p>

<h1 align="center">Bird Bot</h1>

<p align="center">
  <strong>A modular, self-hosted Discord bot for gaming communities</strong>
</p>

<p align="center">
  <a href="README.zh-CN.md">简体中文</a>
  ·
  <a href="#features">Features</a>
  ·
  <a href="docs/en/FEATURES.md">Feature reference</a>
  ·
  <a href="docs/en/ARCHITECTURE.md">Architecture</a>
</p>

<p align="center">
  <a href="docs/en/CHANGELOG.md">
    <img src="https://img.shields.io/badge/CURRENT_RELEASE-v2.2.3-5865F2?style=for-the-badge&amp;logo=discord&amp;logoColor=white" alt="Bird Bot v2.2.3">
  </a>
  <a href="https://www.python.org/">
    <img src="https://img.shields.io/badge/PYTHON-3.12-3776AB?style=for-the-badge&amp;logo=python&amp;logoColor=white" alt="Python 3.12">
  </a>
  <a href="https://discordpy.readthedocs.io/">
    <img src="https://img.shields.io/badge/DISCORD.PY-2.7.1%2B-5865F2?style=for-the-badge&amp;logo=discord&amp;logoColor=white" alt="discord.py 2.7.1 or newer">
  </a>
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/LICENSE-MIT-2EA44F?style=for-the-badge&amp;logo=opensourceinitiative&amp;logoColor=white" alt="MIT License">
  </a>
</p>

<p align="center">
  Bird Bot brings temporary voice rooms, team-up tools, achievements, an economy, tickets,
  moderation, and server operations together in one modular service.<br>
  User-facing text lives in locale packs, while persistent data remains in the operator's
  local SQLite database, logs, and backups; SQLCipher encryption is available at rest.
</p>

<p align="center">
  <a href="https://discord.gg/birdgaming">
    <img src="https://discord.com/api/guilds/1146359014968537089/widget.png?style=banner2" alt="Join the Bird Gaming Discord" width="550">
  </a>
</p>

> The public Bird Gaming Discord linked above is the project's sample deployment and serves a Chinese-speaking community. This sample does not limit Bird Bot to Chinese communities.
>
> Bird Bot currently supports one Discord guild per process. The repository ships `zh_CN` as its complete sample and fallback locale. Additional languages require a matching `bot/locales/<lang>/` pack; slash-command descriptions also require a locale mapping in `bot/utils/slash_translator.py`.

## Features

| Area | What Bird Bot provides |
| --- | --- |
| Voice rooms and team-up | Temporary rooms, room controls, team-up invitations and voice prompts with stickers, and a live board grouped by game with automatic pagination |
| Community onboarding | Welcome images, welcome-channel messages, and configurable welcome DMs |
| Achievements and roles | Message, reaction, voice-time, and check-in achievements in a Components v2 progress page; rankings; role pickup panels; user signatures |
| Points shop | Daily and makeup check-ins, balances, transaction history, and separate controls for room sales and gradient name passes |
| Tickets | Thread-based tickets, per-type administrators, persistent controls, status tracking, and statistics |
| Moderation | Permanent bans, temporary bans, timeouts, @everyone spam defense, notification channels, and restart-safe temporary-ban recovery |
| Invite management | Expired-invite cleanup, invite attribution, pooled batch settlement, leaderboards, and configurable point rewards |
| Giveaways and games | Persistent giveaways, D&D dice expressions, and an interactive SpyMode game |
| Operations | Log inspection, voice activity reports, automatic database backups, and manual backups |

Persistent Discord panels recover after a restart where the corresponding feature supports them. Feature flags let each deployment load only the cogs it needs.

For command-by-command behavior and feature-specific gotchas, see the [feature reference](docs/en/FEATURES.md). The runtime boundaries and shared helpers are described in [ARCHITECTURE.md](docs/en/ARCHITECTURE.md).

## Preview

A [gradient name pass](docs/en/FEATURES.md#privateroomcog) lets members switch between Glacier, Sunset, Nebula and the optional Firefly at no extra cost.

![Glacier, Sunset, Nebula and Firefly gradient name colors](resources/images/shop/gradient-roles-4.png)

| Team-up panel | Achievement panel | Ranking panel |
| --- | --- | --- |
| ![Team-up panel](pics/discord-intent-review/teamup-panel.png) | ![Achievement panel](pics/discord-intent-review/achievement-panel.png) | ![Ranking panel](pics/discord-intent-review/rank-panel.png) |

## Requirements

- Python 3.12 or newer; this repository pins Python 3.12.3 in `.python-version`
- [`uv`](https://docs.astral.sh/uv/) for the locked environment
- A Discord application with a bot user
- Discord **Server Members Intent** and **Message Content Intent** enabled
- A host that can write the configured database, log, and backup paths

Bird Bot does not request Presence Intent. The simplest initial permission setup uses the `bot` and `applications.commands` scopes with Administrator permission. Operators can reduce permissions after validating every enabled feature; InviteGuard, temporary rooms, tickets, moderation, and role assignment require their corresponding Discord permissions.

## Quick start

### 1. Create the Discord bot

In the [Discord Developer Portal](https://discord.com/developers/applications):

1. Create an application and add a bot user.
2. Enable **Server Members Intent** and **Message Content Intent** under the bot settings.
3. Invite the bot with the `bot` and `applications.commands` scopes.
4. Save the bot token, guild ID, and an administrator channel ID for configuration.

See [DISCORD_INTENT_APPLICATION_GUIDE.md](docs/en/DISCORD_INTENT_APPLICATION_GUIDE.md) if the application needs Discord's privileged-intent review.

### 2. Install the project

```bash
git clone https://github.com/MrZoyo/Bird-Bot.git
cd Bird-Bot
uv sync --python 3.12.3
```

The direct dependencies live in `pyproject.toml`; `uv.lock` is the reproducible lock file. Do not edit `requirements.lock` by hand—it is a compatibility export.

### 3. Create local configuration

Copy the main template and the templates for the features you plan to enable:

```bash
cp bot/config/main.yaml.example bot/config/main.yaml
cp bot/config/voicechannel.yaml.example bot/config/voicechannel.yaml
```

On PowerShell, replace `cp` with `Copy-Item`.

Edit `bot/config/main.yaml` and set at least:

- `token`
- `guild_id`
- `admin_channel_id`
- the database and log paths, if the defaults do not fit the deployment
- each key under `features`

Disable every feature you have not configured. Enabled cogs with a missing or empty required config are skipped at startup, and their commands are not registered.

Real `bot/config/*.yaml` files are gitignored because they contain deployment IDs and secrets. Commit only the sanitized `*.yaml.example` templates.

### 4. Start the bot

```bash
uv run python run.py
```

At startup, Bird Bot loads enabled cogs and restores supported persistent views and background tasks. It synchronizes commands only when every enabled cog has loaded successfully. Check the logs and restart after correcting missing configuration or load errors. The admin-channel command `!synccommands` uses the same readiness check.

## Configuration

`bot/main.py::COG_SPECS` is the source of truth for active cogs and their required config files.

| Feature key | Cog | Required local config |
| --- | --- | --- |
| `voicechannel` | Temporary voice rooms | `voicechannel.yaml` |
| `welcome` | Welcome image, channel message, and DM | `welcome.yaml` |
| `invitation` | Team-up keyword detection and invitations | `invitation.yaml` |
| `invite_guard` | Invite cleanup, attribution, leaderboard, and rewards | `invite_guard.yaml` |
| `dnd` | D&D dice roller | None |
| `checkstatus` | Log and voice status tools | None |
| `achievements` | Achievements and rankings | `achievements.yaml` |
| `spymode` | SpyMode game | None |
| `giveaway` | Giveaways | `giveaway.yaml` |
| `role` | Role pickup and signatures | `role.yaml`, `achievements.yaml` |
| `backup` | Database backups | None |
| `tickets` | Thread-based tickets | `tickets.yaml` |
| `shop` | Check-in and point economy | `shop.yaml` |
| `privateroom` | Points shop, private rooms and gradient name passes | `privateroom.yaml`, `role.yaml` |
| `ban` | Ban, temporary ban, and timeout tools | `ban.yaml` |
| `teamup_display` | Team-up display board | `teamup_display.yaml` |

Configuration follows four rules:

1. Relative paths such as `./data/bot.db` resolve from the repository root, not the process working directory.
2. User-facing text belongs in `bot/locales/<lang>/`; runtime IDs, paths, colors, prices, limits, and content metadata belong in config YAML.
3. Mutable setup data, including voice-room entry rules and ticket types, is stored in SQLite and managed through Discord commands.
4. `welcome_text` remains in `welcome.yaml` because deployments commonly embed server-specific URLs and custom emoji IDs in it.

## First-run Discord setup

After the bot is online, initialize only the features you enabled:

| Feature | Common setup commands |
| --- | --- |
| Temporary voice rooms | `/vc_add`, `/vc_list`, `/vc_remove` |
| Team-up board | `/teamup_init`, `/teamup_type_add`, `/teamup_type_list` |
| Tickets | `/tickets_init`, `/tickets_add_type`, `/tickets_admin_list` |
| Check-in economy | `/create_checkin_embed` |
| Points shop | Run `/privateroom_init` for room sales, then publish with `/privateroom_setup <channel>`. Skip the first step for passes only. |
| Role and signature panels | `/create_role_pickup`, `/create_starsign_pickup`, `/create_mbti_pickup`, `/create_gender_pickup`, `/create_signature_pickup` |
| Invite leaderboard | `/invite_create_embed`, `/invite_sync` |
| Welcome flow | `/testwelcome` |

Slash command descriptions and option help appear in Discord's command picker. Some administrative commands must run in `main.admin_channel_id` or require feature-specific role and user permissions.

## Data, privacy, and encryption

Bird Bot stores only the state needed for enabled features: Discord IDs, panel locations, achievements, balances, tickets, moderation records, invite attribution, logs, and backups. It does not send this data to a service operated by this repository.

Keep these files out of source control and support messages:

- `bot/config/*.yaml`
- `.env` and `.local_secrets/`
- `data/*.db`
- logs and database backups
- SQLCipher keys

Database encryption is controlled through environment variables:

| Variable | Purpose |
| --- | --- |
| `DCGSH_DB_KEY` | Supplies the SQLCipher passphrase directly |
| `DCGSH_DB_KEY_FILE` | Reads the passphrase from a file |
| `DCGSH_DB_CREATE_KEY_FILE=1` | Generates the key file once when it does not exist |
| `DCGSH_DB_REQUIRE_ENCRYPTION=1` | Refuses to start without an encryption key |

`run.py` reads an ignored repository-root `.env` file for local deployments without overriding variables already supplied by the launcher. Production deployments should use host environment variables or a secret manager.

Read [PRIVACY.md](docs/en/PRIVACY.md) before production use. It contains the complete data inventory, retention behavior, backup notes, and the plaintext-to-SQLCipher migration procedure.

## Upgrading a deployment

Before upgrading, back up the database configured in `main.db_path` and the matching SQLCipher key file if encryption is enabled. For a running bot, use an online backup so it includes committed changes in the write-ahead log.

Use the Git-ignored directories `local/locales/<lang>/` and `local/images/` for deployment-specific text and artwork. Supply only the keys and image files you want to override. Back up these directories before upgrading. See [production customization](docs/en/ARCHITECTURE.md#production-customization).

If a deployment still customizes tracked files under `bot/locales/` and `resources/images/`, preserve those changes during upgrades.

```bash
git stash push -m "production overrides"
git pull --ff-only
git stash pop
uv sync --frozen --python 3.12.3
```

Review upstream config-template changes and apply relevant keys to the local YAML files. Restart the bot and inspect startup logs for skipped cogs or migration errors.

Database schema migrations run during startup where required. Never use `git reset --hard` or another force-overwriting update on a production checkout with server-specific locale or image changes.

### Upgrading from 2.2.2 to 2.2.3

Voice rooms visible to `@everyone` now support `/invt`, keyword recruitment and board listings even when the owner blocks individual members or roles. Blocked members may see the recruitment message and room link in public listings. The link grants no permission to view or join the room. Restrictions on separate source channels still apply.

No database migration, configuration changes or dependency updates are required.

### Upgrading from 2.2.1 to 2.2.2

No schema or dependency changes. Preserve server overrides and merge the new locale keys. Verify `role.signature.helper_role_id` when room bonuses are enabled, or set `privateroom.booster_discount_hours: 0` to disable the bonus. Board sources and voice rooms must be visible to the default role with no explicit view denial.

### Upgrading from 2.2.0 to 2.2.1

No schema or dependency changes. Preserve server overrides and merge locale updates for tickets, private rooms, status, SpyMode, dice and moderation.

### Upgrading from 2.1.1 to 2.2.0

- Rehearse the [upgrade and rollback procedure](docs/DEPLOYMENT.md) on a backup copy. InviteGuard v4 adds `invite_pending_rewards` for newly attributed rewards. Historical counts stay unchanged and generate no payouts. Keep the table if you roll back so a later upgrade can retry pending payments.
- Merge new keys from `main.yaml`, `backup.yaml`, `shop.yaml`, `privateroom.yaml`, `tickets.yaml` and `ban.yaml` under `bot/locales/zh_CN/`. Check the private room revocation description in `commands.yaml`. After restart, check command sync and open ticket controls. Review any threads deleted while the bot was offline, since those tickets may still appear open.

### Upgrading from 2.1.0 to 2.1.1

To enable Firefly, [create its role](docs/en/FEATURES.md#privateroomcog) and set `gradient.role_ids.firefly`. Existing three-color configurations still work. No database migration is required.

### Upgrading from 2.0.12 to 2.1.0

- **Room sales** remain enabled by default. Follow the [shop setup guide](docs/en/FEATURES.md#privateroomcog) to configure three gradient roles before enabling passes. Existing panels update in place. Never use `/privateroom_reset` to refresh them.
- The [new team-up board](docs/en/FEATURES.md#teamupdisplaycog) converts the original message to Components V2 and adds pages as needed. Its link stays the same, but Discord cannot switch that message back to an embed. Review the [deployment and rollback guide](docs/DEPLOYMENT.md) first.
- **Before upgrading**, back up the database, keys and local customizations. The relevant cogs add `shop_gradient_passes` and `teamup_display_pages` on startup. Replace `/achievement_ranking` with `/rank [date]`.

### Earlier upgrades

Version 2.0.12 ranks equal invite totals by the earliest time reaching that total. Back up the encrypted database before the additive InviteGuard v3 migration; existing monthly settlements remain unchanged. Use the [default minimum-downtime deployment procedure](docs/DEPLOYMENT.md) for production releases.

Version 2.0.11 restores only open ticket controls at startup. Closed history no longer enters the recovery queue or adds batch delays. Repeated or concurrent ready events preserve completed recovery work, while failed operations can retry. `/tickets_refresh_buttons` still repairs controls for open and closed tickets. Upgrading from 2.0.10 requires no schema, dependency, config, or locale changes. See the [ticket reference](docs/en/FEATURES.md#ticketscog).

Version 2.0.10 prevents team-up replies from relaying mass or role mentions. It removes `@everyone`, `@here`, `<@ID>`, and `<@&ID>` from invitation text and displayed signatures, while retaining `<@!ID>` for display. New invitations allow notifications only to their author; full-state updates and team-up boards suppress all mentions. Historical content is filtered when rendered. Upgrading from 2.0.9 requires no schema, dependency, config, or locale changes. See the [invitation reference](docs/en/FEATURES.md#createinvitationcog).

Version 2.0.9 restores the original Discord channel-link appearance before invitations are marked full. Room names are stored separately in a nullable `voice_channel_name` column, preserving deletion and restart recovery without changing the active message. Back up the database before the automatic additive migration; dependencies and the 30-hour booster benefit are unchanged.

Version 2.0.8 preserves voice-room names when invitations end after room deletion or a cache miss, and raises the default private-room booster bonus to 30 voice hours. Existing deployments should set `privateroom.booster_discount_hours: 30` in their runtime YAML. Deploy the new invitation locale keys with the code while preserving server-specific wording. No dependency or schema changes are required from 2.0.7; invite leaderboards retain their existing mention style.

Version 2.0.7 replaces `/ga_description` with the `/ga_change` confirmation panel. Administrators can edit an active giveaway while preserving existing entries; new requirements apply only to subsequent entries. It also prevents uploaded images from appearing twice after message edits. Upgrading from 2.0.6 requires no dependency or schema changes. Deploy the code and new locale keys together, then confirm that startup command sync exposes `/ga_change` and removes `/ga_description`. See the [Giveaway reference](docs/en/FEATURES.md#giveawaycog).

The 2026-10-01 fix retains version 2.0.9 and restores the five-minute team-up display window. Same-room republication restarts the window; the next two-minute refresh hides expired entries without ending invitations or disabling full buttons. Busy boards keep complete entries within Discord's text limit and report omissions. Deploy the new `teamup_display.messages.overflow` locale key with the code, preserving server wording. No schema or dependency changes are required.

Version 2.0.6 adds a persistent room-invitation lifecycle and startup migration. Invitations remain active until ended, replaced, or their room is deleted; board visibility has its own time limit. Both full buttons target the same invitation state, and invitation buttons survive restarts. Rehearse the migration on an encrypted backup, preserve server locale overrides, and keep the old process stopped during the migration. The old expiry cleaner is incompatible with the new lifecycle data; preserve the current database and use a reviewed forward repair if startup fails after migration. See the [invitation upgrade notes](docs/refactoring/ROOM_INVITATION_LIFECYCLE.md). Intermittent Discord `10062` errors now have acknowledgement diagnostics but remain an unresolved latency issue.

For deployments upgrading from before 2.0.5, that version includes the monthly invite leaderboard and additive InviteGuard/Shop migrations. Install the locked `tzdata` dependency and validate the new code against a private database backup before switching. With `monthly_enabled: true` (the default), first startup imports existing invite totals into the activation month once; later months count only new credits. Confirm `monthly_timezone: Europe/Berlin` and preserve all existing panel IDs. See the [InviteGuard reference](docs/en/FEATURES.md#inviteguardcog) for settlement and notification behavior.

For a short outage, fetch and validate the release, prepare dependencies, and verify backups while the current bot is running. Stop the existing process only for the code switch and startup migration, then immediately restart through that deployment's usual service or launcher. Verify Discord login, cog loading, database integrity, invitation migration, preserved overrides, and panel recovery before updating another server. A code rollback is safe only before the lifecycle migration has committed. After migration, preserve the current database and follow the invitation recovery notes; never replace a live database with an older backup after it has accepted new activity.

## Migrating from pre-2.0 JSON configuration

Config 2.0 uses YAML, locale files, and database-backed mutable setup data. Test migration against copies of the old configuration and database:

```bash
uv run python tools/migrate_config_to_yaml.py
# Review tools/migration_report.md and the generated YAML/locale output.
uv run python tools/seed_db.py
```

The migration maps legacy `config_tickets_new.json` data to the current ticket system and skips removed RatingCog and old TicketsCog sources. Migration outputs can contain real Discord IDs and are gitignored.

## Project layout

```text
.
├── run.py                    # Loads local environment data and starts the bot
├── bot/
│   ├── main.py               # Bot factory, feature registry, cog loading, command sync
│   ├── cogs/                 # Active feature packages
│   ├── config/               # Public *.yaml.example and ignored local *.yaml
│   ├── locales/              # User-facing locale text
│   └── utils/                # Config, database, i18n, logging, media, and shared helpers
├── resources/                # Runtime fonts and images
├── docs/                     # Detailed feature and architecture references
├── tools/                    # Migration, encryption, locale, and maintenance tools
├── tests/                    # Offline pytest and fake Discord interaction coverage
├── data/                     # Local database and logs; runtime files are ignored
└── backup/                   # Automatic and manual database backups
```

Each active cog is a package under `bot/cogs/`. Runtime database access goes through `bot.utils.db_connect.connect_database()` so plaintext and SQLCipher deployments use the same connection path.

## Development

Install the test and lint extras:

```bash
uv sync --frozen --extra test --extra lint --python 3.12.3
```

Run these checks locally.

```bash
uv lock --check
uv pip check --python .venv
uv run --no-sync python -m ruff check bot tests tools
uv run --no-sync python -m compileall -q bot tests tools
uv run --no-sync python -X utf8 tools/check_locales.py
uv run --no-sync python -m pytest -q
```

The [CI workflow](.github/workflows/ci.yml) runs checks in public repositories on pushes and pull requests to `main` or on manual dispatch. The automated suite uses temporary databases and fake Discord interactions. Use a staging guild for behavior that depends on Discord itself, including permissions, command synchronization, persistent views after restart, rate limits, DMs, and client rendering.

Before contributing, read [CLAUDE.md](CLAUDE.md). It defines the current architecture, logging format, migration rules, testing commands, and safety requirements. Keep active docs and tests aligned with `bot/main.py::COG_SPECS`; NotebookCog, RatingCog, and the old channel-based TicketsCog are retired.

## Documentation

| Document | Purpose |
| --- | --- |
| [FEATURES.md](docs/en/FEATURES.md) | Detailed active-cog behavior, commands, defaults, and gotchas |
| [ARCHITECTURE.md](docs/en/ARCHITECTURE.md) | Runtime flow, data ownership, database layer, UI, and extension points |
| [CHANGELOG.md](docs/en/CHANGELOG.md) | Release history moved out of the README |
| [PRIVACY.md](docs/en/PRIVACY.md) | Stored data, privileged intents, retention, backups, and SQLCipher |
| [DISCORD_INTENT_APPLICATION_GUIDE.md](docs/en/DISCORD_INTENT_APPLICATION_GUIDE.md) | Discord privileged-intent application guidance |
| [LEGACY_ARCHIVE.md](docs/en/LEGACY_ARCHIVE.md) | Location of archived legacy implementations and templates |

## License

Bird Bot is available under the [MIT License](LICENSE).
