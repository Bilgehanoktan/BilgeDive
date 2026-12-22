"""Bas-Konuş (Ctrl+Alt+Space) + VAD + faster-whisper (RAM-only, RTX 4070 / CPU uyumlu)."""

from __future__ import annotations

import ctypes
import importlib.util
import logging
import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)

VK_CONTROL = 0x11
VK_MENU = 0x12
VK_SPACE = 0x20

_CUDA_DLL_HANDLES: list[Any] = []
_REGISTERED_CUDA_DLL_DIRS: set[str] = set()
_CUDA_ERROR_MARKERS = ("cublas", "cudnn", "cudart", "cuda", ".dll", "cannot be loaded", "out of memory")


def _register_windows_cuda_dll_dirs() -> list[str]:
    """Windows'ta mevcut CUDA 12 DLL dizinlerini (venv nvidia.*, Ollama cuda_v12, CUDA_PATH) ekler."""
    if sys.platform != "win32":
        return []

    candidates: list[Path] = []
    for pkg in ("nvidia.cublas", "nvidia.cudnn", "nvidia.cuda_runtime"):
        try:
            spec = importlib.util.find_spec(pkg)
            if spec and spec.submodule_search_locations:
                for loc in spec.submodule_search_locations:
                    candidates.append(Path(loc) / "bin")
        except Exception:
            continue

    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if local_app_data:
        candidates.append(Path(local_app_data) / "Programs" / "Ollama" / "lib" / "ollama" / "cuda_v12")

    cuda_path = os.environ.get("CUDA_PATH", "")
    if cuda_path:
        candidates.append(Path(cuda_path) / "bin")

    added: list[str] = []
    current_path = os.environ.get("PATH", "")
    path_parts = {os.path.normcase(os.path.normpath(p)) for p in current_path.split(os.pathsep) if p}
    path_changed = False
    for directory in candidates:
        if not directory.is_dir():
            continue
        dir_str = str(directory)
        norm_key = os.path.normcase(os.path.normpath(dir_str))
        if norm_key in _REGISTERED_CUDA_DLL_DIRS:
            continue
        _REGISTERED_CUDA_DLL_DIRS.add(norm_key)
        try:
            if hasattr(os, "add_dll_directory"):
                _CUDA_DLL_HANDLES.append(os.add_dll_directory(dir_str))
        except OSError:
            pass
        if norm_key not in path_parts:
            current_path = dir_str + os.pathsep + current_path if current_path else dir_str
            path_parts.add(norm_key)
            path_changed = True
        added.append(dir_str)
    if path_changed:
        os.environ["PATH"] = current_path
    return added


def _can_load_cuda12_runtime() -> bool:
    """Windows'ta cublas64_12.dll yüklenebiliyor mu doğrular."""
    if sys.platform != "win32":
        return True
    _register_windows_cuda_dll_dirs()
    try:
        ctypes.WinDLL("cublas64_12.dll")
        return True
    except OSError:
        return False


def _is_cuda_runtime_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(marker in msg for marker in _CUDA_ERROR_MARKERS)


@dataclass(slots=True)
class VoiceConfig:
    model_size: str = "small"
    language: str = "tr"
    device: str = "auto"        # auto | cuda | cpu
    compute_type: str = "auto"  # auto | float16 | int8
    sample_rate: int = 16000
    channels: int = 1
    rms_speech_threshold: float = 0.008
    min_speech_sec: float = 0.25
    max_record_sec: float = 20.0
    ptt_vkeys: tuple[int, ...] = (VK_CONTROL, VK_MENU, VK_SPACE)


