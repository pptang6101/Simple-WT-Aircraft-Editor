"""Capture the default blank UI for documentation; no game assets are shown."""
from pathlib import Path
from playwright.sync_api import sync_playwright
out = Path(__file__).resolve().parents[1] / "docs" / "screenshot_blank.png"
out.parent.mkdir(exist_ok=True)
with sync_playwright() as p:
    b = p.chromium.launch(headless=True, executable_path=r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                          args=["--use-angle=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"])
    pg = b.new_page(viewport={"width": 1440, "height": 980})
    pg.goto("http://127.0.0.1:8765/", wait_until="networkidle", timeout=60000)
    pg.wait_for_timeout(800)
    assert pg.locator("#markerCount").inner_text() == "0"
    assert pg.locator(".mrow").count() == 0
    assert pg.locator("#flightForm .param").count() == 0
    pg.screenshot(path=str(out), full_page=True)
    print(out, out.stat().st_size)
    b.close()
