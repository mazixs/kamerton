import asyncio
import os
import re
from pathlib import Path

import pytest

from conftest import wait_for, wav_bytes
from console.state import EngineConfig


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
async def test_dictation_stages_and_local_paged_history(live_client, engine):
    pw = pytest.importorskip("playwright.async_api")
    await live_client.app.state.supervisor.deploy(EngineConfig())
    bus = live_client.app.state.bus

    async with pw.async_playwright() as driver:
        launcher = getattr(driver, engine)
        if engine == "webkit" and not Path(launcher.executable_path).is_file():
            pytest.skip("Для проверки истории нужен Playwright WebKit")
        browser = await launcher.launch(**({"channel": "chrome"} if engine == "chromium" else {}))
        try:
            page = await browser.new_page(**(driver.devices["iPhone 15"] if engine == "webkit" else {
                "viewport": {"width": 1366, "height": 768},
            }))
            await page.goto(str(live_client.base_url) + "/#dict")
            await wait_for(lambda: bus.subscriber_count > 0)
            await page.locator("#file-mode").click()
            progress, history = page.locator("#audio-progress"), page.locator("#history-entries")
            started = asyncio.Event()
            finish = asyncio.Event()
            progress_id = ""
            sent = 0

            async def transcribe(route):
                nonlocal sent, progress_id
                sent += 1
                payload = {"text": f"Transcript number {sent}", "elapsed": 0.13, "audio_seconds": 1}
                if sent == 6:
                    match = re.search(rb'name="progress_id"\r\n\r\n([0-9a-f-]{36})', route.request.post_data_buffer)
                    assert match, "The browser did not attach an event correlation ID"
                    progress_id = match.group(1).decode()
                    started.set()
                    await finish.wait()
                    payload.update(
                        cached=True, diarizer="pyannote-titanet",
                        metadata={"model": {"id": "parakeet_tdt_06b", "title": "Parakeet TDT 0.6B"}, "settings": {
                            "diarization": True, "parakeet_max_segment": 25, "secret": "should-not-be-saved",
                        }},
                        segments=[
                            {"start": 1.5, "speaker": "speaker_1", "text": "<b>Example</b>"},
                            {"start": 3.0, "speaker": "speaker_2", "text": "The transcript keeps going. " * 180 + "End of recording."},
                        ],
                    )
                await route.fulfill(json=payload)

            await page.route("**/api/test", transcribe)
            for number in range(1, 7):
                await page.locator("#file-input").set_input_files({
                    "name": f"clip-{number}.wav", "mimeType": "audio/wav", "buffer": wav_bytes(),
                })
                await page.locator("#btn-send").click()
                if number < 6:
                    await pw.expect(page.locator("#result-text")).to_have_text(f"Transcript number {number}")

            await asyncio.wait_for(started.wait(), timeout=3)
            await pw.expect(progress).to_contain_text("Sending audio")
            bus.publish({"type": "transcription", "id": "another-request", "stage": "cache_hit"})
            bus.publish({"type": "transcription", "id": progress_id, "stage": "queued"})
            await pw.expect(progress).to_have_text("Waiting for the model…")
            bus.publish({"type": "transcription", "id": progress_id, "stage": "recognizing_speakers"})
            await pw.expect(progress).to_contain_text("identifying speakers")
            finish.set()
            await pw.expect(progress).to_have_text("Result from cache.")
            await pw.expect(page.locator("#latency-work-label")).to_have_text("server response")
            await pw.expect(page.locator("#result-text .transcript-speaker").first).to_have_text("0:01 · Speaker 1")
            await page.evaluate("""Object.defineProperty(navigator, 'clipboard', {
                value: {writeText: async text => { window.copiedTranscript = text; }}
            })""")
            await page.locator('[data-target="result-text"]').click()
            copied = await page.evaluate("window.copiedTranscript")
            assert "0:01 · Speaker 1" in copied and "<b>Example</b>" in copied

            items = history.locator("li")
            await pw.expect(items).to_have_count(5)
            dialog = page.get_by_role("dialog", name="clip-6.wav")
            await pw.expect(dialog).to_be_hidden()
            first = items.first.get_by_role("button")
            await pw.expect(first).to_contain_text("clip-6.wav")
            await pw.expect(first).to_contain_text("Parakeet TDT 0.6B")
            assert "should-not-be-saved" not in await page.evaluate("localStorage.getItem('kamerton_dictation_history')")
            await first.press("Enter")
            await pw.expect(dialog).to_be_visible()
            await pw.expect(dialog.get_by_role("heading", name="clip-6.wav")).to_be_focused()
            await pw.expect(dialog.locator(".transcript p").first).to_have_text("<b>Example</b>")
            await pw.expect(dialog.locator(".transcript b")).to_have_count(0)
            await pw.expect(dialog.locator(".transcript")).to_contain_text("End of recording.")
            await pw.expect(dialog.locator("dl")).to_contain_text("Parakeet TDT 0.6B")
            await pw.expect(dialog.locator("dl")).to_contain_text("25 s")
            await pw.expect(dialog.locator("dl")).to_contain_text("pyannote 3.0 + TitaNet")
            assert await dialog.evaluate("""node => {
                const text = node.querySelector('.transcript');
                return node.clientHeight < node.scrollHeight && text.clientHeight === text.scrollHeight;
            }""")
            if folder := os.environ.get("KAMERTON_UI_ARTIFACTS"):
                Path(folder).mkdir(parents=True, exist_ok=True)
                await page.screenshot(path=Path(folder) / f"history-dialog-{engine}.png")
            await page.keyboard.press("Escape")
            await pw.expect(dialog).to_be_hidden()
            await pw.expect(first).to_be_focused()
            await page.locator("#history-next").click()
            await pw.expect(page.locator("#history-page")).to_have_text("2 of 2")
            await pw.expect(items).to_have_count(1)
            older = items.first.get_by_role("button")
            await pw.expect(older).to_contain_text("clip-1.wav")
            await older.click()
            legacy = page.get_by_role("dialog", name="clip-1.wav")
            await pw.expect(legacy).to_contain_text("Model and settings were not saved")
            await pw.expect(legacy).to_contain_text("Transcript number 1")
            await legacy.get_by_role("button", name="Close", exact=True).click()

            await page.reload()
            await pw.expect(items).to_have_count(5)
            await pw.expect(first).to_contain_text("clip-6.wav")
            await pw.expect(first).to_contain_text("Parakeet TDT 0.6B")
            await page.evaluate("""() => {
                const key = 'kamerton_dictation_history';
                const entries = JSON.parse(localStorage.getItem(key));
                entries[0].at = Date.now() - 8 * 86_400_000;
                localStorage.setItem(key, JSON.stringify(entries));
            }""")
            await page.evaluate("location.hash = '#settings'")
            retention = page.locator("#history-retention")
            await retention.select_option("7")
            await page.evaluate("location.hash = '#dict'")
            await pw.expect(first).to_contain_text("clip-5.wav")
            await pw.expect(page.locator("#history-pages")).to_be_hidden()
            await page.evaluate("location.hash = '#settings'")
            await retention.select_option("off")
            await page.evaluate("location.hash = '#dict'")
            await pw.expect(items).to_have_count(0)
            assert await page.evaluate("localStorage.getItem('kamerton_dictation_history')") is None
            await pw.expect(page.locator("#history-empty")).to_contain_text("history is off")
            width = await page.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
            assert width[0] <= width[1], width
        finally:
            await browser.close()


