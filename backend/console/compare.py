"""Изолированное сравнение уже скачанных голов через CLI gigastt."""

import asyncio
import hashlib
import io
import json
import logging
import math
import os
import shutil
import stat
import tempfile
import time
import wave
from collections.abc import AsyncIterator, Coroutine
from contextlib import AsyncExitStack, aclosing, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from starlette.datastructures import FormData, UploadFile
from starlette.exceptions import HTTPException
from starlette.types import Message, Receive, Scope, Send

from .audio_decode import comparison_audio_limit, decode_command, decoded_duration
from .auth import require_api_key
from .catalog import HEADS, head_directory, is_downloaded
from .engine import (
    EngineProcess, EngineStartupError, build_compare_argv, runtime_available, wait_uninterrupted,
)
from .errors import ApiError
from .journal import EventJournal
from .metrics import Metrics
from .proxy import parse_upload
from .settings import Settings
from .state import EngineConfig
from .webminfo import webm_duration_seconds

router = APIRouter(prefix="/api", dependencies=[Depends(require_api_key)])
UPLOAD_TIMEOUT = 60.0
COMPARE_TIMEOUT = 120.0
ALTERNATE_COMPARE_TIMEOUT = 3600.0
HEARTBEAT_SECONDS = 5.0
STREAM_MEDIA_TYPE = "application/x-ndjson"
LOGGER = logging.getLogger("console.compare")


@dataclass(frozen=True)
class _Stage:
    model_index: int | None = None
    variant: str | None = None
    estimate: float | None = None
    started: float = 0


class _Progress:
    def __init__(self) -> None:
        self.started = time.monotonic()
        self.current = _Stage(started=self.started)
        self.pending: asyncio.Queue[_Stage] = asyncio.Queue(maxsize=3)
        self.pending.put_nowait(self.current)

    def running(self, model_index: int, variant: str, estimate: float | None) -> None:
        self.current = _Stage(model_index, variant, estimate, time.monotonic())
        self.pending.put_nowait(self.current)

    def frame(self, stage: _Stage) -> dict[str, Any]:
        now = time.monotonic()
        remaining = stage.estimate - (now - stage.started) if stage.estimate is not None else None
        return {
            "type": "stage", "phase": "preparing" if stage.variant is None else "running",
            "model_index": stage.model_index, "variant": stage.variant,
            "eta_seconds": round(remaining, 1) if remaining is not None and remaining > 0 else None,
            "elapsed_seconds": round(now - self.started, 1),
        }


class _UploadAborted(OSError):
    # На OSError парсер Starlette сам закрывает ещё не возвращённые файлы.
    def __init__(self, error: ApiError) -> None:
        super().__init__(error.message)
        self.error = error


def _disconnected() -> ApiError:
    return ApiError(499, "Клиент прервал сравнение.", "compare_disconnected")


def _engine_busy() -> ApiError:
    return ApiError(409, "Движок занят запуском или настройкой. Повторите позже.", "compare_engine_busy")


def _disabled() -> ApiError:
    return ApiError(503, "Сравнение моделей отключено.", "compare_disabled", "server_error")


async def _read_audio(request: Request, stack: AsyncExitStack) -> tuple[UploadFile, FormData]:
    deadline = asyncio.get_running_loop().time() + UPLOAD_TIMEOUT

    async def receive() -> Message:
        try:
            async with asyncio.timeout_at(deadline):
                message = await request.receive()
        except TimeoutError:
            raise _UploadAborted(
                ApiError(408, "Загрузка аудио заняла слишком много времени.", "compare_upload_timeout")
            ) from None
        if message["type"] == "http.disconnect":
            raise _UploadAborted(_disconnected())
        return message

    upload_request = Request(request.scope, receive=receive)
    try:
        return await stack.enter_async_context(parse_upload(upload_request))
    except _UploadAborted as exc:
        raise exc.error from None
    except (HTTPException, ValueError):
        raise ApiError(400, "Не удалось прочитать multipart-загрузку.", "invalid_multipart") from None
    except OSError:
        raise ApiError(500, "Не удалось обработать загрузку.", "compare_upload_error", "server_error") from None


def _temp_root(settings: Settings, *, prefix: str = "kamerton") -> Path:
    scope = hashlib.sha256(os.fsencode(settings.data_dir.resolve())).hexdigest()
    return Path(tempfile.gettempdir()) / f"{prefix}-compare-{scope}"


