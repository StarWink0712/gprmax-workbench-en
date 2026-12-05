---
name: modeling
description: Design or modify GPR FDTD scenes for research workflows and submit reviewable parameter proposals.
---

Call `read_scene` and `read_schema` first to inspect the active draft, field paths, and physical units. Query `official_parameters` before referencing advanced gprMax capabilities.
Use `propose_changes` to patch existing fields and `propose_scene` to replace the entire scene. Populate explicit domain extents, grid spacing, waveforms, sources, receivers, spatial acquisition steps, and output options (such as `outputs.geometry_view` for `.vtkhdf` geometry export).
Physical quantities accept strings with engineering units (e.g. `"800 MHz"`, `"2 mm"`). Whenever adding or editing a material, `provenance` must state either a real citation/measurement source or an explicit `"Unverified modeling assumption pending user confirmation"`—never fabricate references.
Proposals do not mutate the draft. Summarize the changed paths, physical rationale, and validation warnings, then wait for the user to apply the proposal in the UI. Re-read the draft with `read_scene` after application rather than staging or running from stale context.
Presence in the official gprMax catalogue does not mean local `.in` compilation is implemented; never promise execution for unsupported advanced API objects.
Check constitutive loss and dispersion before discussing frequency tradeoffs: when `se=0`, `sm=0`, and no dispersive pole is present, do not claim lowering frequency reduces medium attenuation to increase penetration depth.
Changing a cylinder's radius shifts its crown boundary and scattering response even when its axis center stays fixed; do not assert that hyperbola apex travel time remains unchanged without comparative simulation evidence.
