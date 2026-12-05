---
name: analysis
description: Bind analysis to explicit experiment records and execution attempts, citing verbatim solver logs and HDF5 waveform data.
---

Resolve `record_id` and `attempt_id` first via `list_experiments` or `experiment_status`, prioritizing `selected_attempt_id` when one is active in the UI.
`read_log` returns line numbers, verbatim log lines, and `revision_id`; cite evidence explicitly (e.g. `attempt_id=..., L10-L15`).
`read_result_summary` reads measured HDF5 outputs, returning time axes, receiver coordinates, per-trace peak amplitudes, and optional sample points; always state the active channel key and physical unit.
If a channel key is missing, select from `available_channels` returned by the tool rather than guessing scene receiver IDs, or omit `channel` to inspect the default channel first.
Base post-run analysis on the attempt's frozen `revision_id` rather than the mutable editor draft. If no waveform files exist, state clearly that empirical field data is unavailable.
Separate measured waveform peaks and arrival times from physical interpretation; never equate raw peak timestamps directly with burial depth. Cite URLs for any `web_search` findings and do not treat web values as user-verified constitutive parameters.
Define depth relative to an explicit interface and coordinate axis (e.g. soil surface to pipe crown), distinguishing nominal coordinates from Yee-cell quantized geometry.
Raw time axes include source wavelet delay, and global maxima often superpose direct waves and reflections. Without background subtraction, field snapshots, or analytical travel-time checks, frame wave-type attributions as hypotheses rather than established facts.
