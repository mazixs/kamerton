"""Регрессии браузерного контракта: uv run --with playwright pytest tests/test_owner_ui.py (Chrome)."""

import asyncio
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest


STATIC = Path(__file__).resolve().parents[1] / "frontend" / "dist"
NOW = "2026-11-19T10:05:03+00:00"
SECRET = "one-time-browser-test-value"


@pytest.fixture
async def owner_ui(live_client):
    pw = pytest.importorskip("playwright.async_api")
    origin = str(live_client.base_url)
    config = {"authenticated": True, "csrf": "browser-test-csrf", "limit": 1024**2,
              "rows": [], "models": [], "requests": [], "errors": [], "fail": {}}

    async with pw.async_playwright() as driver:
        browser = await driver.chromium.launch(channel="chrome")
        try:
            context = await browser.new_context(viewport={"width": 1440, "height": 900})
            page = await context.new_page()
            page.on("pageerror", lambda exc: config["errors"].append(str(exc)))
            await page.add_init_script("""if (!sessionStorage.seeded) {
                localStorage.setItem('kamerton_client_base','https://speech.example');
                localStorage.setItem('stt_console_key','discard-before-any-request'); sessionStorage.seeded='1';
            }""")

            async def serve(route):
                req = route.request
                path = urlsplit(req.url).path
                headers = await req.all_headers()
                config["requests"].append((req.url, req.method, headers))
                if path in config["fail"]:
                    return await route.fulfill(status=config["fail"].pop(path), json={})
                if path == "/login":
                    return await route.fulfill(path=STATIC / "login.html", content_type="text/html")
                if path == "/auth/session":
                    session = {"mode": "owner", "authenticated": config["authenticated"]}
                    if config["authenticated"]:
                        session.update(csrf_token=config["csrf"], json_limit_bytes=config["limit"])
                    return await route.fulfill(json=session)
                if path == "/auth/login":
                    if headers.get("x-kamerton-login") != "1" or req.method != "POST":
                        return await route.fulfill(status=403)
                    data = req.post_data_json
                    if {k: data.get(k) for k in ("username", "password")} != {
                        "username": "owner", "password": "browser-test-password",
                    } or type(data.get("remember")) is not bool:
                        return await route.fulfill(status=401)
                    config["remember"] = data["remember"]
                    config["authenticated"] = True
                    return await route.fulfill(json={"mode": "owner", "authenticated": True, "csrf_token": "browser-test-csrf"})
                if (path.startswith("/api/") or path == "/auth/logout") and not config["authenticated"]:
                    return await route.fulfill(status=401)
                if req.method != "GET" and headers.get("x-csrf-token") != config["csrf"]:
                    return await route.fulfill(status=403, json={"error": {"code": "invalid_csrf", "message": "invalid CSRF"}})
                if path == "/auth/activity" and req.method == "POST":
                    return await route.fulfill(status=204)
                if path == "/auth/logout":
                    config["authenticated"] = False
                    return await route.fulfill(status=204)
                if path == "/api/keys" and req.method == "GET":
                    return await route.fulfill(json={"keys": config["rows"]})
                if path == "/api/keys" and req.method == "POST":
                    row = {"id": str(len(config["rows"]) + 1), "name": req.post_data_json["name"], "created_at": NOW, "revoked_at": None}
                    config["rows"].append(row)
                    if "create_gate" in config:
                        await config["create_gate"].wait()
                    return await route.fulfill(status=201, json={**row, "key": SECRET})
                if path.startswith("/api/keys/") and path.endswith("/revoke"):
                    next(row for row in config["rows"] if row["id"] == path.split("/")[3])["revoked_at"] = NOW
                    if config.pop("lose_revoke_response", False):
                        return await route.fulfill(status=502)
                    return await route.fulfill(status=204)
                if path == "/api/client-models":
                    return await route.fulfill(json={"object": "list", "data": config["models"]})
                return await route.continue_()

            await page.route("**/*", serve)
            yield page, pw.expect, config, origin
            assert not config["errors"]
            for url, _, headers in config["requests"]:
                assert "authorization" not in headers
                assert not any(value in url for value in ("api_key=", SECRET, "discard-before-any-request", "browser-test-password"))
        finally:
            await browser.close()


