# Batch 3 — publication and live acceptance

Release candidate 1, Control Centre 0.3.2. This is not a live-accepted release. No operation below has been run on the home server by the developer.

## 1. Publish only the source files

Upload the contents of `plugins/` into the existing repository, merging with the current directories (do not delete their other files). In particular, only `plugins/countdowns/manager.html` is replaced in the countdowns directory; the countdowns backend remains at 0.3.0. The other changed/new source directories are `weather`, `notes`, `shortcuts`, and `summaries`. Do not upload the regression baseline, tests, verification logs, or deployment helpers. No change to Fuel Price Centre, health, vehicles or bins. Commit, then record the actual 40-character source commit SHA. The supplied `store-entries-template.json` is a template only: replace its placeholder SHA with the source commit, replace only the existing weather entry, and append the three new entries; do not replace the whole index or change other pins. Store publication happens in a separate commit. Never upload credentials.

## 2. Finish Batch 2 and stage the page before installing

Confirm automatic NSW collection on v0.2.1 and both fuel cards working; finish the consolidated Batch 2 backup. Then, from SSH, run the following with the actual source commit pasted in the first line. This downloads and verifies the page before invoking the existing backup service. The backup briefly interrupts FamilienHub. It does not modify plugins or the existing manager page.

```bash
(
set -euo pipefail
COMMIT='REPLACE_WITH_SOURCE_COMMIT_SHA'
[[ "$COMMIT" =~ ^[a-f0-9]{40}$ ]]
BASE=/mnt/storage/familienhub
STAGE="$BASE/countdowns/batch3-$COMMIT"
C=familienhub-familienhub-1
EXPECTED=b08390372be8ef97f369f2d34e652ec1e0636ba7760cbe651d2df0c27f752b3a
cd "$BASE"
docker compose config --quiet
test "$(docker inspect --format '{{.State.Health.Status}}' "$C")" = healthy
sudo install -d -m700 "$STAGE"
sudo curl --fail --silent --show-error --location --max-time 60 "https://raw.githubusercontent.com/sparkyknowsaus/blackmans-homehub-plugins/$COMMIT/plugins/countdowns/manager.html" -o "$STAGE/manager-new.html"
printf '%s  %s\n' "$EXPECTED" "$STAGE/manager-new.html" | sudo sha256sum -c -
if ! sudo test -f "$STAGE/manager-original.html"; then sudo cp -a countdowns/manager.html "$STAGE/manager-original.html"; fi
sudo timeout 300s systemctl start familienhub-backup.service
test "$(systemctl show familienhub-backup.service -p Result --value)" = success
LATEST=$(sudo find "$BASE/backups" -mindepth 1 -maxdepth 1 -type d -name 'auto-*' | sort | tail -n1)
test -n "$LATEST"
sudo sh -c 'cd "$1" && sha256sum -c SHA256SUMS' sh "$LATEST"
printf '%s\n' "$LATEST" | sudo tee "$STAGE/pre-update-backup.txt" >/dev/null
for i in $(seq 1 36); do H=$(docker inspect --format '{{.State.Health.Status}}' "$C"); [ "$H" = healthy ] && break; sleep 5; done
test "$H" = healthy
# Capture existing fuel history identifiers only, not credentials or prices.
docker exec "$C" python -c 'import sqlite3,json; from pathlib import Path; p=Path("/app/data/plugins/blackmans_fuelwatch_state/config.sqlite3"); db=sqlite3.connect(p.as_uri()+"?mode=ro",uri=True); assert db.execute("PRAGMA integrity_check").fetchall()==[("ok",)]; print(json.dumps(db.execute("SELECT scope,day FROM quotes").fetchall()))' | sudo tee "$STAGE/fuel-before.json" >/dev/null
echo "PASS: Batch 3 staged; pre-update backup $LATEST"
)
```

## 3. Store installation

