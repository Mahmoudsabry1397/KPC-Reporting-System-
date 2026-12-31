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


## Follow-up revision — 31 Dec 2026

- Reworked the cover to follow the supplied Weatherford / Khalda / ForeSite visual reference, with a branded header, ForeSite identity, three report-section ribbons, reporting period and prepared-by panel.
- Replaced ESP downtime classification with the requested hierarchy: use available motor current / frequency first; classify zero electrical readings as stopped and non-zero operating readings as running. Where electrical telemetry is unavailable for an interval, use vibration as a fallback with 0.07 as the running threshold.
- Added explicit evidence masks so intervals without usable power or vibration evidence remain unknown rather than being counted as uptime. Uptime, confirmed downtime and unknown hours are allocated separately.
- Added full-history chat archive ingestion alongside multiple weekly chat exports. Overlapping messages are deduplicated. Historical messages can support event-context review; only weekly messages feed current-week observations / recommendations.
- Added Streamlit upload controls for one historical chat archive and multiple weekly chat exports. The archive is retained in the separate team-storage repository when GitHub team storage is configured; without that storage, upload the archive again in later sessions.
- Reworked ESP production history into an oil / liquid rate and water-cut trend chart with one narrative assessment rather than a test-history table.
- Added one-page lift-group summaries for ESP, RRL and NF before the individual well pages.
- Removed the ESP analysis age warning and the stale-analysis exception from the report.
- Updated data-quality checks to flag sensor values that are zero / not updating during confirmed running intervals, unavailable surface pressure parameters, and unavailable or stale power telemetry during running intervals.

Validation performed: Python syntax compilation passed; synthetic ESP vibration-fallback and electrical-primary cases each detected a 10-minute stopped interval correctly; cover image, production-history trend and sample Word report rendered successfully. Actual weekly exports and chat archives are still required to validate well-by-well results before operational use.

## Daily Summary downtime integration — 31 Dec 2026

- Added optional structured Daily Surveillance Summary workbook ingestion (`DAILY__*.xlsx`).
- Merges adjacent / overlapping stopped windows by well into continuous downtime events.
- Preserves daily-report From / To boundaries; does not infer unreported stop or restart timestamps.
- Reads explicit reconciliation flags from `Weekly overview check`; flagged wells are not silently overridden and are shown in the Word report and Excel check file.
- Adds `Daily Summary events` and `Daily Summary conflicts` tabs to the generated check workbook.
- Missing telemetry remains a data-quality issue, not downtime evidence.

## Downtime reconciliation fix (31-Dec-2026)
- Fixed a well-level precedence bug: an OCR Shutdown Events row no longer removes all daily stopped-status evidence for that well across the entire week. It supersedes the fallback only in the overlapping 6AM-to-6AM daily window.
- Added a guarded fleet-count inference: when Total Wells Tracked equals the supplied well master count and Running + Stopped + Miscommunication reconciles exactly, wells absent from the stopped and miscommunication lists in every daily window are treated as running. This prevents short ForeSite zero/stale-signal artefacts from assigning downtime to wells reported as running throughout the week.
- Added regression coverage for both cases.
