from uuid import uuid4

import pytest

from conftest import wait_for


async def test_journal_filters_event_details_error_recovery_and_logs(live_client):
    pw = pytest.importorskip("playwright.async_api")
    journal = live_client.app.state.supervisor.journal
    bus = live_client.app.state.bus
    operation = uuid4()
    journal.record("deploy.downloading", operation, variant="rnnt")
    journal.record("download.failed", operation, variant="rnnt", kind="network", attempts=3)
    async with pw.async_playwright() as driver:
        browser = await driver.chromium.launch(channel="chrome")
        try:
            page = await browser.new_page(viewport={"width": 390, "height": 844}, reduced_motion="reduce")
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.route("**/api/journal", lambda route: route.fulfill(status=503), times=1)
            await page.goto(str(live_client.base_url) + "/#journal")
            await pw.expect(page.locator("#journal-note")).to_contain_text("Could not load events")
            await page.get_by_role("button", name="Refresh", exact=True).click()
            await pw.expect(page.locator("#journal-events summary")).to_have_count(2)
            await pw.expect(page.locator('#journal-category option[value="compare"]')).to_have_count(0)
            await page.get_by_label("Level", exact=True).select_option("error")
            event = page.locator("#journal-events summary")
            await pw.expect(event).to_have_count(1)
            await event.press("Space")
            await pw.expect(page.get_by_text(operation.hex, exact=True)).to_be_visible()
            await page.get_by_label("Category", exact=True).select_option("engine")
            await pw.expect(page.locator("#journal-note")).to_contain_text("No events")
            await page.get_by_role("button", name="Clear filters").click()
            await pw.expect(page.locator("#journal-events summary")).to_have_count(2)
            await page.get_by_role("button", name="Technical logs").click()
            await wait_for(lambda: bus.subscriber_count > 0)
            bus.publish({"type": "log", "line": "Engine diagnostic test"})
            await pw.expect(page.locator("#logs")).to_have_text("Engine diagnostic test")
            await pw.expect(page.get_by_role("button", name="Technical logs")).to_have_attribute("aria-pressed", "true")
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors
        finally:
            await browser.close()


async def test_full_journal_mounts_only_expanded_event_details(live_client):
    pw = pytest.importorskip("playwright.async_api")
    journal = live_client.app.state.supervisor.journal
    operations = [uuid4() for _ in range(200)]
    for operation in operations:
        journal.record("deploy.downloading", operation, variant="rnnt")
    async with pw.async_playwright() as driver:
        browser = await driver.chromium.launch(channel="chrome")
        try:
            page = await browser.new_page(viewport={"width": 390, "height": 844})
            await page.goto(str(live_client.base_url) + "/#journal")
            events = page.locator("#journal-events summary")
            details = page.locator(".journal-entry-details")
            await pw.expect(events).to_have_count(50)
            await pw.expect(page.locator("#journal-note")).to_contain_text("200")
            await pw.expect(details).to_have_count(0)
            picker = page.get_by_role("combobox", name="Journal pages")
            await picker.select_option(label="Events 151-200")
            await events.last.press("Enter")
            await pw.expect(details).to_have_count(1)
            await pw.expect(details).to_contain_text(operations[0].hex)
            await events.last.press("Space")
            await pw.expect(details).to_have_count(0)
            await page.get_by_label("Level", exact=True).select_option("error")
            await pw.expect(events).to_have_count(0)
            await page.get_by_role("button", name="Clear filters").click()
            await pw.expect(events).to_have_count(50)
            await pw.expect(picker).to_have_value("0")
            await pw.expect(details).to_have_count(0)
        finally:
            await browser.close()
