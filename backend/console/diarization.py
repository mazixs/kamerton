"""Выбор диаризатора и инференс pyannote с TitaNet через sherpa-onnx."""

import wave
from importlib.util import find_spec
from pathlib import Path

from starlette.datastructures import FormData

from .catalog import has_weight
from .downloader import matches_asset
from .errors import ApiError
from .model_assets import Asset, DIARIZATION, PYANNOTE_SEGMENTATION, TITANET_SMALL


DEFAULT_DIARIZER = "nemotron-3"
EXPERIMENTAL_DIARIZER = "pyannote-titanet"
DIARIZERS = {
    DEFAULT_DIARIZER: (DIARIZATION,),
    EXPERIMENTAL_DIARIZER: (PYANNOTE_SEGMENTATION, TITANET_SMALL),
}
DIARIZATION_RUNTIMES = {"parakeet", "sherpa"}


def resolve_diarizer(value: object) -> str:
    if not isinstance(value, str) or value not in DIARIZERS:
        raise ApiError(400, "Неизвестный диаризатор.", "invalid_diarizer", param="diarizer")
    return value


def requested_diarizer(form: FormData) -> str | None:
    values = form.getlist("diarizer")
    if len(values) > 1:
        raise ApiError(400, "Передайте один ID диаризатора.", "invalid_diarizer", param="diarizer")
    return resolve_diarizer(values[0]) if values else None


def has_sherpa_diarization() -> bool:
    return all(find_spec(name) is not None for name in ("sherpa_onnx", "numpy"))


def targets_for(directory: Path, diarizer: str) -> list[tuple[Path, Asset]]:
    # Сохраняем путь Nemotron для уже скачанных весов.
    if diarizer != DEFAULT_DIARIZER:
        directory = directory / "diarizers" / diarizer
    return [(directory, asset) for asset in DIARIZERS[diarizer]]


def weights_present(directory: Path, diarizer: str) -> bool:
    return all(has_weight(target / asset.name, asset.size) for target, asset in targets_for(directory, diarizer))


def diarize_pyannote(directory: Path, wav: Path) -> list[dict[str, int | float]]:
    import numpy as np
    import sherpa_onnx

    paths = []
    for target, asset in targets_for(directory, EXPERIMENTAL_DIARIZER):
        path = target / asset.name
        try:
            verified = matches_asset(path, asset.size, asset.sha256)
        except OSError:
            verified = False
        if not verified:
            raise ApiError(409, "Веса диаризатора повреждены. Скачайте их заново в разделе моделей.",
                           "diarization_weights_invalid")
        paths.append(path)
    segmentation, embedding = paths
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(segmentation)),
            num_threads=1,
            provider="cpu",
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(embedding), num_threads=1, provider="cpu",
        ),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=-1, threshold=0.45),
        min_duration_on=0.3,
        min_duration_off=0.5,
    )
    if not config.validate():
        raise RuntimeError("Не удалось настроить диаризатор.")
    diarizer = sherpa_onnx.OfflineSpeakerDiarization(config)
    # decode_audio уже привел файл к mono PCM16 LE, 16 кГц.
    with wave.open(str(wav), "rb") as audio:
        samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").astype(np.float32)
        duration = audio.getnframes() / audio.getframerate()
    samples *= 1 / 32768
    timeline = []
    speakers = {}
    for segment in diarizer.process(samples).sort_by_start_time():
        start, end = max(0.0, segment.start), min(duration, segment.end)
        if start < end:
            speaker = speakers.setdefault(segment.speaker, len(speakers))
            timeline.append({"start": start, "end": end, "speaker": speaker})
    return timeline
