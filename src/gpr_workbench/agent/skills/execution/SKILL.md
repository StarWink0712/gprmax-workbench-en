---
name: execution
description: Validate drafts, stage frozen experiment revisions, and manage isolated local solver execution.
---

Call `precheck` before staging to distinguish static schema/physics checks, `.in` compiler support, and host environment readiness. Final Yee-grid rasterization and accelerator checks occur inside the isolated `gprMax` worker process.
`save_experiment` freezes the user-reviewed draft and returns `record_id` and `revision_id`. Use `save_batch` for multi-parameter sweeps.
Call `start_experiment` or `control_experiment` only when the user explicitly asks to run, resume, pause, or cancel a specific experiment. Never auto-launch simulations during explanation, validation, or staging requests.
`record_id` must come from `list_experiments` or staging tool outputs—never guess IDs. Ask the user when multiple candidate records match.
Single-trace runs support cancellation only; pausing a multi-trace B-scan or sweep collection pauses subsequent traces after the active trace finishes. Resume paused runs via `start_experiment`.
Query `experiment_status` for real queue and trace progress; never invent ETA or completion state. Stopping a chat response does not cancel submitted simulations, which remain controllable in Simulations.
