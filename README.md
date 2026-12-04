# Fuel Price Centre 0.2.0 — deployment candidate

Requires FamilienHub 1.0.1. Updates the existing `blackmans_fuelwatch` plug-in in place and HomeHub Control Centre to 0.2.2. All other plug-ins and the host collector are unchanged.

## Upload
Upload only `plugins/fuelwatch/` and `plugins/countdowns/manager.html` to the existing public repository at the exact paths shown. Keep index.json unchanged until the new commit is verified. Never upload API credentials or private configuration. The included SHA256SUMS covers source files, and verification logs are not needed in GitHub.

## NSW API registration
Register and subscribe to the free Fuel API at https://api.nsw.gov.au/Product/Index/22. In My Account create an app project, select Fuel API and await approval. The NSW key and secret must be entered locally in the existing administrator-only FamilienHub plug-in settings, not the public repository or the household configuration interface. Both settings are optional: WA remains usable without them. The live API contract and credential entry need to be verified before production acceptance.

## Behaviour
- Original WA SQLite path, schema, history keys and 06:00 AWST fuel day preserved. NSW uses a separate provider-specific key and Sydney local date. NSW daily history uses the most recent successful sample of each date, not a guaranteed daily minimum. Tomorrow's prices are available only from WA when published.
- NSW requests use the official read-only API, cached bearer token and persistent one-hour attempt throttle shared by both profiles. Even if each request requires fresh authentication, expected calls are at most about 1,488 in a 31-day month in a single instance, below the published free allowance of 2,500. Other API consumers using the same key also count against the allowance.
- Location lookup uses GeoNames via Open-Meteo and explicit result selection; no live GPS. Coordinate-based provider selection uses approximate coverage bounding boxes; a search may yield no stations. Other states not supported. WA uses metro feed; not all regional areas covered.
- NSW membership restrictions are excluded where the provider flags them, and Costco is excluded by brand/name. Do not assume all restrictions or availability are represented. Confirm at the station.
- Daily history remains in existing persistent SQLite and existing backup. New NSW scope requires seven comparable observed local days. Changing fuel, radius or coordinates creates a distinct scope; returning to the original scope recovers its retained history. No fabricated or interpolated values.
- No new Docker mounts, host timers, additional packages or core application changes. Updated HTML requires existing bind-mount recreation as before.

## Tests and limitations
55 automated backend tests passed (47 previous regression tests and eight new tests); 11 Chromium workflow checks passed via simulated FastAPI fixture; JS syntax and clean wheel build passed. No authenticated live NSW requests or real geocoding lookup have been tested. This is a deployment candidate, not a verified production release. Credential handling and upstream response format must be validated on the actual server. Do not remove existing plug-in or database.
