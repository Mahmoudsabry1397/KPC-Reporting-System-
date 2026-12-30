# KPC Reporting System – Modification Notes

## Implemented
- Refreshed the Word report cover layout while retaining the existing Weatherford, Khalda, and ForeSite assets.
- Added a dedicated data-quality / parameter-availability table for missing power tags, missing surface pressure tags, and continuously zero-valued sensor channels.
- Changed ESP downtime detection so a zero on one electrical channel does not override a positive reading on another available electrical channel.
- Removed secondary ESP sensor-only evidence as a basis for confirming downtime when usable motor current / frequency evidence is unavailable.
- Added bounded forward-fill for change-based ForeSite channels; stale values are no longer carried indefinitely and values are not backfilled before the first observation.
- Changed no-evidence runtime status to Unknown rather than treating the entire reporting window as uptime.
- Added up to four latest ESP well tests with test-to-test production comparisons and generated engineering remarks.
- Removed Head Tuning Factor, Max Hz, ESP Analysis Date, and the ESP Design vs. This Week table from the ESP page.
- Updated report wording to avoid mentioning chat/source extraction and relabelled event comments as engineering comments.

## Validation performed
- Python syntax compilation passed for all project Python files.
- Smoke-tested the ESP stop detection against a simulated running → stopped → running sequence.
- Smoke-tested that missing electrical tags do not create a confirmed ESP shutdown.
- Smoke-tested four-test history selection and test-to-test delta remarks.
- Generated a sample Word report successfully to verify the revised report layout.

## Important operational limitation
The downtime logic has been made more conservative to avoid false shutdowns from missing or conflicting signals. Final validation of downtime hours, event timestamps, and channel mapping still requires representative weekly ForeSite exports and the corresponding well-test / event records. Missing telemetry is reported as unknown / data availability issue, not as confirmed downtime.
