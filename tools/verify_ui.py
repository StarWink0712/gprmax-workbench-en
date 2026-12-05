"""Verify the UI against a real local solver using disposable workspace data."""

import argparse
import json
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import psutil
from playwright.sync_api import expect, sync_playwright


def check_ui_language(page):
    text = page.locator("body").inner_text()
    assert not re.search(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]", text), text


def navigate(page, name):
    page.locator(".sidebar").get_by_role("button", name=name, exact=True).click()
    expect(page.locator(".topbar-page-title")).to_have_text(name)


def download(page, target, path):
    with page.expect_download() as pending:
        target.click()
    pending.value.save_as(path)
    assert path.stat().st_size > 0


def walkthrough(page, output):
    expect(page.locator("html")).to_have_attribute("lang", "en-US")
    page.locator(".js-plotly-plot").first.wait_for()
    check_ui_language(page)
    page.get_by_role("button", name="Domain & Grid", exact=True).click()
    time_window = page.get_by_role("textbox", name="Time Window (#time_window)", exact=True)
    time_window.fill("-2")
    page.get_by_role("button", name="Validate", exact=True).click()
    expect(page.locator(".left-diagnostics")).to_contain_text("Input should be greater than 0")
    check_ui_language(page)
    time_window.fill("2")
    page.get_by_role("button", name="Validate", exact=True).click()
    expect(page.locator(".left-diagnostics")).to_contain_text("Validation passed")
    page.locator(".left-diagnostics").get_by_role("button", name="Input (.in)", exact=True).click()
    expect(page.locator(".left-input-preview")).to_contain_text("#title: Buried Metal Pipe in Wet Sand")
    download(page, page.get_by_role("button", name="Download .in", exact=True), output / "model.in")
    assert "#time_window: 2e-09" in (output / "model.in").read_text("utf-8")

    page.get_by_role("button", name="Stage Experiment", exact=True).click()
    check_ui_language(page)
    page.get_by_role("button", name="Save Experiment", exact=True).click()
    expect(page.locator(".topbar-page-title")).to_have_text("Simulations")
    page.get_by_role("button", name="Run", exact=True).click()
    expect(page.locator(".history-row .status-badge").first).to_have_text("Completed", timeout=90000)
    check_ui_language(page)
    download(page, page.get_by_role("button", name="Download full solver.log", exact=True), output / "solver.log")
    assert "WORKBENCH_CASE_DONE 1/1" in (output / "solver.log").read_text("utf-8")
    page.get_by_role("button", name="Manage output files", exact=True).click()
    expect(page.get_by_text("Single-trace output (.h5)", exact=True)).to_be_visible()
    check_ui_language(page)
    page.get_by_role("button", name="Close output files", exact=True).click()
    page.get_by_role("button", name="Open in Results", exact=True).click()
    expect(page.get_by_text("Raw HDF5", exact=True)).to_be_visible()
    check_ui_language(page)
    page.get_by_role("button", name="Export", exact=True).click()
    download(page, page.locator(".wb-menu").get_by_text("Raw CSV (.csv)", exact=True), output / "raw.csv")
    page.get_by_role("button", name="Export", exact=True).click()
    download(page, page.locator(".wb-menu").get_by_text("Experiment Archive (.zip)", exact=True), output / "experiment.zip")
    with zipfile.ZipFile(output / "experiment.zip") as archive:
        manifest_name = next(name for name in archive.namelist() if name.endswith("manifest.json"))
        assert json.loads(archive.read(manifest_name))["engine_verified"] is True

    navigate(page, "Settings")
    page.get_by_role("button", name="Add Model", exact=True).click()
    expect(page.get_by_text("Add Model Connection", exact=True)).to_be_visible()
    check_ui_language(page)
    page.get_by_role("button", name="Cancel", exact=True).click()
    for name in ("Web Search", "Agent & Skills", "Preferences", "Model Providers"):
        page.get_by_role("tab", name=name, exact=False).click()
        check_ui_language(page)

    for theme in ("Light", "Dark"):
        page.get_by_role("button", name=f"{theme} mode", exact=True).click()
        expect(page.locator(".app-layout")).to_have_class(f"app-layout theme-{theme.lower()}")
        for name in ("Modeling", "Simulations", "Results", "Assistant", "Resources", "Settings"):
            navigate(page, name)
            check_ui_language(page)
            page.screenshot(path=output / f"{theme.lower()}-{name.lower()}.png", full_page=True)
    page.reload()
    expect(page.locator(".app-layout")).to_have_class("app-layout theme-dark")
    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role("button", name="Domain & Grid", exact=True).click()
    time_window = page.get_by_role("textbox", name="Time Window (#time_window)", exact=True)
    time_window.fill("2")
    expect(time_window).to_be_in_viewport()
    page.get_by_role("button", name="Validate", exact=True).click()
    expect(page.locator(".left-diagnostics")).to_contain_text("Validation passed")
    stage = page.get_by_role("button", name="Stage Experiment", exact=True)
    stage.scroll_into_view_if_needed()
    expect(stage).to_be_in_viewport()
    check_ui_language(page)
    page.screenshot(path=output / "mobile-modeling.png", full_page=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("local-data/ui-verification"))
    parser.add_argument("--browser-channel", help="Use 'chrome' for a locally installed Google Chrome")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    project = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="gpr-ui-") as temporary:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        with (output / "server.log").open("w", encoding="utf-8") as log:
            process = subprocess.Popen(
                [sys.executable, "-m", "gpr_workbench.ui.app", "--port", str(port),
                 "--data-dir", str(Path(temporary) / "data")],
                cwd=project, stdout=log, stderr=subprocess.STDOUT,
            )
            try:
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError(f"UI exited; see {output / 'server.log'}")
                    try:
                        with urllib.request.urlopen(url + "/health", timeout=2) as response:
                            if response.status == 200:
                                break
                    except (urllib.error.URLError, TimeoutError):
                        pass
                    time.sleep(.25)
                else:
                    raise RuntimeError("UI startup timed out")
                errors = []
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(channel=args.browser_channel)
                    page = browser.new_page(viewport={"width": 1440, "height": 900})
                    page.set_default_timeout(15000)
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    try:
                        page.goto(url, wait_until="networkidle")
                        walkthrough(page, output)
                        assert not errors, errors
                    except Exception:
                        page.screenshot(path=output / "failure.png", full_page=True)
                        raise
                    finally:
                        browser.close()
                summary = {"status": "passed", "engine_solve_verified": True,
                           "pages": 6, "themes": 2, "page_errors": errors,
                           "evidence": str(output)}
                (output / "verification.json").write_text(json.dumps(summary, indent=2) + "\n", "utf-8")
                print(json.dumps(summary))
            finally:
                try:
                    parent = psutil.Process(process.pid)
                    children = parent.children(recursive=True)
                    for child in reversed(children):
                        child.terminate()
                    parent.terminate()
                    _, alive = psutil.wait_procs([*children, parent], timeout=10)
                    for child in alive:
                        child.kill()
                except psutil.NoSuchProcess:
                    pass
                process.wait(timeout=10)


if __name__ == "__main__":
    main()
