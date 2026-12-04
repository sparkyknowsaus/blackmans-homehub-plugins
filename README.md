# Fuel Price Centre v0.2.1

Small compatibility hotfix for FamilienHub 1.0.1. Upload the `plugins/fuelwatch` directory into the existing GitHub repository, replacing the corresponding files. Update the existing store entry to version 0.2.1 and the new source commit, then update in place through the FamilienHub Store. Back up first. Do not uninstall.

The NSW adapter now supplies the exact explicit User-Agent (`HomeHub-FuelPriceCentre/0.2.0`) that succeeded in the live diagnostic, for both OAuth and price retrieval. The agent identifier is deliberately unchanged from the successful live test. No credential, database schema, refresh scheduling, WA provider, or Control Centre changes. Existing hourly request cooldown remains in effect after updating.

56 simulated backend tests passed, including a new HTTP request contract test covering both endpoints and token reuse. Python wheel built successfully. Live scheduled collection after installation is not yet verified. No real API credentials included.