Refresh the custom store in Administration. Update Australian Weather Centre to 0.1.3 in place; install Household Notes, Application Shortcuts and Household Service Summaries at 0.1.0. Do not uninstall the weather plug-in. Do not update any unrelated plug-in. Set the optional notes and shortcuts manager URL to `https://family.blackyhomeserver.com/countdowns.html`. Paperless uses existing personal accounts; Seerr reuses its existing internal URL/key. Configure the optional Plex internal URL, token and 1–4 selected library IDs only in Administration, when verified; optional public HTTPS browser addresses may also be supplied. Plex is intentionally inactive until configured. No secret in terminal output, chat, GitHub, or shortcut URLs. If store installation fails, stop before replacing the manager HTML.

## 4. Activate the page once all four plug-ins are installed

Use the same source commit in this snippet. It checks the staged checksum, checks installed package metadata, atomically replaces the bind-mounted file and recreates only FamilienHub (brief interruption, no dependencies). No Docker Compose edits or image pulls. The earlier verified page and full backup are retained.

```bash
(
set -euo pipefail
COMMIT='REPLACE_WITH_SOURCE_COMMIT_SHA'
[[ "$COMMIT" =~ ^[a-f0-9]{40}$ ]]
BASE=/mnt/storage/familienhub
STAGE="$BASE/countdowns/batch3-$COMMIT"
C=familienhub-familienhub-1
EXPECTED=b08390372be8ef97f369f2d34e652ec1e0636ba7760cbe651d2df0c27f752b3a
cd "$BASE"
sudo test -s "$STAGE/pre-update-backup.txt"
sudo test -s "$STAGE/manager-original.html"
printf '%s  %s\n' "$EXPECTED" "$STAGE/manager-new.html" | sudo sha256sum -c -
docker exec -i "$C" python - <<'PY'
from pathlib import Path
root=Path('/app/data/plugins/site')
for p,v in {'weather':'0.1.3','notes':'0.1.0','shortcuts':'0.1.0','summaries':'0.1.0','fuelwatch':'0.2.1','countdowns':'0.3.0','vehicles':'0.1.0','bins':'0.1.0','health':'0.1.1'}.items():
    assert (root/f'blackmans_{p}'/f'fh_plugin_blackmans_{p}-{v}.dist-info').is_dir(), f'Expected version missing: {p} {v}'
    print('PASS:',p,v)
PY
docker compose config --quiet
sudo install -m644 "$STAGE/manager-new.html" "$BASE/countdowns/manager.html.next"
sudo mv -f "$BASE/countdowns/manager.html.next" "$BASE/countdowns/manager.html"
timeout 180s docker compose up -d --no-deps --force-recreate familienhub
for i in $(seq 1 36); do H=$(docker inspect --format '{{.State.Health.Status}}' "$C"); echo "Health: $H"; [ "$H" = healthy ] && break; sleep 5; done
test "$H" = healthy
test "$(docker exec "$C" sha256sum /app/public/countdowns.html | awk '{print $1}')" = "$EXPECTED"
curl --fail --silent --show-error --max-time 20 -o /dev/null -w 'External Control Centre HTTP %{http_code}\n' https://family.blackyhomeserver.com/countdowns.html
systemctl is-active homehub-health.timer
sudo cat "$STAGE/fuel-before.json" | docker exec -i "$C" python -c '
import sys,json,sqlite3
from pathlib import Path
before={tuple(x) for x in json.load(sys.stdin)}
p=Path("/app/data/plugins/blackmans_fuelwatch_state/config.sqlite3")
with sqlite3.connect(p.as_uri()+"?mode=ro",uri=True) as db:
    assert db.execute("PRAGMA integrity_check").fetchall()==[("ok",)]
    after=set(db.execute("SELECT scope,day FROM quotes").fetchall())
    print("Original fuel snapshots retained:",len(before & after),"/",len(before))
    if not before<=after: print("WARN: Previous snapshots absent; investigate retention or unexpected data loss before acceptance")
'
docker logs --since 5m "$C" 2>&1 | grep -Ei 'Installiertes Plugin geladen: blackmans_|Plugins aktiv' || true
echo 'PASS: Control Centre mounted and server healthy'
)
```

