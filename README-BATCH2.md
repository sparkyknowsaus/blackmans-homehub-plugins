# HomeHub Batch 2 – release candidate 2

Ready for GitHub source publication. Do not install until the pinned store index and host preparation commands are supplied. The user’s live preflight confirmed 944 current and 945 next-day ULP quotes, correct dates and coordinates. The actual plugin and host systemd deployment remain untested on the server.

## Contents
- `plugins/health/`: private, administrator-only health plugin v0.1.0.
- `plugins/fuelwatch/`: shared fuel profiles, RSS prices, persistent SQLite history v0.1.0.
- `plugins/countdowns/manager.html`: Control Centre v0.2.0 (including linked weather source and licence information). Replace HTML only; do not update countdown package or index entry.
- `host/`: host collector and systemd timer. No host configuration has been changed.
- `store-entries.template.json`: append the two entries once the actual source commit SHA is known.
- `verification/`: actual test logs and new test source (tests use the existing Batch 1 fixture source; logs are not production tests).

## Host deployment design (not executable instructions yet)
- Preserve current verified Compose configuration and take a fresh backup. Stage files and verify SHA256.
- Install root-owned `/usr/local/lib/homehub-health/collect.py` mode 0755 and root-owned unit files under `/etc/systemd/system/`. Create `/var/lib/homehub-health` root:root mode 0755; collector atomically replaces `health.json` mode 0644. No network endpoint is exposed.
- Validate systemd units on the real Ubuntu host. Start the collector manually and verify its schema and expected metrics before enabling the timer. The timer runs about every two minutes. Docker is queried only by the host collector; no socket mount, no privilege escalation in FamilienHub.
- Add **one directory** bind mount `/var/lib/homehub-health:/app/homehub-health:ro` to the existing Compose override, retaining all existing mounts. Compare effective Compose configurations, permitting only this exact additional mount, then recreate only FamilienHub when activating the HTML. Preserve the DB container.
- Preserve a copy of the exact collector and unit files under `patches/homehub-health/` so the existing custom-patches archive covers them. The generated snapshot need not be backed up. Fuel configuration and history live under `/app/data/plugins/blackmans_fuelwatch_state/config.sqlite3`; verify their inclusion and SQLite integrity after deployment.
- Append two pinned store entries; do not change existing four entries. Install new plugins independently. Replace manager HTML with staged file and recreate app once. Verify health, cards, both account roles, source feed and backups.
- Rollback: disable new plugins, restore the previous HTML and Compose override, recreate only the app, disable the collector timer, and restore any changed host definitions. Retain databases and original backups. Full restoration only if necessary.

## Limitations / decisions
- FuelWatch ULP feed live access was verified from the target server for today and tomorrow. The parser passed an additional synthetic full-size fixture based on the observed fields; the actual raw feed was not provided. Direct HTTPS to the official feed only; strict RSS parsing, no redirects, wrong dates rejected. Uses product-filtered metropolitan feed (regional coverage is not guaranteed), local radius calculated from coordinates; straight-line not road distance. Other fuel products, early-morning yesterday queries and price completeness remain to be checked on the live installation; quoted prices are not stock guarantees. Restricted station entries excluded. Personal household use only; do not republish source data.
- History: previous seven complete price periods, no predictions or backfill. First comparison appears after seven prior daily snapshots. Tomorrow is shown after publication; cache max 4h; outages yield unavailable, not old price presented as current. Two profiles, independently configurable, with a button to copy weather coordinates. No automatic linkage to vehicle records.
- Host CPU uses a one-second sample each collection; not sustained load. RAM uses MemAvailable. Storage measures filesystem containing /mnt/storage. HomeHub and ntfy service results are monitored; other backup jobs not yet included. Ubuntu updates use cached APT metadata, no package list refresh or installation. Docker image version checking deferred. Counts include intentionally stopped containers, distinguish running containers without health checks. No notifications, automatic repairs or changes to update policy.
- Backend denies non-admin health access, no card for non-admin. Fuel configs editable by admin/partner; authorised other users may view. Full live account and Android tests remain required.
- Local testing uses Python FastAPI fixtures, Chromium and simulated host commands/RSS data; does not validate live Docker/systemd or execution of the live FuelWatch plug-in.

## Weather attribution
Open-Meteo asks for attribution beside displayed data (https://open-meteo.com/en/licence). The existing weather v0.1.2 package is unchanged. The new Control Centre includes accessible direct links to Open-Meteo, CC BY 4.0, BOM and the BOM RSS terms; it retains direct individual warning links. No weather package update is included.

## Publication
Upload only `plugins/health/`, `plugins/fuelwatch/`, `plugins/countdowns/manager.html` (overwrite this one file only), and `host/` to the corresponding repository paths. Leave existing index and all other plugin files unchanged. Supply the resulting commit SHA for pinned deployment commands.