async def test_login_expiry_and_logout_in_chrome(owner_ui):
    page, expect, config, origin = owner_ui
    config["authenticated"] = False
    await page.goto(origin + "/")
    await expect(page).to_have_url(origin + "/login")
    user, password = page.locator("#login-username"), page.locator("#login-password")
    await expect(user).to_have_attribute("autocomplete", "username")
    await expect(password).to_have_attribute("autocomplete", "current-password")
    await user.fill("owner")
    await password.fill("wrong")
    await password.press("Enter")
    await expect(page.get_by_role("alert")).to_contain_text("Incorrect username or password")
    await expect(password).to_be_focused()
    await page.locator("[data-lang=ru]").click()
    await expect(page.get_by_role("alert")).to_contain_text("Неверный логин или пароль")
    await password.fill("browser-test-password")
    await password.press("Enter")
    await expect(page.locator("#owner-logout")).to_have_text("Выйти")
    assert await page.evaluate("localStorage.getItem('stt_console_key')") is None
    config["authenticated"] = False
    # Ближайший фоновый запрос получает 401, даже если владелец ничего не нажимает.
    await expect(page).to_have_url(origin + "/login", timeout=12000)
    await expect(password).to_be_empty()
    await user.fill("owner")
    await password.fill("browser-test-password")
    await page.get_by_role("checkbox", name="Запомнить вход на этом устройстве").check()
    await password.press("Enter")
    await expect(page.locator("#owner-logout")).to_have_text("Выйти")
    assert config["remember"] is True
    config["fail"]["/auth/logout"] = 503
    await page.locator("#owner-logout").click()
    await expect(page.locator("#logout-error")).to_contain_text("Выход не подтверждён")
    await page.locator("#owner-logout").click()
    await expect(page).to_have_url(origin + "/login")
    assert not config["authenticated"]


async def test_owner_keys_keyboard_and_copy_in_chrome(owner_ui):
    page, expect, config, origin = owner_ui
    await page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
    config["fail"]["/api/keys"] = 503
    await page.goto(origin + "/#api")
    await page.locator("#key-retry").click()
    await expect(page.locator("#key-list-status")).to_have_text("No active keys.")
    await page.locator('#railnav a[href="#status"]').click()
    await expect(page.locator("#edit-key")).to_be_disabled()
    await page.locator('#railnav a[href="#api"]').click()
    await expect(page.locator("#link-docs")).to_have_attribute("href", "/api/docs")
    await page.locator("#service-models summary").click()
    await expect(page.locator("#model-response")).to_contain_text('"data"')
    assert any(url.endswith("/api/events") for url, _, _ in config["requests"])
    assert not any("/v1/models" in url for url, _, _ in config["requests"])
    name = page.locator("#key-name")
    await name.fill("Laptop <client>")
    config["fail"]["/api/keys"] = 503
    await name.press("Enter")
    await expect(page.locator("#key-notice")).to_contain_text("not confirmed")
    await expect(page.locator("#secret-dialog")).to_be_hidden()
    await name.press("Enter")
    secret = page.locator("#key-secret")
    await expect(secret).to_have_text(SECRET)
    assert SECRET not in await page.evaluate("JSON.stringify(localStorage) + JSON.stringify(sessionStorage)")
    await expect(page.locator("#base-url")).to_have_value("https://speech.example/v1")
    await expect(page.locator("#key-base")).to_have_text(origin + "/v1")
    await page.locator('#secret-dialog [data-target="key-base"]').click()
    assert await page.evaluate("navigator.clipboard.readText()") == origin + "/v1"
    await expect(page.locator("#secret-dialog").get_by_text("Model ID")).to_have_count(0)
    await page.locator("#key-copy").press("Enter")
    await expect(page.locator("#key-copy-status")).not_to_be_empty()
    assert await page.evaluate("navigator.clipboard.readText()") == SECRET
    await page.keyboard.press("Escape")
    await expect(secret).to_be_empty()
    await expect(name).to_be_focused()
    revoke = page.get_by_role("button", name="Revoke key for Laptop <client>")
    await revoke.click()
    await expect(page.locator("#revoke-cancel")).to_be_focused()
    await page.keyboard.press("Escape")
    await expect(revoke).to_be_focused()
    assert config["rows"][0]["revoked_at"] is None
    await revoke.press("Enter")
    config["fail"]["/api/keys/1/revoke"] = 503
    await page.locator("#revoke-confirm").click()
    await expect(page.locator("#revoke-error")).to_contain_text("Try again")
    await page.locator("#revoke-confirm").click()
    await expect(page.locator("#key-notice")).to_have_text("Key revoked.")
    await expect(page.locator("#key-list")).to_be_empty()
    await expect(page.locator("#key-list-status")).to_have_text("No active keys.")
    await page.reload()
    await expect(page.locator("#key-list-status")).to_have_text("No active keys.")
    await expect(page.locator("#key-list")).to_be_empty()


