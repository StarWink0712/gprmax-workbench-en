# gprMax Workbench

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![NiceGUI 3](https://img.shields.io/badge/NiceGUI-3-5898D4)](https://nicegui.io/)
[![gprMax 4.0.2](https://img.shields.io/badge/gprMax-4.0.2-176B46)](https://github.com/gprMax/gprMax)
[![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Deep Agents](https://img.shields.io/badge/Deep_Agents-1C3C3C)](https://github.com/langchain-ai/deepagents)
[![uv](https://img.shields.io/badge/uv-3C9F8F)](https://docs.astral.sh/uv/)

A local workbench for ground-penetrating radar modeling, simulation, and analysis.

Build 2D and 3D scenes, run [gprMax](https://www.gprmax.com/) simulations, and inspect A-scans and B-scans in your browser. Keep model revisions, parameter sweeps, solver logs, and results together in one workspace.

The workbench runs on your machine and uses gprMax 4.0.2 as its FDTD solver. You can connect APIs from providers such as OpenAI, DeepSeek, or Google Gemini to use LLMs to help design simulations and analyze their results.

![gprMax Workbench showing a buried-pipe model, scene tree, and parameter editor](docs/assets/workbench-preview.png)

## Features

- Build scenes with boxes, spheres, and cylinders. Configure materials, sources, receivers, and the computational grid with unit-aware inputs and 2D/3D previews.
- Check scene parameters and inspect the generated gprMax `.in` file before running a simulation.
- Save model revisions and create parameter sweeps using Cartesian products or paired values.
- Queue local simulations, follow solver logs, cancel runs, and pause multi-trace runs between traces.
- Inspect A-scans and B-scans, apply signal processing, and export CSV data, SVG plots, or experiment archives without changing the raw result files.
- Review AI-proposed changes before applying them, and use tools to inspect experiment status, logs, and waveform data.

## Quick Start

Clone the repository and enter its directory:

```bash
git clone https://github.com/StarWink0712/gprmax-workbench-en.git
cd gprmax-workbench-en
```

Then run the commands for your platform. If you have an installer archive, extract it and run the same commands from the extracted directory.

### macOS

```bash
bash scripts/install.sh
bash scripts/start.sh
```

### Windows x64

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/install.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/start.ps1
```

Open [http://127.0.0.1:8080](http://127.0.0.1:8080) in your browser.

The installer sets up `uv`, Python 3.12, and the dependencies pinned in `uv.lock`, including gprMax. First-time installation requires internet access. The default installation uses the CPU.

If Windows reports a missing MSVC runtime DLL, install the Microsoft Visual C++ 2015-2022 Redistributable (x64), then run the installer again.

## Run Your First Simulation

The workbench opens with a buried metal pipe in wet sand as an example scene.

1. In **Modeling**, inspect the geometry and parameters. Click **Validate** and review the **Validation** panel.
2. Open **Input (.in)** to inspect the generated solver input.
3. Click **Stage Experiment**, name the experiment, and select **Save Experiment**.
4. In **Simulations**, click **Run** and follow the solver log.
5. When the run completes, select **Open in Results** to inspect the waveform and export the data.

For a B-scan, configure multiple traces and source/receiver steps under **Acquisition**. For a parameter study, use the **Parameter Sweep** tab in Modeling.

Each execution attempt records its scene snapshot, compiled input, execution metadata, and solver log alongside the output files. Each staged experiment retains its saved model revision.

## Optional AI Assistant

Add a model connection under **Settings > Model Providers**. The assistant uses an OpenAI-compatible Chat Completions endpoint with streaming and tool-call support. You can connect a hosted provider or a compatible local server such as Ollama, LM Studio, or vLLM.

The assistant can read the current scene, propose parameter changes, prepare experiments, and inspect logs and results through workbench tools. Scene edits appear as proposals for you to review and apply.

API keys are stored in the system keychain, or kept in memory when **Remember key** is disabled. When you use a remote model, chat context and tool outputs are sent to that provider. Web search is optional and disabled by default.

## Local Data

The workbench stores its database, configuration, chat history, and simulation artifacts in `~/.gpr-workbench-en`. You can manage generated artifacts in the web interface.

To use another workspace or port:

```bash
uv run --no-sync gpr-ui --data-dir local-data/my-project --port 8091
```

You can also set `GPR_WORKBENCH_EN_DATA`; `--data-dir` takes precedence. Run only one workbench instance per data directory. When upgrading, install the new version in a separate application directory and reuse your data directory.

## Solver Support

The current compiler supports domain and grid settings, time windows, PML boundaries, isotropic non-dispersive materials, built-in waveforms, box/sphere/cylinder geometry, point dipole sources, receivers, scan steps, and geometry-view output.

The current execution path does not support advanced Python API objects, the upstream `Study` API, subgridding, or MPI/task-farm execution.

CPU execution is installed by default. Optional accelerator dependencies can be added with:

| Platform | Installation |
| --- | --- |
| Apple Silicon / Metal | `bash scripts/install.sh --extra mac-metal` |
| Windows / NVIDIA CUDA | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/install.ps1 --extra win-cuda` |

Select the backend under **Modeling > Solver**. GPU execution also requires compatible hardware and runtime support; CUDA installation may require C++ build tools. Metal uses single precision.

## Command Line

Validate a scene and compile it:

```bash
uv run --no-sync gpr-workbench check examples/buried_pipe.json
uv run --no-sync gpr-workbench compile examples/buried_pipe.json --output outputs/buried_pipe.in
```

Check the environment and run a small three-trace CPU simulation in a separate workspace:

```bash
uv run --no-sync gpr-workbench doctor
uv run --no-sync gpr-workbench smoke --traces 3 --data-dir local-data/self-check
```

## Development

The application uses Python, NiceGUI, and SQLite. A dedicated worker process runs gprMax.

```bash
uv sync --locked --extra dev
uv run --no-sync pytest -q
uv run --no-sync python tools/verify_startup.py
```

For browser-level checks, install Playwright's Chromium and run the UI verification:

```bash
uv run --no-sync playwright install chromium
uv run --no-sync python tools/verify_ui.py
```

The UI check uses temporary workspace data and exercises validation, a real CPU simulation, result exports, and all six pages in both themes. It writes logs and screenshots to `local-data/ui-verification`.

To build an installer ZIP, wheel, source archive, and SHA-256 checksums:

```bash
uv run --no-sync python tools/build_release.py --output dist
```

## Contributing

Bug reports should include the operating system, Python version, steps to reproduce, and a minimal scene when relevant. Include the solver error or log excerpt for simulation failures, and remove credentials and private data before sharing files.

For code changes, keep the change focused, add tests for the affected behavior, and run the test suite before submitting a pull request.

## Acknowledgments

This project builds on [gprMax](https://github.com/gprMax/gprMax) for electromagnetic simulation, [NiceGUI](https://github.com/zauberzeug/nicegui) for the interface, and [Deep Agents](https://github.com/langchain-ai/deepagents) for the optional assistant.

If you publish research using gprMax, please cite the solver authors:

> Warren, C., Giannopoulos, A., and Giannakis, I. (2016). gprMax: Open source software to simulate electromagnetic wave propagation for Ground Penetrating Radar. *Computer Physics Communications*, 209, 163-170. [doi:10.1016/j.cpc.2016.08.020](https://doi.org/10.1016/j.cpc.2016.08.020).
