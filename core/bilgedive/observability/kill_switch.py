"""Windows RegisterHotKey tabanlı global acil durdurma (Ctrl+Alt+K)."""

from __future__ import annotations

import asyncio
import ctypes
import sys
import threading
from ctypes import wintypes
from typing import Callable

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
VK_K = 0x4B


class WindowsKillSwitch:
    """Bağımsız Win32 mesaj döngüsüyle çalışan global acil durdurma."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop | None = None,
        kill_event: asyncio.Event | None = None,
        modifiers: int = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT,
        vk_code: int = VK_K,
        hotkey_id: int = 1,
        on_trigger: Callable[[], None] | None = None,
    ) -> None:
        self.loop = loop
        self.kill_event = kill_event
        self.modifiers = modifiers
        self.vk_code = vk_code
        self.hotkey_id = hotkey_id
        self.on_trigger = on_trigger

        self._thread: threading.Thread | None = None
        self._win_thread_id: int | None = None
        self._ready = threading.Event()
        self._register_error: str | None = None
        self._registered = False

    @property
    def is_active(self) -> bool:
        if sys.platform != "win32":
            return True
        return self._registered and self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if sys.platform != "win32":
            return
        if self._thread is not None and self._thread.is_alive():
            return

        self._ready.clear()
        self._register_error = None
        self._registered = False
        self._thread = threading.Thread(
            target=self._run_message_loop,
            name="bilgedive-kill-switch",
            daemon=True,
        )
        self._thread.start()
        if not self._ready.wait(timeout=2.0):
            raise RuntimeError("Acil durdurma kısayol iş parçacığı zaman aşımına uğradı.")

        if self._register_error:
            raise RuntimeError(self._register_error)

    def stop(self) -> None:
        if sys.platform != "win32" or self._thread is None:
            return
        if self._win_thread_id is not None:
            ctypes.windll.user32.PostThreadMessageW(self._win_thread_id, WM_QUIT, 0, 0)
        self._thread.join(timeout=2.0)
        self._thread = None
        self._win_thread_id = None
        self._registered = False

    def _dispatch_trigger(self) -> None:
        if self.loop is not None and not self.loop.is_closed():
            if self.kill_event is not None:
                self.loop.call_soon_threadsafe(self.kill_event.set)
            if self.on_trigger is not None:
                self.loop.call_soon_threadsafe(self.on_trigger)
        else:
            if self.kill_event is not None:
                self.kill_event.set()
            if self.on_trigger is not None:
                self.on_trigger()

    def _run_message_loop(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.windll.kernel32
        self._win_thread_id = int(kernel32.GetCurrentThreadId())

        ok = user32.RegisterHotKey(None, self.hotkey_id, self.modifiers, self.vk_code)
        if not ok:
            err_code = ctypes.get_last_error()
            self._register_error = f"RegisterHotKey başarısız (Win32 hata: {err_code})."
            self._ready.set()
            return

        self._registered = True
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == self.hotkey_id:
                    self._dispatch_trigger()
        finally:
            self._registered = False
            user32.UnregisterHotKey(None, self.hotkey_id)
