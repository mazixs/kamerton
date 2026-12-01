import asyncio

from console.downloader import DownloadError
from console.diarization import DEFAULT_DIARIZER, EXPERIMENTAL_DIARIZER, targets_for
from console.model_assets import DIARIZATION


async def test_diarizer_install_shares_progress_and_reports_success(client_stopped, monkeypatch):
    gate = asyncio.Event()
    calls = []

    async def download(targets, report):
        calls.extend(targets)
        report({"phase": "progress", "percent": 47})
        await gate.wait()
        directory, asset = targets[0]
        directory.mkdir(parents=True, exist_ok=True)
        (directory / asset.name).touch()
        with (directory / asset.name).open("r+b") as weights:
            weights.truncate(asset.size)

    monkeypatch.setattr("console.api.runtime_available", lambda *_: True)
    monkeypatch.setattr("console.api.download_assets", download)
    subscription = client_stopped.app.state.bus.subscribe()
    first = asyncio.create_task(client_stopped.post("/api/models/diarization"))
    second = asyncio.create_task(client_stopped.post("/api/models/diarization"))
    try:
        for expected in (None, 47):
            event = await asyncio.wait_for(anext(subscription), 1)
            assert (event["type"], event["status"], event["progress"]) == ("diarization", "downloading", expected)
        assert (await client_stopped.get("/api/status")).json()["diarization"]["progress"] == 47
    finally:
        gate.set()
        replies = await asyncio.gather(first, second)
        await subscription.aclose()
    assert len(calls) == 1
    assert all(reply.status_code == 200 and reply.json()["installed_bytes"] == DIARIZATION.size for reply in replies)
    assert (await client_stopped.get("/api/status")).json()["diarization"]["status"] == "installed"


async def test_diarizer_download_error_exposes_actionable_status_only(client_stopped, monkeypatch):
    async def download(*_):
        raise DownloadError("http", "internal host details", 69, 429)

    monkeypatch.setattr("console.api.runtime_available", lambda *_: True)
    monkeypatch.setattr("console.api.download_assets", download)
    result = await client_stopped.post("/api/models/diarization")
    assert result.status_code == 502 and "internal host" not in result.text
    status = (await client_stopped.get("/api/status")).json()["diarization"]
    assert (status["status"], status["kind"], status["http_status"]) == ("error", "http", 429)


async def test_experimental_diarizer_tracks_its_own_download_and_requires_both_weights(client_stopped, monkeypatch):
    monkeypatch.setattr("console.api.runtime_available", lambda *_: True)
    monkeypatch.setattr("console.api.has_sherpa_diarization", lambda: True)
    settings = client_stopped.app.state.settings
    assets = targets_for(settings.model_dir, EXPERIMENTAL_DIARIZER)
    first_path, first_asset = assets[0]
    first_path.mkdir(parents=True)
    with (first_path / first_asset.name).open("wb") as weights:
        weights.truncate(first_asset.size)
    entered = asyncio.Event()
    gate = asyncio.Event()
    calls = []

    async def download(targets, report):
        assert targets == assets
        calls.append(targets)
        report({"percent": 63})
        entered.set()
        await gate.wait()
        second_path, second_asset = targets[1]
        with (second_path / second_asset.name).open("wb") as weights:
            weights.truncate(second_asset.size)

    monkeypatch.setattr("console.api.download_assets", download)
    endpoint = f"/api/models/diarization/{EXPERIMENTAL_DIARIZER}"
    invalid = await client_stopped.post("/api/models/diarization/unknown")
    assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "invalid_diarizer"
    install = asyncio.create_task(client_stopped.post(endpoint))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        payload = (await client_stopped.get("/api/status")).json()
        statuses = {row["id"]: row for row in payload["diarizers"]}
        assert statuses[EXPERIMENTAL_DIARIZER]["status"] == "downloading"
        assert statuses[EXPERIMENTAL_DIARIZER]["progress"] == 63
        assert statuses[DEFAULT_DIARIZER]["status"] == "missing"
        assert not payload["diarization_installed"]
    finally:
        gate.set()
        result = await install
    assert result.json() == {"installed_bytes": sum(asset.size for _, asset in assets)}
    payload = (await client_stopped.get("/api/status")).json()
    assert payload["diarizers"][1]["status"] == "installed"
    assert payload["diarization"]["status"] == "missing"
    # Полные по размеру файлы могут быть повреждены. Повторный запуск проверяет
    # их через тот же downloader, а не считает размер доказательством SHA-256.
    assert (await client_stopped.post(endpoint)).status_code == 200
    assert len(calls) == 2
