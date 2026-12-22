"""Windows odak/pencere kimliği (HWND), UWP gerçek uygulama çözümü ve UI Automation durum okuyucusu."""

from __future__ import annotations

import ctypes
import json
import subprocess
import sys
from ctypes import wintypes
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class ForegroundSnapshot:
    hwnd: int = 0
    title: str = ""
    process_name: str = ""
    real_app_name: str = ""
    focused_control: str = ""
    focused_control_type: str = ""
    active_tab: str = ""
    calculator_result: str = ""
    editor_text: str = ""
    explorer_location: str = ""

    @property
    def effective_app(self) -> str:
        return self.real_app_name or self.process_name

    def to_safe_dict(self) -> dict[str, Any]:
        d = asdict(self)
        # Uzun editör içeriğini log/özet için kısalt
        if len(d["editor_text"]) > 200:
            d["editor_text"] = d["editor_text"][:200] + "…"
        return d


def _pid_to_exe_name(pid: int) -> str:
    if sys.platform != "win32" or not pid:
        return ""
    try:
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not hproc:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = ctypes.c_ulong(len(buf))
            if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name
            if psapi.GetModuleBaseNameW(hproc, None, buf, len(buf)):
                return buf.value
        finally:
            kernel32.CloseHandle(hproc)
    except Exception:
        return ""
    return ""


def _resolve_uwp_real_app(hwnd: int, host_pid: int) -> str:
    """ApplicationFrameHost.exe altındaki gerçek UWP çocuk süreç adını (ör. CalculatorApp.exe) çözer."""
    if sys.platform != "win32" or not hwnd:
        return ""
    found_exe: list[str] = []
    try:
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(child_hwnd: int, _lparam: int) -> bool:
            cpid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(child_hwnd, ctypes.byref(cpid))
            if cpid.value and cpid.value != host_pid:
                exe = _pid_to_exe_name(int(cpid.value))
                if exe and exe.lower() != "applicationframehost.exe":
                    found_exe.append(exe)
                    return False
            return True

        user32.EnumChildWindows(hwnd, WNDENUMPROC(_cb), 0)
    except Exception:
        return ""
    return found_exe[0] if found_exe else ""


def get_window_info_by_hwnd(hwnd: int) -> ForegroundSnapshot:
    if sys.platform != "win32" or not hwnd:
        return ForegroundSnapshot()
    try:
        user32 = ctypes.windll.user32
        length = user32.GetWindowTextLengthW(hwnd)
        title_buf = ctypes.create_unicode_buffer(max(length + 1, 256))
        user32.GetWindowTextW(hwnd, title_buf, len(title_buf))
        title = title_buf.value

        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = _pid_to_exe_name(int(pid.value))
        real_app = proc_name
        if proc_name.lower() == "applicationframehost.exe":
            resolved = _resolve_uwp_real_app(hwnd, int(pid.value))
            if resolved:
                real_app = resolved

        return ForegroundSnapshot(
            hwnd=int(hwnd),
            title=title,
            process_name=proc_name,
            real_app_name=real_app,
        )
    except Exception:
        return ForegroundSnapshot()


def get_foreground_snapshot() -> ForegroundSnapshot:
    """Milisaniye düzeyinde aktif pencere HWND, başlık, süreç ve UWP gerçek uygulama bilgisini okur."""
    if sys.platform != "win32":
        return ForegroundSnapshot()
    try:
        hwnd = int(ctypes.windll.user32.GetForegroundWindow())
        return get_window_info_by_hwnd(hwnd)
    except Exception:
        return ForegroundSnapshot()


def list_visible_windows(title_contains: str = "") -> list[dict[str, Any]]:
    """Görünür üst düzey pencereleri listeler (belirsiz hedef tespiti için)."""
    if sys.platform != "win32":
        return []
    results: list[dict[str, Any]] = []
    needle = title_contains.replace("İ", "i").replace("I", "ı").lower().strip()
    try:
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            snap = get_window_info_by_hwnd(hwnd)
            if not snap.title.strip():
                return True
            if needle:
                t_norm = snap.title.replace("İ", "i").replace("I", "ı").lower()
                if needle not in t_norm:
                    return True
            results.append(
                {
                    "hwnd": snap.hwnd,
                    "title": snap.title,
                    "process_name": snap.process_name,
                    "real_app_name": snap.real_app_name,
                }
            )
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        return []
    return results


