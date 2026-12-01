import httpx

from conftest import wav_bytes
from console.diarization import EXPERIMENTAL_DIARIZER
from console.parakeet_worker import create_worker, ctc_words, speaker_utterances
from console.settings import Settings


def test_diarization_reads_native_words_and_groups_adjacent_turns():
    words = [
        {"w": "Один", "start": 0.1, "end": 0.4},
        {"w": "два.", "start": 0.5, "end": 0.7},
        {"w": "Три.", "start": 0.95, "end": 1.2},
        {"word": "Дальше.", "start": 2.0, "end": 2.2},
    ]
    timeline = [
        {"speaker": 0, "start": 0.0, "end": 1.0},
        {"speaker": 1, "start": 0.9, "end": 1.5},
    ]
    segments = speaker_utterances(words, timeline)
    assert [(segment["speaker"], segment["text"]) for segment in segments] == [
        ("speaker_1", "Один два."),
        ("speaker_2", "Три."),
        ("unknown", "Дальше."),
    ]
    assert segments[0]["end"] == 0.7


def test_t_one_groups_timed_letters_and_clips_padding():
    words = ctc_words(["д", "а", " ", "н", "е", "т"], [0.1, 0.2, 0.3, 0.5, 0.6, 0.7], 0.75)
    assert [(word["word"], word["start"]) for word in words] == [("да", 0.1), ("нет", 0.5)]
    assert words[-1]["end"] == 0.75


async def test_worker_selects_requested_diarizer_and_preserves_overlapping_intervals(tmp_path, monkeypatch):
    calls = []

    class Engine:
        directory = tmp_path
        default_language = "ru"

        def recognize(self, wav, language):
            return {"text": "Один. Два.", "words": [
                {"word": "Один.", "start": 0.1, "end": 0.4},
                {"word": "Два.", "start": 0.8, "end": 1.1},
            ]}

        def diarize(self, wav):
            calls.append("native")
            return []

    timeline = [{"start": 0.0, "end": 0.7, "speaker": 0}, {"start": 0.6, "end": 1.5, "speaker": 1}]

    def pyannote(directory, wav):
        assert directory == tmp_path
        calls.append("pyannote")
        return timeline

    monkeypatch.setattr("console.parakeet_worker.diarize_pyannote", pyannote)
    monkeypatch.setattr("console.parakeet_worker.decode_audio", lambda *_, **__: 1.5)
    monkeypatch.setattr("console.parakeet_worker.has_sherpa_diarization", lambda: True)
    monkeypatch.setattr("console.parakeet_worker.weights_present", lambda *_: True)
    transport = httpx.ASGITransport(app=create_worker(Engine(), Settings(_env_file=None)))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        endpoint = "/v1/audio/transcriptions"
        files = {"file": ("test.wav", wav_bytes(), "audio/wav")}
        regular = await client.post(endpoint, files=files)
        assert regular.json() == {"text": "Один. Два."}
        request = {"response_format": "diarized_json"}
        old = await client.post(endpoint, data=request, files=files)
        assert old.status_code == 200 and "diarizer" not in old.json()
        selected = await client.post(endpoint, data={**request, "diarizer": EXPERIMENTAL_DIARIZER}, files=files)
        assert selected.status_code == 200
        assert selected.json()["diarizer"] == EXPERIMENTAL_DIARIZER
        assert selected.json()["speaker_segments"] == timeline
        assert [row["speaker"] for row in selected.json()["segments"]] == ["speaker_1", "speaker_2"]
        invalid = await client.post(endpoint, data={**request, "diarizer": "unknown"}, files=files)
        assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "invalid_diarizer"
    assert calls == ["native", "pyannote"]
