#!/usr/bin/env python3
"""Capture the README picture of the desk monitor: a clean Chrome profile
opens the Web Console, imports desk_monitor.translated.export.json from the
tab menu (as a reader would), switches the notebook to Preview and saves a
2x PNG of the dashboard.

Needs a QuestDB 10.3 or later seeded with seed.py, Google Chrome, and
Playwright (uv run --with playwright==1.56.0 ...).

  uv run --with playwright==1.56.0 python3 examples/dashboards/desk_monitor/screenshot.py http://host:port OUT.png
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

if len(sys.argv) != 3:
    sys.exit(__doc__)
URL, OUT = sys.argv[1], sys.argv[2]
EXPORT = Path(__file__).resolve().parent / "desk_monitor.translated.export.json"

with sync_playwright() as pw:
    browser = pw.chromium.launch(channel="chrome", headless=True)
    page = browser.new_page(viewport={"width": 1600, "height": 2100}, device_scale_factor=2,
                            color_scheme="light")
    page.goto(URL)
    intro = page.locator("[data-hook=release-intro-overlay]")   # "What's new" on a fresh profile
    try:
        intro.wait_for(timeout=5000)
        page.keyboard.press("Escape")
        intro.wait_for(state="hidden", timeout=5000)
    except Exception:
        pass
    page.get_by_role("button", name="Editor options").click()
    with page.expect_file_chooser() as fc:
        page.get_by_role("menuitem", name="Import tabs").click()
    fc.value.set_files(str(EXPORT))
    page.get_by_role("tab", name="Equities desk monitor").click()
    for name in ("Dismiss warning", "Hide data sources"):
        button = page.get_by_role("button", name=name)
        if button.count():
            button.first.click()
    page.get_by_role("button", name="Preview").click()
    page.wait_for_timeout(8000)   # every cell queries and draws; the gauge and digits animate
    grid = page.locator(".react-grid-layout").first
    grid.screenshot(path=OUT)
    browser.close()
print(OUT)