async def test_long_history_pages_copy_and_immediate_reopen(live_client):
    pw = pytest.importorskip("playwright.async_api")
    async with pw.async_playwright() as driver:
        browser = await driver.chromium.launch(channel="chrome")
        try:
            page = await browser.new_page(viewport={"width": 390, "height": 844})
            await page.add_init_script("""(() => {
                const segments = Array.from({length: 900}, (_, i) => ({
                    start: i * 2, speaker: 'speaker_' + (i % 2 + 1), text: 'Turn ' + (i + 1)
                }));
                localStorage.setItem('kamerton_dictation_history', JSON.stringify([
                    {id:'long', at:Date.now(), filename:'Conversation.wav', result:{text:'', segments}},
                    {id:'short', at:Date.now(), filename:'Memo.wav', result:{text:'A short memo'}}
                ]));
                Object.defineProperty(navigator, 'clipboard', {value: {
                    writeText: async text => { window.copiedTranscript = text; }
                }});
            })()""")
            await page.goto(str(live_client.base_url) + "/#dict")
            first = page.get_by_role("button", name=re.compile("Conversation.wav"))
            second = page.get_by_role("button", name=re.compile("Memo.wav"))
            await first.click()
            dialog = page.locator("#history-dialog")
            turns = dialog.locator(".transcript li")
            select = dialog.get_by_role("combobox", name="Transcript turns")
            await pw.expect(turns).to_have_count(30)
            await select.select_option(label="Turns 871-900 of 900")
            await pw.expect(turns.last).to_contain_text("29:58 · Speaker 2")
            await pw.expect(turns.last).to_contain_text("Turn 900")
            await dialog.get_by_role("button", name="Copy").click()
            copied = await page.evaluate("window.copiedTranscript")
            assert copied.startswith("0:00 · Speaker 1\nTurn 1\n")
            assert copied.endswith("29:58 · Speaker 2\nTurn 900")
            assert len(copied.splitlines()) == 1800
            reopen = """button => { document.querySelector('#history-dialog').close(); button.click() }"""
            await first.evaluate(reopen)
            await pw.expect(select).to_have_value("0")
            await pw.expect(dialog.get_by_role("heading", name="Conversation.wav")).to_be_focused()
            await second.evaluate(reopen)
            await pw.expect(dialog.get_by_role("heading", name="Memo.wav")).to_be_focused()
            await pw.expect(dialog).to_contain_text("A short memo")
            await page.keyboard.press("Escape")
            await pw.expect(dialog).to_be_hidden()
            await pw.expect(second).to_be_focused()
        finally:
            await browser.close()