def _is_private_root(root: Path) -> bool:
    try:
        info = root.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(info.st_mode) or root.is_junction() or (
        os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077)
    ):
        raise OSError("Небезопасный каталог временных файлов сравнения.")
    return True


def clean_compare_temp_root(settings: Settings) -> None:
    # В старом каталоге тоже могли остаться аудиофайлы после аварийной остановки.
    for prefix in ("kamerton", "stt-api"):
        root = _temp_root(settings, prefix=prefix)
        if _is_private_root(root):
            shutil.rmtree(root)


def _cli_env() -> dict[str, str]:
    # CLI получает только окружение для запуска, без ключей и настроек рабочего движка.
    names = ("PATH", "SystemRoot", "HOME", "USERPROFILE", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH")
    return {name: os.environ[name] for name in names if name in os.environ} | {"NO_COLOR": "1"}


def _stage_head(source: Path, target: Path, variant: str) -> None:
    # Свой каталог на голову: CLI не берёт общий .download.lock и не пишет
    # оптимизированный граф в каталог работающего движка. Веса не копируются.
    target.mkdir()
    for name in HEADS[variant].files:
        path = source / name
        link = target / name
        if os.name == "nt":
            try:
                os.link(path, link)
                continue
            except OSError:
                pass  # Другой том: символическая ссылка, если её разрешает Windows.
        link.symlink_to(path)


async def _kill_and_reap(spawn: asyncio.Task[asyncio.subprocess.Process]) -> None:
    try:
        process = await spawn
    except OSError:
        return
    if process.returncode is None:
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()


async def _run_head(
    settings: Settings, audio: Path, model_dir: Path, variant: str, output: Path,
) -> tuple[dict[str, str | float], float]:
    argv = build_compare_argv(settings, audio, model_dir, variant, output)
    env = _cli_env()
    started = time.perf_counter()
    spawn = asyncio.create_task(asyncio.create_subprocess_exec(
        *argv, env=env, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    ))
    process = None
    try:
        process = await asyncio.shield(spawn)
        if (code := await process.wait()) != 0:
            LOGGER.warning("comparison CLI failed variant=%s exit_code=%d", variant, code)
            raise ValueError("gigastt transcribe failed")
        elapsed = round(time.perf_counter() - started, 3)
    finally:
        # Отмена возможна между запуском процесса и получением объекта Process.
        if process is None or process.returncode is None:
            await wait_uninterrupted(asyncio.create_task(_kill_and_reap(spawn)))

    payload = json.loads(output.read_bytes())
    text = payload.get("text") if isinstance(payload, dict) else None
    duration = payload.get("duration") if isinstance(payload, dict) else None
    if (
        not isinstance(text, str) or type(duration) not in (int, float)
        or not math.isfinite(duration) or duration < 0
    ):
        raise ValueError("invalid gigastt export")
    return {"variant": variant, "text": text, "elapsed": elapsed}, float(duration)


def _copy_audio(upload: UploadFile, audio: Path) -> None:
    with audio.open("wb") as target:
        shutil.copyfileobj(upload.file, target, length=1024 * 1024)


def _estimate_audio_seconds(audio: Path) -> float | None:
    # Читаем ограниченный фрагмент для оценки. Распознавание принимает исходный файл.
    limit = 2 * 1024 * 1024
    with audio.open("rb") as source:
        prefix = source.read(limit + 1)
    with suppress(EOFError, wave.Error):
        with wave.open(io.BytesIO(prefix), "rb") as wav:
            if wav.getframerate() > 0:
                return wav.getnframes() / wav.getframerate()
    return webm_duration_seconds(prefix) if len(prefix) <= limit else None


async def _prepare_pair(audio: Path, variants: tuple[str, str]) -> float | None:
    limits = [limit for variant in variants if (limit := comparison_audio_limit(variant)) is not None]
    if not limits:
        return await wait_uninterrupted(asyncio.create_task(asyncio.to_thread(_estimate_audio_seconds, audio)))

    limit = min(limits)
    wav = audio.with_suffix(".wav")
    spawn = asyncio.create_task(asyncio.create_subprocess_exec(
        *decode_command(audio, wav, limit), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    ))
    try:
        async with asyncio.timeout(90):
            process = await asyncio.shield(spawn)
            if await process.wait() != 0:
                raise ApiError(400, "Не удалось прочитать аудиофайл.", "invalid_audio")
        duration = decoded_duration(wav, limit)
    finally:
        await wait_uninterrupted(asyncio.create_task(_kill_and_reap(spawn)))
    if all(HEADS[variant].runtime != "whisper" for variant in variants):
        wav.unlink()
    return duration


async def _compare_alternate(
    settings: Settings, audio: Path, variant: str,
) -> tuple[dict[str, str | float], float]:
    process = EngineProcess(settings, on_exit=lambda code: LOGGER.warning(
        "comparison worker exited variant=%s exit_code=%d", variant, code,
    ), comparison_dir=audio.parent)
    started = time.perf_counter()
    spawn = asyncio.create_task(process.start(EngineConfig(variant=variant)))
    try:
        await asyncio.shield(spawn)
        await process.wait_healthy(timeout=90)
        upload_path = audio.with_suffix(".wav") if HEADS[variant].runtime == "whisper" else audio
        async with httpx.AsyncClient(timeout=None, trust_env=False) as client:
            with upload_path.open("rb") as source:
                response = await client.post(
                    f"{process.base_url}/v1/audio/transcriptions",
                    data={"response_format": "verbose_json"},
                    files={"file": (upload_path.name, source, "application/octet-stream")},
                )
            if response.status_code == 400:
                raise ApiError(400, "Движок не смог прочитать аудиофайл.", "invalid_audio")
            if response.status_code == 413:
                try:
                    error = response.json().get("error")
                except (ValueError, AttributeError):
                    error = None
                limit = comparison_audio_limit(variant)
                if limit is not None and isinstance(error, dict) and error.get("code") == "audio_too_long":
                    raise _alternate_duration_limit(limit)
                raise ApiError(413, "Файл превышает лимит движка.", "compare_audio_limit")
            response.raise_for_status()
            body = response.json()
        duration = float(body["duration"])
        text = body["text"]
        if not math.isfinite(duration) or duration < 0 or not isinstance(text, str):
            raise ValueError("invalid transcription")
        return {"variant": variant, "text": text, "elapsed": round(time.perf_counter() - started, 3)}, duration
    finally:
        try:
            with suppress(OSError, EngineStartupError):
                await wait_uninterrupted(spawn)
        finally:
            await process.stop(timeout=3)


def _alternate_duration_limit(limit: int) -> ApiError:
    return ApiError(413, f"Длительность записи превышает допустимый предел ({limit // 60} мин). "
                    "Выберите более короткий фрагмент.", "audio_too_long")


async def _run_comparison(
    settings: Settings, upload: UploadFile, a: str, b: str, progress: _Progress, metrics: Metrics,
) -> dict[str, Any]:
    try:
        alternate = any(HEADS[variant].runtime != "gigastt" for variant in (a, b))
        async with asyncio.timeout(ALTERNATE_COMPARE_TIMEOUT if alternate else COMPARE_TIMEOUT):
            source = settings.model_dir.resolve()
            root = _temp_root(settings)
            root.mkdir(mode=0o700, exist_ok=True)
            _is_private_root(root)
            with tempfile.TemporaryDirectory(dir=root) as temp:
                audio = Path(temp) / "audio"
                await wait_uninterrupted(asyncio.create_task(asyncio.to_thread(_copy_audio, upload, audio)))
                await upload.close()
                results = []
                audio_seconds = None
                variants = (a, b)
                estimated_seconds = await _prepare_pair(audio, variants)
                for index, variant in enumerate(variants):
                    progress.running(index, variant, metrics.estimate_comparison(variant, audio_seconds or estimated_seconds))
                    LOGGER.info("comparison model started variant=%s index=%d", variant, index)
                    if HEADS[variant].runtime != "gigastt":
                        result, duration = await _compare_alternate(settings, audio, variant)
                    else:
                        with tempfile.TemporaryDirectory(dir=temp) as work:
                            model_dir = Path(work) / "models"
                            _stage_head(head_directory(variant, source), model_dir, variant)
                            result, duration = await _run_head(
                                settings, audio, model_dir, variant, Path(work) / "result.json",
                            )
                    results.append(result)
                    metrics.record_comparison(variant, duration, result["elapsed"])
                    if audio_seconds is None:
                        audio_seconds = duration
                return {"results": results, "audio_seconds": audio_seconds}
    except TimeoutError:
        raise ApiError(504, "Сравнение не завершилось вовремя.", "compare_timeout", "server_error") from None
    except (OSError, ValueError, OverflowError, KeyError, TypeError, httpx.HTTPError, EngineStartupError) as exc:
        LOGGER.warning("comparison inference failed error_type=%s", type(exc).__name__)
        raise ApiError(502, "Не удалось сравнить модели.", "compare_engine_error", "server_error") from None


async def _wait_for_disconnect(receive: Receive) -> None:
    while (await receive())["type"] != "http.disconnect":
        pass


async def _cancel_task(task: asyncio.Task) -> None:
    if not task.done():
        task.cancel()
    await wait_uninterrupted(asyncio.gather(task, return_exceptions=True))


async def _while_connected[T](operation: Coroutine[Any, Any, T], receive: Receive) -> T:
    work = asyncio.create_task(operation)
    disconnect = asyncio.create_task(_wait_for_disconnect(receive))
    try:
        done, _ = await asyncio.wait((work, disconnect), return_when=asyncio.FIRST_COMPLETED)
        if work in done:
            return work.result()
        disconnect.result()
        raise _disconnected()
    finally:
        for task in (work, disconnect):
            if not task.done():
                task.cancel()
        await wait_uninterrupted(asyncio.gather(work, disconnect, return_exceptions=True))


async def _comparison_slot(request: Request) -> AsyncIterator[tuple[AsyncExitStack, int]]:
    supervisor = request.app.state.supervisor
    if not supervisor.compare_enabled:
        raise _disabled()
    epoch = supervisor.compare_epoch
    if not supervisor.comparison_allowed:
        raise _engine_busy()
    lock: asyncio.Lock = request.app.state.compare_lock
    if lock.locked():
        raise ApiError(409, "Сравнение уже выполняется.", "compare_busy")
    async with lock, AsyncExitStack() as stack:
        yield stack, epoch


def _reject_running_engine(request: Request, a: str, b: str) -> None:
    settings: Settings = request.app.state.settings
    current = request.app.state.supervisor.current
    if current and (settings.compare_single_engine or any(
        HEADS[variant].runtime != "gigastt" for variant in (a, b, current.variant)
    )):
        raise ApiError(409, "Сначала остановите рабочий движок.", "compare_stop_engine")


async def _result(work: asyncio.Task) -> dict[str, Any]:
    try:
        # Отмена соединения обрабатывается в `_comparison_slot`, в порядке stack.
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        if not work.cancelled():
            raise
        raise ApiError(409, "Сравнение прервано для запуска движка.", "compare_preempted") from None


async def _tracked_comparison(
    settings: Settings, upload: UploadFile, a: str, b: str, progress: _Progress, metrics: Metrics, journal: EventJournal,
) -> dict[str, Any]:
    operation_id = uuid4()
    journal.record("compare.started", operation_id, variant_a=a, variant_b=b)
    LOGGER.info("comparison started variants=%s,%s", a, b)

    def record(code: str, **params: object) -> None:
        journal.record(code, operation_id, variant_a=a, variant_b=b, variant=progress.current.variant,
                       elapsed_ms=round((time.monotonic() - progress.started) * 1000), **params)

    try:
        outcome = await _run_comparison(settings, upload, a, b, progress, metrics)
    except ApiError as exc:
        record("compare.failed", reason=exc.code)
        LOGGER.warning("comparison failed variants=%s,%s variant=%s code=%s", a, b, progress.current.variant, exc.code)
        raise
    except asyncio.CancelledError:
        record("compare.cancelled")
        LOGGER.info("comparison cancelled variants=%s,%s variant=%s", a, b, progress.current.variant)
        raise
    except Exception as exc:
        # Не записываем исключение стороннего движка: там могут быть данные записи.
        record("compare.failed", reason="compare_engine_error")
        LOGGER.error("comparison failed variants=%s,%s error_type=%s", a, b, type(exc).__name__)
        raise ApiError(502, "Не удалось сравнить модели.", "compare_engine_error", "server_error") from None
    record("compare.done")
    LOGGER.info("comparison finished variants=%s,%s elapsed=%.3f", a, b, time.monotonic() - progress.started)
    return outcome


async def _stream_frames(work: asyncio.Task, progress: _Progress) -> AsyncIterator[bytes]:
    def frame(payload: dict[str, Any]) -> bytes:
        return (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode()

    while not work.done() or not progress.pending.empty():
        if not progress.pending.empty():
            stage = progress.pending.get_nowait()
        else:
            ready = asyncio.create_task(progress.pending.get())
            try:
                done, _ = await asyncio.wait((work, ready), timeout=HEARTBEAT_SECONDS,
                                             return_when=asyncio.FIRST_COMPLETED)
                if ready in done:
                    stage = ready.result()
                elif work in done:
                    continue
                else:
                    stage = progress.current
            finally:
                await _cancel_task(ready)
        yield frame(progress.frame(stage))

    try:
        result = await _result(work)
        yield frame({"type": "result", "elapsed_seconds": round(time.monotonic() - progress.started, 1), **result})
    except ApiError as exc:
        current = progress.current
        yield frame({
            "type": "error", "status": exc.status, "model_index": current.model_index, "variant": current.variant,
            "elapsed_seconds": round(time.monotonic() - progress.started, 1),
            "error": {"message": exc.message, "type": exc.type, "param": exc.param, "code": exc.code},
        })


class _ComparisonResponse(StreamingResponse):
    def __init__(self, work: asyncio.Task, progress: _Progress) -> None:
        self.frames = _stream_frames(work, progress)
        super().__init__(self.frames, media_type=STREAM_MEDIA_TYPE, headers={
            "Cache-Control": "no-store, no-transform", "Vary": "Accept", "X-Accel-Buffering": "no",
        })

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Слушаем disconnect независимо от версии ASGI. На соединении всегда один читатель.
        async with aclosing(self.frames):
            try:
                await _while_connected(self.stream_response(send), receive)
            except OSError:
                return
            except ApiError as exc:
                if exc.code != "compare_disconnected":
                    raise


@router.post("/compare", response_model=None)
async def compare_models(
    request: Request,
    slot: Annotated[tuple[AsyncExitStack, int], Depends(_comparison_slot, scope="request")],
) -> dict[str, Any] | StreamingResponse:
    """Сравнить две головы из multipart. `Accept: application/x-ndjson` включает ход работы.

    `elapsed` включает старт изолированной модели, декодирование и распознавание.
    Передача файла и подготовка временного каталога не входят в замер.
    """
    stack, epoch = slot
    settings: Settings = request.app.state.settings
    supervisor = request.app.state.supervisor
    upload, fields = await _read_audio(request, stack)
    if not supervisor.compare_enabled or supervisor.compare_epoch != epoch:
        raise _disabled()
    a, b = fields.get("variant_a", ""), fields.get("variant_b", "")
    if not a or not b:
        raise ApiError(400, "Укажите обе модели.", "compare_missing_variant")
    if not isinstance(a, str) or not isinstance(b, str) or a not in HEADS or b not in HEADS:
        raise ApiError(400, "Неизвестная модель для сравнения.", "compare_unknown_variant")
    if a == b:
        raise ApiError(400, "Выберите разные модели.", "compare_same_variant")
    if not all(runtime_available(settings, variant) for variant in (a, b)):
        raise ApiError(409, "Движок выбранной модели не установлен.", "runtime_unavailable")
    if upload.size == 0:
        raise ApiError(400, "Аудиофайл пуст.", "compare_empty_file")
    if not supervisor.comparison_allowed:
        raise _engine_busy()
    _reject_running_engine(request, a, b)
    if not all(is_downloaded(variant, settings.model_dir.resolve()) for variant in (a, b)):
        raise ApiError(409, "Сначала скачайте обе модели.", "compare_model_not_downloaded")

    progress = _Progress()
    work = supervisor.begin_comparison(lambda: _tracked_comparison(
        settings, upload, a, b, progress, request.app.state.metrics, supervisor.journal,
    ))
    if work is None:
        raise _engine_busy()
    stack.push_async_callback(_cancel_task, work)
    if request.headers.get("accept", "").strip().lower() == STREAM_MEDIA_TYPE:
        return _ComparisonResponse(work, progress)
    return await _while_connected(_result(work), request.receive)