def trim_silence_energy(
    audio: np.ndarray,
    sample_rate: int = 16000,
    rms_threshold: float = 0.008,
    frame_ms: int = 30,
) -> np.ndarray:
    """Saf NumPy enerji tabanlı VAD kırpıcı (diske yazmadan RAM üzerinde çalışır)."""
    if audio.size == 0:
        return audio
    frame_len = max(1, int(sample_rate * frame_ms / 1000))
    n_frames = len(audio) // frame_len
    if n_frames == 0:
        return audio
    trimmed = audio[: n_frames * frame_len].reshape(n_frames, frame_len)
    rms = np.sqrt(np.mean(trimmed * trimmed, axis=1))
    voiced = np.where(rms >= rms_threshold)[0]
    if voiced.size == 0:
        return np.array([], dtype=np.float32)
    start_idx = max(0, int(voiced[0]) - 2) * frame_len
    end_idx = min(len(audio), (int(voiced[-1]) + 3) * frame_len)
    return audio[start_idx:end_idx].copy()


class VoicePushToTalkController(QObject):
    """RAM-only yerel sesli komut denetleyicisi: diske kesinlikle ses kaydı bırakmaz."""

    listening_changed = Signal(bool)
    transcribing_changed = Signal(bool)
    transcript_ready = Signal(str)
    voice_error = Signal(str)

    def __init__(self, config: VoiceConfig | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.config = config or VoiceConfig()
        self._stop_event = threading.Event()
        self._ui_pressed = threading.Event()
        self._poll_thread: threading.Thread | None = None
        self._stream: Any = None

        self._audio_lock = threading.Lock()
        self._chunks: list[np.ndarray] = []
        self._is_recording = False
        self._is_transcribing = threading.Event()
        self._record_started_at = 0.0
        self._last_status_log_at = 0.0
        self._suppressed_status_count = 0
        self._status_log_interval_sec = 5.0

        self._whisper_model: Any = None
        self._active_device: str | None = None
        self._cuda_failed = False
        self._model_lock = threading.Lock()

    def start(self) -> None:
        if sys.platform != "win32":
            return
        if self._poll_thread is not None and self._poll_thread.is_alive():
            return
        self._stop_event.clear()
        self._poll_thread = threading.Thread(
            target=self._hotkey_poll_loop, name="bilgedive-voice-ptt", daemon=True
        )
        self._poll_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._ui_pressed.clear()
        self._abort_stream()
        if self._poll_thread is not None:
            self._poll_thread.join(timeout=2.0)
            self._poll_thread = None
    def set_ui_pressed(self, pressed: bool) -> None:
        self._ui_pressed.set() if pressed else self._ui_pressed.clear()

    def _is_ptt_pressed(self) -> bool:
        user32 = ctypes.windll.user32
        return all((user32.GetAsyncKeyState(vk) & 0x8000) != 0 for vk in self.config.ptt_vkeys)

    def _hotkey_poll_loop(self) -> None:
        was_pressed = False
        while not self._stop_event.is_set():
            pressed = self._is_ptt_pressed() or self._ui_pressed.is_set()
            if pressed and not was_pressed and not self._is_transcribing.is_set():
                self._start_recording()
            elif self._is_recording:
                elapsed = time.monotonic() - self._record_started_at
                if not pressed or elapsed >= self.config.max_record_sec:
                    self._stop_recording_and_transcribe()
            was_pressed = pressed
            time.sleep(0.03)

    def _audio_callback(self, indata: np.ndarray, _frames: int, _time_info: Any, status: Any) -> None:
        if status:
            now = time.monotonic()
            if now - self._last_status_log_at >= self._status_log_interval_sec:
                suppressed = self._suppressed_status_count
                self._suppressed_status_count = 0
                self._last_status_log_at = now
                if suppressed:
                    logger.warning("Ses akışı durum uyarısı: %s (+%d bastırıldı)", status, suppressed)
                else:
                    logger.warning("Ses akışı durum uyarısı: %s", status)
            else:
                self._suppressed_status_count += 1
            return
        with self._audio_lock:
            if self._is_recording:
                self._chunks.append(indata[:, 0].copy())

    def _start_recording(self) -> None:
        try:
            import sounddevice as sd

            with self._audio_lock:
                self._chunks.clear()
                self._is_recording = True
            self._record_started_at = time.monotonic()
            self._stream = sd.InputStream(
                samplerate=self.config.sample_rate,
                channels=self.config.channels,
                dtype="float32",
                blocksize=512,
                callback=self._audio_callback,
            )
            self._stream.start()
            self.listening_changed.emit(True)
        except Exception as exc:
            self._abort_stream()
            self.voice_error.emit(f"Mikrofon açılamadı: {exc}")

    def _abort_stream(self) -> None:
        with self._audio_lock:
            self._is_recording = False
            for c in self._chunks:
                c.fill(0.0)
            self._chunks.clear()
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def _stop_recording_and_transcribe(self) -> None:
        with self._audio_lock:
            self._is_recording = False
            chunks = self._chunks
            self._chunks = []

        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

        self.listening_changed.emit(False)
        if not chunks:
            return

        audio = np.concatenate(chunks, axis=0)
        for c in chunks:
            c.fill(0.0)
        chunks.clear()

        if len(audio) < int(self.config.sample_rate * self.config.min_speech_sec):
            audio.fill(0.0)
            return

        self._is_transcribing.set()
        self.transcribing_changed.emit(True)
        threading.Thread(
            target=self._process_audio_worker,
            args=(audio,),
            name="bilgedive-voice-stt",
            daemon=True,
        ).start()

    def _resolve_device_and_compute(self, force_cpu: bool = False) -> tuple[str, str]:
        if force_cpu or self._cuda_failed:
            return "cpu", "int8"

        device = self.config.device
        compute = self.config.compute_type
        if device == "auto":
            device = "cpu"
            compute = "int8"
            try:
                import ctranslate2

                if ctranslate2.get_cuda_device_count() > 0 and _can_load_cuda12_runtime():
                    device = "cuda"
                    compute = "float16"
            except Exception:
                pass
        elif device == "cuda":
            _register_windows_cuda_dll_dirs()
            if compute == "auto":
                compute = "float16"
        elif device == "cpu" and compute == "auto":
            compute = "int8"
        return device, compute

    def _ensure_model_loaded(self, force_cpu: bool = False) -> None:
        with self._model_lock:
            if self._whisper_model is not None and not (force_cpu and self._active_device != "cpu"):
                return
            from faster_whisper import WhisperModel

            device, compute = self._resolve_device_and_compute(force_cpu=force_cpu)
            try:
                self._whisper_model = WhisperModel(
                    self.config.model_size,
                    device=device,
                    compute_type=compute,
                )
                self._active_device = device
            except Exception as exc:
                if device != "cpu" and _is_cuda_runtime_error(exc):
                    self._cuda_failed = True
                    self._whisper_model = WhisperModel(
                        self.config.model_size,
                        device="cpu",
                        compute_type="int8",
                    )
                    self._active_device = "cpu"
                else:
                    raise

    def _transcribe_speech(self, speech_audio: np.ndarray) -> str:
        self._ensure_model_loaded()
        try:
            segments, _ = self._whisper_model.transcribe(
                speech_audio,
                language=self.config.language,
                vad_filter=True,
            )
            return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
        except Exception as exc:
            if self._active_device != "cpu" and _is_cuda_runtime_error(exc):
                with self._model_lock:
                    self._cuda_failed = True
                    self._whisper_model = None
                    self._active_device = None
                self._ensure_model_loaded(force_cpu=True)
                segments, _ = self._whisper_model.transcribe(
                    speech_audio,
                    language=self.config.language,
                    vad_filter=True,
                )
                return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
            raise

    def _process_audio_worker(self, audio: np.ndarray) -> None:
        speech_audio: np.ndarray | None = None
        try:
            speech_audio = trim_silence_energy(
                audio,
                sample_rate=self.config.sample_rate,
                rms_threshold=self.config.rms_speech_threshold,
            )
            if speech_audio.size == 0:
                return

            text = self._transcribe_speech(speech_audio)
            if text:
                self.transcript_ready.emit(text)
        except Exception as exc:
            self.voice_error.emit(f"Ses çözümleme hatası: {exc}")
        finally:
            audio.fill(0.0)
            if speech_audio is not None:
                speech_audio.fill(0.0)
            self._is_transcribing.clear()
            self.transcribing_changed.emit(False)