async def test_api_model_examples_and_agent_prompt_in_chrome(owner_ui):
    page, expect, config, origin = owner_ui
    config["models"] = [{"id": "gigaam-v3-rnnt"}, {"id": "kamerton"}]
    await page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
    await page.goto(origin + "/#api")
    picker = page.locator("#client-model-picker")
    models = page.locator("#client-model")
    await expect(page.get_by_role("heading", name="Our models")).to_be_visible()
    await expect(models).to_have_text("gigaam-v3-rnnt")
    await expect(page.locator("#snip-curl")).to_contain_text("model=gigaam-v3-rnnt")
    await expect(page.locator("#snip-py")).to_contain_text('model="gigaam-v3-rnnt"')
    await picker.locator("summary").click()
    await picker.get_by_role("button", name="kamerton (currently deployed model)").click()
    await expect(picker.locator("ul")).to_be_hidden()
    await expect(page.locator("#snip-curl")).to_contain_text("model=kamerton")
    await page.get_by_role("button", name="Copy model ID").click()
    assert await page.evaluate("navigator.clipboard.readText()") == "kamerton"
    await page.get_by_role("complementary").get_by_role("radio", name="RU").click()
    await expect(page.get_by_role("heading", name="Модели нашего сервиса")).to_be_visible()
    await page.get_by_role("button", name="Скопировать промпт для агента").click()
    prompt = await page.evaluate("navigator.clipboard.readText()")
    assert "Base URL: https://speech.example/v1" in prompt
    assert "Preferred model ID: kamerton" in prompt
    assert "KAMERTON_API_KEY" in prompt and "error.code and error.message" in prompt
    assert "POST /audio/transcriptions" in prompt and SECRET not in prompt
    await page.set_viewport_size({"width": 320, "height": 844})
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")


async def test_revoked_key_disappears_when_refresh_fails_in_chrome(owner_ui):
    page, expect, config, origin = owner_ui
    config["rows"] = [
        {"id": "1", "name": "Phone", "created_at": NOW, "revoked_at": None},
        {"id": "2", "name": "Laptop", "created_at": NOW, "revoked_at": None},
        {"id": "3", "name": "Archive", "created_at": NOW, "revoked_at": NOW},
    ]
    await page.goto(origin + "/#api")
    await expect(page.locator("#key-list li")).to_have_count(2)
    revoke = page.get_by_role("button", name="Revoke key for Phone")
    await revoke.click()
    config["fail"]["/api/keys"] = 503
    await page.locator("#revoke-confirm").click()
    await expect(page.locator("#key-notice")).to_have_text("Key revoked.")
    await expect(page.locator("#key-list")).not_to_contain_text("Phone")
    await expect(page.locator("#key-list")).to_contain_text("Laptop")
    await expect(page.locator("#key-retry")).to_be_visible()


