# Privacy and Data Handling

<p align="center">
  <a href="../../README.md"><img src="https://img.shields.io/badge/README-HOME-2EA44F?style=for-the-badge" alt="Back to the English README"></a>
  <a href="../zh-CN/PRIVACY.md"><img src="https://img.shields.io/badge/READ_IN-%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-5865F2?style=for-the-badge&amp;logo=googletranslate&amp;logoColor=white" alt="Read in Simplified Chinese"></a>
</p>

This document describes what Bird Bot stores, why it stores it, and how an
operator should protect it. Bird Bot is self-hosted: data is stored in the
operator's local SQLite database and local log/backup files, not in a hosted
service controlled by this repository.

## Discord Privileged Intents

Bird Bot requests only the gateway intents it currently needs:

- `Guild Members`: welcome messages, member-count display, role-based ticket admin expansion, invite join/leave attribution, and member objects selected in slash commands.
- `Message Content`: team-up keyword detection and message-count achievements.
- `Voice States`: temporary voice rooms, voice-time achievements, private-room eligibility, and voice status commands.
- `Guild Messages` and `Guild Reactions`: message/reaction achievements, panels, and interaction recovery.

Bird Bot does not request `Guild Presences`. It does not use online/offline
status, activities, platform information, or rich presence data.

Discord's privileged-intent review guide lists `Guild Presences`, `Guild
Members`, and `Message Content` as privileged intents, and says these intents
are disabled by default because of the data they grant. Operators should enable
only the two privileged intents Bird Bot uses: Server Members Intent and
Message Content Intent.

Reference: https://docs.discord.com/developers/gateway/getting-started-with-privileged-intent-review

## Stored Data

The bot stores Discord snowflake IDs and feature state required to restore
panels, track progress, and continue scheduled tasks after restart.

- Voice rooms: temporary voice channel IDs, creator user IDs, control-panel message IDs, room type, soundboard state, and timestamps.
- Team-up boards store user IDs, source and voice channel IDs, room names, recruitment text, player counts, game types, invitation message IDs, publication times, invitation states, and channel and message IDs for primary and overflow pages.
- Achievements: user IDs, message/reaction counts, voice time, monthly counters, active voice sessions, and manual admin operation records.
- Shop and check-in: user IDs, point balances, transaction records, check-in dates, streaks, makeup check-in state, and check-in panel message IDs.
- Gradient passes store guild and member IDs, expiry times and the role IDs to remove. The points ledger uses Discord interaction IDs to distinguish checkout requests.
- Private rooms: owner user IDs, private-room channel/category IDs, start/end dates, status flags, and shop panel message IDs.
- Tickets: thread IDs, ticket creator IDs, type names, ticket numbers, member IDs added to the ticket, accept/close state, and close reasons.
- Role and signature features: persistent role panel message IDs, user IDs, user-provided signatures, signature change timestamps, and signature-disable flags.
- Ban features: user IDs, guild IDs, moderator IDs, ban reasons, unban timestamps, active/inactive state, and Discord delete-message-day setting.
- Giveaways: giveaway IDs, channel/message IDs, creator IDs, prize/description text, participant IDs, winner IDs, requirements, and end state.
- Invite guard and leaderboard: guild/user IDs, inviter user IDs, invite codes, invite channel IDs, invite use counts, attribution status, join/leave counters, leaderboard message/channel IDs, and ignored/active invite-link state. Invite rewards are recorded in the Shop balance and transaction tables.
- Pending invitation payments retain guild and inviter IDs, the joining member ID when known, count, points, note and creation time. Payment confirmation removes the pending record. The Shop ledger retains a unique reward key to prevent duplicate payments.
- Monthly invite rankings additionally retain the activation month and timezone, timestamped credit amounts and sources, monthly settlement times, winners' ranks/counts/points, payment timestamps, and DM delivery status/message IDs. Unique Shop transaction keys identify monthly rewards and prevent duplicate credits after retries.
- Check-status samples: timestamped aggregate voice counts and active channel counts.
- Config tables: feature setup state such as ticket types, voice-channel rules, game-type mapping, and panel message locations.

Since 2.0.10, new invitation text is stored after removing `@everyone`, `@here`,
`<@ID>`, and `<@&ID>`; `<@!ID>` remains in the stored text. The same filter is
applied when displaying signatures and historical invitation content. Saved
signatures and existing invitation rows are not rewritten, and users' original
Discord messages are unchanged. Existing retention rules still apply.

The bot does not intentionally store Discord access tokens in the database.
Bot tokens and runtime configuration live in ignored local YAML files under
`bot/config/*.yaml`.

## Logs and Backups

Runtime logs are local files configured in `main.yaml`:

- Main bot log.
- Keyword detection log.
- Room activity log.

Logs identify Discord entities with names and IDs so server operators can
debug moderation and room-management issues. The log retention count is
controlled by `log_backup_count`.

`BackupCog` takes online snapshots every six hours. Manual backups use
`/backup_now`. Each directory keeps its latest 20 snapshots. SQLCipher
deployments use the same key for the snapshot. A snapshot is published only
after it reopens and passes an integrity check. Back up the key separately.

## Database Encryption

Bird Bot uses SQLCipher-backed at-rest encryption for the SQLite database when
a key is configured. The runtime key must come from the environment, not YAML:

- `DCGSH_DB_KEY`: passphrase used by SQLCipher.
- `DCGSH_DB_KEY_FILE`: path to a file containing the passphrase.
- `DCGSH_DB_CREATE_KEY_FILE=1`: generate `DCGSH_DB_KEY_FILE` once if it
  does not exist.
- `DCGSH_DB_REQUIRE_ENCRYPTION=1`: fail startup if no key is configured.

For local test runs, `run.py` also reads a repository-root `.env` file before
importing the bot. The file is gitignored and may point `DCGSH_DB_KEY_FILE` to
an ignored local key file such as `.local_secrets/local-test-db.key`. Existing
launcher-provided environment variables are not overwritten, and relative
`DCGSH_DB_KEY_FILE` values in `.env` resolve from the `.env` file's directory.
Production launchers should prefer host environment variables or a secret
manager and may omit the local `.env` file entirely.

When a key is configured, all runtime database managers open SQLite through
`bot.utils.db_connect.connect_database()`, which applies `PRAGMA key` and
verifies that the database is readable before feature SQL runs.

To encrypt an existing plaintext database:

```bash
export DCGSH_DB_KEY_FILE='/secure/bird-bot/db.key'
export DCGSH_DB_CREATE_KEY_FILE=1
python -m tools.encrypt_database data/bot.db data/bot.encrypted.db \
  --backup-source backup/db_backup_manual/plain-before-encryption.db
mv data/bot.encrypted.db data/bot.db
unset DCGSH_DB_CREATE_KEY_FILE
export DCGSH_DB_REQUIRE_ENCRYPTION=1
```

For PowerShell:

```powershell
$env:DCGSH_DB_KEY_FILE = 'C:\secure\bird-bot\db.key'
$env:DCGSH_DB_CREATE_KEY_FILE = '1'
python -m tools.encrypt_database data/bot.db data/bot.encrypted.db --backup-source backup/db_backup_manual/plain-before-encryption.db
Move-Item -Force data/bot.encrypted.db data/bot.db
Remove-Item Env:DCGSH_DB_CREATE_KEY_FILE
$env:DCGSH_DB_REQUIRE_ENCRYPTION = '1'
```

The plaintext backup created during migration is sensitive. Move it to an
offline encrypted backup location or delete it after validating the encrypted
database.

The generated key file is also sensitive. Keep a secure offline copy; if the
key is lost, existing encrypted database and backup files cannot be decrypted.

## Retention and Deletion

- Team-up entries leave display boards five minutes after publication by default. Hiding an entry does not delete its invitation record. Completed invitations are cleaned up after 14 days once message synchronization succeeds.
- Reclaiming a surplus board page removes its message reference. Expired passes are cleared after role removal or confirmed member departure. Failed cleanup remains pending for retry. The points ledger retains payment history.
- Temporary voice room rows are removed when the managed channel no longer exists.
- Inactive temporary ban records can be cleaned by the ban database cleanup path; active records are kept until unban handling completes.
- Logs rotate according to `log_backup_count`.
- Automatic DB backups keep the latest 20 backup files per backup directory.
- User signatures can be cleared by an administrator through the role/signature tools.
- Other feature data is retained while the feature needs it for auditability, rankings, restore-after-restart behavior, or moderation history. Operators can remove data manually from the SQLite database after backing it up.

## Operator Checklist

- Enable only the required privileged intents in the Discord Developer Portal: Server Members Intent and Message Content Intent.
- Do not enable Presence Intent unless a future feature explicitly needs presence data and this document is updated.
- Keep `bot/config/*.yaml`, `.env` files, `.local_secrets/`, `data/*.db`, backup files, and logs out of git.
- Set `DCGSH_DB_REQUIRE_ENCRYPTION=1` in production after migrating the database.
- Store `DCGSH_DB_KEY` in the host secret manager, or store `DCGSH_DB_KEY_FILE` outside the repo with restricted permissions.
- Use `DCGSH_DB_CREATE_KEY_FILE=1` only for first-run key-file generation, then remove it.
- Do not paste bot tokens, DB keys, full logs, or plaintext database dumps into support channels.
- Test migrations on a copy of the database before replacing production `data/bot.db`.