## 5. Live acceptance (before final backup)

Hard-refresh Control Centre. Check the existing Rockingham location and toggles are intact. Test postcode 6168 and suburb search, without changing the saved location unless desired. Test an interstate result is excluded. Forecast/UV should update after the normal scheduled refresh; stale data from a former location must not be displayed as the new location. Check the WA warning link goes to the displayed warning if present, otherwise the official warnings page. All warnings are statewide. For previously unmapped locations, the BOM forecast link is the general location page, not a fabricated local URL.

- Notes: create a harmless note, pin it, confirm shared partner visibility and edit permissions; delete the test note if desired.
- Shortcuts: add a known HTTPS application URL without credentials/query/fragment, pin it, verify link navigation and the optional Control Centre shortcut.
- Paperless: compare counts for each personal account with Paperless; verify no other user's document counts or titles leak. Compare recent/inbox filters against installed version. A missing account is unavailable, not zero.
- Seerr: compare pending, processing, available counts with the admin UI. No requests/downloads/notifications should be created.
- Plex: verify internal reachability and selected library IDs with a least-privileged token. Check the recent items match selected libraries. Confirm partner/non-admin cannot see server-wide Plex/Seerr summaries. If Plex isn't configured yet, leave it outstanding rather than marking accepted.
- Confirm original countdowns, bins, vehicles, server health, WA/NSW fuel cards and seven-day history remain functional. Check existing histories within the retention window have not disappeared. Native pages, full attribution/link compliance, off-device restore testing and deferred financial/Immich work remain separate.

## 6. Final backup and integrity checks

After the live checks above, run the following read-only integrity checks and existing backup procedure. No secrets are printed. The countdowns database uses `selections.sqlite3`; all other persistent plug-ins use `config.sqlite3`. A missing database means the relevant plug-in must be opened/configured and investigated, not silently marked healthy.

```bash
(
set -euo pipefail
C=familienhub-familienhub-1
docker exec -i "$C" python - <<'PY'
import sqlite3
from pathlib import Path
root=Path('/app/data/plugins')
for name in ('countdowns','weather','vehicles','bins','fuelwatch','notes','shortcuts'):
    p=root/f'blackmans_{name}_state'/('selections.sqlite3' if name=='countdowns' else 'config.sqlite3')
    assert p.is_file(),f'Missing database: {name}'
    with sqlite3.connect(p.as_uri()+'?mode=ro',uri=True) as db:
        assert db.execute('PRAGMA integrity_check').fetchall()==[('ok',)],f'Integrity failed: {name}'
    print('PASS:',name,'SQLite integrity')
PY
sudo timeout 300s systemctl start familienhub-backup.service
test "$(systemctl show familienhub-backup.service -p Result --value)" = success
LATEST=$(sudo find /mnt/storage/familienhub/backups -mindepth 1 -maxdepth 1 -type d -name 'auto-*' | sort | tail -n1)
test -n "$LATEST"
sudo sh -c 'cd "$1" && sha256sum -c SHA256SUMS' sh "$LATEST"
for i in $(seq 1 36); do H=$(docker inspect --format '{{.State.Health.Status}}' "$C"); [ "$H" = healthy ] && break; sleep 5; done
test "$H" = healthy
systemctl is-active familienhub-backup.timer homehub-health.timer
echo "PASS: Final backup $LATEST"
)
```

Backup checksums are not a restoration test. If the new page causes issues, stop and consult the retained pre-update manager and backup path; restoring the old page requires another controlled app recreation. Do not blindly restore a whole database over newer household changes. Never uninstall a persistent plug-in as a rollback shortcut.