async def test_revocation_is_confirmed_from_list_after_proxy_loses_response(owner_ui):
    page, expect, config, origin = owner_ui
    config["rows"] = [{"id": "1", "name": "Phone", "created_at": NOW, "revoked_at": None}]
    config["lose_revoke_response"] = True
    await page.goto(origin + "/#api")
    await page.get_by_role("button", name="Revoke key for Phone").click()
    await page.locator("#revoke-confirm").click()
    await expect(page.locator("#key-notice")).to_have_text("Key revoked.")
    await expect(page.locator("#key-list")).not_to_contain_text("Phone")
    assert config["rows"][0]["revoked_at"] == NOW


async def test_revoke_dialog_reopens_before_the_previous_close_event(owner_ui):
    page, expect, config, origin = owner_ui
    config["rows"] = [{"id": "1", "name": "Phone", "created_at": NOW, "revoked_at": None}]
    await page.goto(origin + "/#api")
    trigger = page.get_by_role("button", name="Revoke key for Phone")
    await trigger.click()
    dialog = page.locator("#revoke-dialog")
    await expect(dialog).to_be_visible()
    # Native close restores focus synchronously but dispatches close in a later task.
    await trigger.evaluate("button => { document.querySelector('#revoke-dialog').close(); button.click() }")
    await expect(dialog).to_be_visible()
    await expect(page.locator("#revoke-cancel")).to_be_focused()
    await page.locator("#revoke-confirm").click()
    await expect(page.locator("#key-notice")).to_have_text("Key revoked.")


async def test_key_cleanup_and_responsive_locales_in_chrome(owner_ui):
    page, expect, _, origin = owner_ui
    await page.add_init_script("Object.defineProperty(navigator, 'clipboard', {value: undefined})")
    await page.goto(origin + "/#api")
    for width in (320, 390, 768, 1440):
        await page.set_viewport_size({"width": width, "height": 844})
        for lang in ("ru", "en"):
            await page.locator(f".lang-option[data-lang={lang}]:visible").click()
            await expect(page.locator("html")).to_have_attribute("lang", lang)
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.set_viewport_size({"width": 320, "height": 640})
    await page.locator(".mobile [data-lang=ru]").click()
    await page.locator("#key-name").fill("Ноутбук")
    await page.locator("#key-create").click()
    await expect(page.locator("#secret-dialog")).to_be_visible()
    await page.locator("#key-copy").click()
    await expect(page.locator("dialog .manual textarea")).to_have_value(SECRET)
    await expect(page.locator("dialog .manual textarea")).to_be_focused()
    await page.evaluate("location.hash = 'status'")
    await expect(page.locator("#key-secret")).to_be_empty()
    await expect(page.locator(".manual")).to_have_count(0)
    await page.locator("#mobile-nav").select_option("api")
    await expect(page.locator("#key-list")).to_contain_text("Ноутбук")
    assert SECRET not in await page.content()


async def test_owner_example_requires_https_but_local_accepts_http(owner_ui):
    page, expect, _, origin = owner_ui
    await page.goto(origin + "/#api")
    address, copy = page.locator("#base-url"), page.locator('[data-target="snip-curl"]')
    await address.fill("http://dictation.example")
    await expect(address).to_have_attribute("aria-invalid", "true")
    await expect(page.locator("#address-error")).to_contain_text("https://")
    await expect(copy).to_be_disabled()
    await expect(page.locator("#snip-curl")).to_have_text("—")
    for invalid in ("https://user@dictation.example/v1", "https://dictation.example/v1/other", "https://dictation.example/v1?token=x"):
        await address.fill(invalid)
        await expect(address).to_have_attribute("aria-invalid", "true")
        await expect(copy).to_be_disabled()
    await address.fill("https://dictation.example")
    await address.press("Tab")
    await expect(address).to_have_value("https://dictation.example/v1")
    await expect(page.locator("#snip-py")).to_contain_text('model="kamerton"')
    await expect(page.locator("#snip-curl")).to_contain_text("https://dictation.example/v1/audio/transcriptions")
    await page.reload()
    await expect(address).to_have_value("https://dictation.example/v1")
    await expect(copy).to_be_enabled()
    await address.fill("https://пример.рф/v1/")
    await address.press("Tab")
    canonical = "https://xn--e1afmkfd.xn--p1ai/v1"
    await expect(address).to_have_value(canonical)
    await expect(page.locator("#snip-models")).to_contain_text(canonical + "/models")
    await page.reload()
    await expect(address).to_have_value(canonical)
    await page.locator("#key-name").fill("IDN example override")
    await page.locator("#key-create").click()
    await expect(page.locator("#key-base")).to_have_text(origin + "/v1")
    await expect(page.locator("#key-secret")).to_have_text(SECRET)
    await page.reload()
    await expect(page.locator("#secret-dialog")).to_be_hidden()
    await expect(page.locator("#key-secret")).to_be_empty()
    await expect(address).to_have_value(canonical)
    # Без заглушек тот же uvicorn работает в режиме local.
    await page.unroute_all(behavior="wait")
    await page.reload()
    await address.fill("http://dictation.example")
    await expect(address).to_have_attribute("aria-invalid", "false")
    await address.press("Tab")
    await expect(address).to_have_value("http://dictation.example/v1")
    await page.locator("#reset-origin").click()
    await expect(address).to_have_value(origin + "/v1")
    await expect(copy).to_be_enabled()