def focus_window_by_hwnd(hwnd: int) -> bool:
    """Belirli bir HWND penceresini öne getirir ve doğrular."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        SW_RESTORE = 9
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return int(user32.GetForegroundWindow()) == int(hwnd)
    except Exception:
        return False


def read_foreground_uia(hwnd: int | None = None, timeout_sec: float = 3.5) -> ForegroundSnapshot:
    """Windows yerleşik UIAutomationClient ile odaklanan kontrolü, Hesap Makinesi sonucunu, Not Defteri metnini ve Gezgin konumunu okur."""
    snap = get_window_info_by_hwnd(hwnd) if hwnd else get_foreground_snapshot()
    if sys.platform != "win32" or not snap.hwnd:
        return snap

    ps_script = f"""
$ErrorActionPreference = 'SilentlyContinue'
$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$out = @{{
    focused_control = ''
    focused_control_type = ''
    active_tab = ''
    calculator_result = ''
    editor_text = ''
    explorer_location = ''
}}
try {{
    $root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]{snap.hwnd})
    $focused = [System.Windows.Automation.AutomationElement]::FocusedElement
    if ($focused) {{
        $out.focused_control = [string]$focused.Current.Name
        $out.focused_control_type = [string]$focused.Current.ControlType.ProgrammaticName
    }}
    if ($root) {{
        $app = '{snap.effective_app.lower()}'
        if ($app -like '*calc*') {{
            $cond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::AutomationIdProperty, 'CalculatorResults')
            $resEl = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
            if ($resEl) {{
                $out.calculator_result = [string]$resEl.Current.Name
            }}
        }} elseif ($app -like '*notepad*') {{
            $tabCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::TabItem)
            $tabs = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $tabCond)
            foreach ($tb in $tabs) {{
                $selPat = $null
                if ($tb.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$selPat)) {{
                    if ($selPat.Current.IsSelected) {{
                        $out.active_tab = [string]$tb.Current.Name
                        break
                    }}
                }}
            }}
            $docCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Document)
            $docEl = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $docCond)
            if (-not $docEl) {{
                $editCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Edit)
                $docEl = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $editCond)
            }}
            if ($docEl) {{
                $txtPat = $null
                if ($docEl.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$txtPat)) {{
                    $txt = [string]$txtPat.DocumentRange.GetText(1000)
                    $out.editor_text = $txt
                }} else {{
                    $valPat = $null
                    if ($docEl.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$valPat)) {{
                        $out.editor_text = [string]$valPat.Current.Value
                    }}
                }}
            }}
        }} elseif ($app -like '*explorer*') {{
            $out.explorer_location = [string]$root.Current.Name
            $addrCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::AutomationIdProperty, 'PART_AutoSuggestBox')
            $addrEl = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $addrCond)
            if ($addrEl) {{
                $valPat = $null
                if ($addrEl.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$valPat)) {{
                    if ($valPat.Current.Value) {{ $out.explorer_location = [string]$valPat.Current.Value }}
                }}
            }}
        }}
    }}
}} catch {{}}
$out | ConvertTo-Json -Compress
"""
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw = res.stdout.strip()
        if raw:
            data = json.loads(raw)
            snap.focused_control = str(data.get("focused_control") or "")
            snap.focused_control_type = str(data.get("focused_control_type") or "")
            snap.active_tab = str(data.get("active_tab") or "")
            snap.calculator_result = str(data.get("calculator_result") or "")
            snap.editor_text = str(data.get("editor_text") or "")
            snap.explorer_location = str(data.get("explorer_location") or "")
    except Exception:
        pass
    return snap


def is_blank_document_title(title: str, active_tab: str = "") -> bool:
    """Pencere veya sekme başlığının yeni/boş belge (Adsız / Untitled) olup olmadığını kontrol eder."""
    combined = f"{active_tab} {title}".replace("İ", "i").replace("I", "ı").lower()
    if any(k in combined for k in ("adsız", "adsiz", "untitled")):
        return True
    return False


def is_named_file_title(title: str, active_tab: str = "") -> bool:
    """Başlık mevcut kayıtlı bir dosya adına (.txt, .md, .py, .docx vb.) işaret ediyor mu kontrol eder."""
    if is_blank_document_title(title, active_tab):
        return False
    combined = f"{active_tab} {title}".lower()
    return any(ext in combined for ext in (".txt", ".md", ".py", ".json", ".yaml", ".yml", ".csv", ".xlsx", ".docx", ".ini", ".log"))
