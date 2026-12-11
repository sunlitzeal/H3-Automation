"""Offline transcription for the audio requirements in a generated clip."""
from functools import lru_cache
from pathlib import Path
import sys
import threading


_lock = threading.Lock()


@lru_cache(maxsize=1)
def _model():
    root = Path(__file__).resolve().parents[1] / "qc_models"
    runtime = root / "runtime"
    if not (root / "whisper" / "model.bin").is_file():
        raise FileNotFoundError("本地 Whisper 语音模型未安装")
    if runtime.is_dir() and str(runtime) not in sys.path:
        sys.path.append(str(runtime))
    from faster_whisper import WhisperModel
    return WhisperModel(str(root / "whisper"), device="cpu", compute_type="int8",
                        local_files_only=True, cpu_threads=3)


@lru_cache(maxsize=1)
def _converter():
    from opencc import OpenCC
    return OpenCC("t2s")


def transcribe(path, language):
    """Return recognized words and timings, without conditioning on the expected lines."""
    from .qc_check import read_pcm

    pcm, error = read_pcm(path)
    if error:
        return []
    with _lock:
        segments, _ = _model().transcribe(
            pcm, language=language, condition_on_previous_text=False,
            beam_size=3, temperature=0.0, word_timestamps=True, vad_filter=False,
        )
        return [
            (word.start, word.end, _converter().convert(word.word))
            for segment in segments
            if segment.no_speech_prob < 0.7 and segment.avg_logprob >= -1.1
            for word in segment.words or ()
            if word.probability >= 0.2
        ]