def requests_to(config, path, method="GET"):
    return [headers for url, verb, headers in config["requests"] if urlsplit(url).path == path and verb == method]


async def test_owner_session_probe_and_genuine_activity(owner_ui):
    page, expect, config, origin = owner_ui
    await page.clock.install()
    await page.goto(origin + "/login")
    await expect(page).to_have_url(origin + "/")
    await expect(page.locator("#owner-logout")).to_be_visible()
    assert not requests_to(config, "/auth/login", "POST")
    assert len(requests_to(config, "/auth/session")) == 2
    await page.evaluate("document.dispatchEvent(new KeyboardEvent('keydown', {bubbles:true}))")
    await page.clock.fast_forward(70000)
    assert not requests_to(config, "/auth/activity", "POST")
    async with page.expect_response(lambda r: r.url.endswith("/auth/activity")):
        await page.keyboard.press("Tab")
    await page.keyboard.press("Tab")
    await page.clock.fast_forward(59000)
    await page.keyboard.press("Tab")
    assert len(requests_to(config, "/auth/activity", "POST")) == 1
    await page.clock.fast_forward(2000)
    async with page.expect_response(lambda r: r.url.endswith("/auth/activity")):
        await page.keyboard.press("Tab")
    assert len(requests_to(config, "/auth/activity", "POST")) == 2


async def test_rotated_csrf_replays_rejected_write_once(owner_ui):
    page, expect, config, origin = owner_ui
    await page.goto(origin + "/#api")
    async with page.expect_response(lambda r: r.url.endswith("/auth/activity")):
        await page.locator("#key-name").fill("Laptop")
    config["csrf"] = "rotated-in-another-tab"
    await page.locator("#key-create").click()
    await expect(page.locator("#key-secret")).to_have_text(SECRET)
    assert len(config["rows"]) == 1
    writes = requests_to(config, "/api/keys", "POST")
    assert [h["x-csrf-token"] for h in writes] == ["browser-test-csrf", config["csrf"]]
    assert len(requests_to(config, "/auth/session")) == 2
    await page.keyboard.press("Escape")
    rejected = []

    async def reject(route):
        if route.request.method == "GET":
            return await route.fallback()
        rejected.append(route.request.post_data_json)
        await route.fulfill(status=403, json={"error": {"code": "invalid_csrf"}})

    await page.route("**/api/keys", reject)
    await page.locator("#key-name").fill("Phone")
    await page.locator("#key-create").click()
    await expect(page.locator("#key-notice")).to_contain_text("not confirmed")
    assert rejected == [{"name": "Phone"}] * 2
    assert len(requests_to(config, "/auth/session")) == 3
    await page.unroute("**/api/keys", reject)
    config["fail"]["/api/keys"] = 403
    async with page.expect_response(lambda r: r.url.endswith("/api/keys") and r.request.method == "GET"):
        await page.locator("#key-create").click()
    assert len(requests_to(config, "/api/keys", "POST")) == 3
    assert len(requests_to(config, "/auth/session")) == 3


