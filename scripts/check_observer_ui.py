"""Optional browser smoke test. Requires Playwright and installed Edge.
Run from the checkout with python scripts/check_observer_ui.py.
"""
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import live_server


def check(page, url):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.set_default_timeout(9000)
    page.goto(url)
    page.click("#archiveStart")
    page.wait_for_selector("#atlasDialog[open]")
    page.keyboard.press("Escape")
    page.click("#continueBtn")
    page.wait_for_function("gameLoaded && STATE?.paused && realmLabels.length")
    assert page.locator("#primaryRail button:visible").count() == 6
    page.click("[data-index=options]")
    page.select_option("#stageScale", "115")
    page.keyboard.press("Escape")
    assert page.evaluate("!pauseOpen")
    for index, option, panel in (
        ("foreign", "#relationsAtlas", "#atlasDialog"),
        ("civil", "[data-watch]", "#nationalBrief"),
        ("civil", "[data-deck=tech]", "#techModal"),
        ("civil", "[data-deck=city]", "#cityModal"),
    ):
        page.click(f"[data-index={index}]")
        page.locator(option).first.click()
        page.wait_for_selector(panel)
        page.keyboard.press("Escape")
        page.wait_for_selector(panel, state="hidden")
    page.click("[data-deck=chronicle]")
    page.wait_for_selector(".chronicle-record[open] .vignette")
    page.keyboard.press("Escape")
    page.click("#fitRealms")
    page.click("[data-deck=situations]")
    for selector in ('[data-sit-section="library"]', '[data-sit-category]', '[data-sit-preset]'):
        page.locator(selector).first.click()
    page.click("#situationCreateForm button[type=submit]")
    page.wait_for_selector("[data-sit-id]")
    month = page.evaluate("STATE.day")
    page.click("#stepBtn")
    page.wait_for_function("month => STATE.day > month", arg=month)
    page.wait_for_selector(".responseLine")
    page.set_viewport_size({"width": 390, "height": 844})
    page.click("[data-sit-id]")
    page.wait_for_selector(".situation-country-response")
    for size in ("peek", "full", "half"):
        page.click(f"[data-size={size}]")
        assert page.get_attribute("#situationDetail", "data-size") == size
    page.keyboard.press("Escape")
    page.click("[data-deck=world]")
    page.wait_for_function("realmOverview && realmLabels.length === Object.keys(STATE.countries).length")
    assert page.evaluate("STATE.paused && !STATE.player_country")
    assert not errors, errors


if __name__ == "__main__":
    with TemporaryDirectory(prefix="eos-stage-") as tmp:
        live_server.SAVE_DIR = Path(tmp) / "saves"
        session = live_server.LiveSession(paused=True, load_path=ROOT / "examples/civil_networks/save.json")
        live_server.Handler.session = session
        with ThreadingHTTPServer(("127.0.0.1", 0), live_server.Handler) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                session.simulation.step_months(3)
                session.save_current("观战测试")
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(channel="msedge", headless=True)
                    check(browser.new_page(viewport={"width": 1366, "height": 768}),
                          f"http://127.0.0.1:{server.server_port}/")
                    browser.close()
            finally:
                server.shutdown()
                session.stop()