async def test_aborted_csrf_refresh_never_replays(owner_ui, live_client, monkeypatch):
    from conftest import wav_bytes

    page, expect, config, origin = owner_ui
    supervisor = live_client.app.state.supervisor
    monkeypatch.setattr(type(supervisor), "compare_available", property(lambda _: True))
    monkeypatch.setattr(supervisor, "_compare_enabled", True)
    await page.route("**/api/models?*", lambda route: route.fulfill(json={"heads": [
        {"id": "rnnt", "api_id": "gigaam-v3-rnnt", "runtime": "gigastt", "downloaded": True, "title": "GigaAM RNNT"},
        {"id": "e2e_rnnt", "api_id": "gigaam-v3-e2e-rnnt", "runtime": "gigastt", "downloaded": True, "title": "GigaAM E2E"},
    ]}))
    await page.goto(origin + "/#compare")
    await page.locator("#compare-file").set_input_files({"name": "sample.wav", "mimeType": "audio/wav", "buffer": wav_bytes()})
    await expect(page.locator("#btn-compare")).to_be_enabled()
    config["csrf"] = "changed"
    started, release = asyncio.Event(), asyncio.Event()

    async def delay(route):
        started.set()
        await release.wait()
        await route.fulfill(json={"mode": "owner", "authenticated": True, "csrf_token": config["csrf"]})

    await page.route("**/auth/session", delay)
    try:
        await page.locator("#btn-compare").click()
        await asyncio.wait_for(started.wait(), timeout=5)
        async with page.expect_event("requestfailed", predicate=lambda request: request.url.endswith("/auth/session")):
            await page.get_by_role("button", name="Cancel comparison").click()
            await expect(page.locator("#compare-stage")).to_have_text("Comparison canceled.")
    finally:
        release.set()
    assert len(requests_to(config, "/api/compare", "POST")) == 1


async def test_in_flight_create_survives_section_change_only(owner_ui):
    page, expect, config, origin = owner_ui
    config["create_gate"] = asyncio.Event()
    await page.goto(origin + "/#api")
    await page.locator("#key-name").fill("Phone")
    try:
        async with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/api/keys")):
            await page.locator("#key-create").click()
        await page.locator('#railnav a[href="#status"]').click()
        await expect(page.locator("#heading")).to_have_text("Service status")
    finally:
        config["create_gate"].set()
    await expect(page.locator("#key-secret")).to_have_text(SECRET)
    await expect(page.locator("#secret-dialog")).to_be_visible()
    await page.evaluate("location.hash = 'models'")
    await expect(page.locator("#secret-dialog")).to_be_hidden()
    await expect(page.locator("#key-secret")).to_be_empty()


async def test_glossary_checks_encoded_merged_json_and_keeps_draft(owner_ui):
    page, expect, config, origin = owner_ui
    draft = 'Черновик "А"'
    limit = len(json.dumps({"text": draft}, ensure_ascii=False, separators=(",", ":")).encode())
    config["limit"] = limit
    await page.goto(origin + "/#glossary")
    phrases = page.locator("#add-phrase")
    await phrases.fill(draft)
    await phrases.press("Enter")
    tags = page.locator("#tag-list .tag-text")
    await expect(tags).to_have_text([draft])
    await page.locator("#glossary-file").set_input_files({"name":"more.txt", "mimeType":"text/plain", "buffer":"ё".encode()})
    await expect(page.locator("#glossary-hint")).to_contain_text(f"{limit} bytes")
    await expect(tags).to_have_text([draft])
    await page.get_by_role("complementary").get_by_role("radio", name="RU").click()
    await expect(page.locator("#glossary-hint")).to_contain_text(f"{limit} байт")
    await expect(page.locator('[data-page="glossary"]')).to_be_visible()
    await phrases.fill("ё")
    await phrases.press("Enter")
    await page.locator("#btn-glossary").click()
    await expect(page.locator("#glossary-hint")).to_contain_text(f"{limit} байт")
    assert not requests_to(config, "/api/glossary", "POST")
    await page.locator("#tag-list .tag-remove").last.click()
    async with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/api/glossary")) as sent:
        await page.locator("#btn-glossary").click()
    assert len((await sent.value).post_data_buffer) == limit


async def test_session_error_never_falls_back_to_stored_key(owner_ui):
    page, expect, config, origin = owner_ui
    config["fail"]["/auth/session"] = 503
    await page.goto(origin + "/#api")
    await expect(page.locator("#session-retry")).to_be_visible()
    assert not any(urlsplit(url).path.startswith("/api/") for url, _, _ in config["requests"])
    await page.locator("#session-retry").click()
    await expect(page.locator("#key-list-status")).to_have_text("No active keys.")
    assert await page.evaluate("localStorage.getItem('stt_console_key')") is None


@pytest.mark.parametrize("width", [320, 390, 1440])
async def test_client_dialog_and_large_glossary_layout(owner_ui, width):
    page, expect, _, origin = owner_ui
    await page.set_viewport_size({"width": width, "height": 844 if width < 500 else 900})
    folder = os.environ.get("KAMERTON_UI_ARTIFACTS")
    phrases = [f"Термин {index:03}" for index in range(1, 231)]

    async def capture(view, lang):
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if folder:
            out = Path(folder)
            out.mkdir(parents=True, exist_ok=True)
            await page.screenshot(path=out / f"{view}-{width}-{lang}.png", animations="disabled")

    async def navigate(section):
        if width < 500:
            await page.locator("#mobile-nav").select_option(section)
        else:
            await page.locator(f'#railnav a[href="#{section}"]').click()
        await expect(page.locator(f'[data-page="{section}"]')).to_be_visible()

    await page.goto(origin + "/#glossary")
    file_picker = page.locator("#glossary-file")
    await expect(file_picker).to_be_enabled()
    await file_picker.set_input_files({
        "name": "synthetic.txt", "mimeType": "text/plain", "buffer": "\n".join(phrases).encode()})
    tags = page.locator("#tag-list .tag-text")
    await expect(tags).to_have_count(230)
    await page.locator("#tag-list .tag-remove").last.click()
    await expect(tags).to_have_count(229)
    await page.locator("#add-phrase").fill(phrases[-1])
    await page.locator("#btn-add").click()
    await expect(tags.last).to_have_text(phrases[-1])
    await page.locator("#btn-glossary").click()
    await expect(page.locator("#btn-glossary")).to_be_disabled()
    for lang in ("ru", "en"):
        await page.locator(f'.lang-option[data-lang="{lang}"]:visible').click()
        await navigate("glossary")
        await expect(tags).to_have_count(230)
        await page.locator("#tag-list").evaluate("node => node.scrollTop = 0")
        await page.evaluate("scrollTo(0,0)")
        await capture("glossary", lang)
        tray = await page.locator("#tag-list").bounding_box()
        panel = await page.locator('[data-page="glossary"]').bounding_box()
        assert tray["width"] >= panel["width"] * .84
        await navigate("settings")
        await expect(page.locator("#history-retention")).to_be_enabled()
        await capture("settings", lang)
        await navigate("models")
        await page.locator("#model-settings").click()
        await expect(page.locator("#opt-pool")).to_be_enabled()
        await expect(page.locator("#window-note")).not_to_be_empty()
        await capture("startup", lang)
        await page.locator("#model-dialog-close").click()
        await navigate("api")
        await expect(page.locator("#base-url")).to_have_value("https://speech.example/v1")
        await capture("client", lang)
        await page.locator("#key-name").fill(f"Synthetic {lang}")
        await page.locator("#key-create").click()
        await expect(page.locator("#key-secret")).to_have_text(SECRET)
        await capture("dialog", lang)
        assert await page.locator("#secret-dialog").evaluate("node => node.scrollWidth <= node.clientWidth")
        await page.locator("#key-dismiss").click()
        assert SECRET not in await page.content()
