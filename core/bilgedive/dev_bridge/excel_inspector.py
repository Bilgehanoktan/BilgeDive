"""Açık Excel (.xlsx/.xlsm) çalışma kitabını salt-okunur ve geçici kopya üzerinden tüm sheetleriyle denetler."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS = {"m": _MAIN_NS}

_QUOTED_REF_RE = re.compile(r"'([^']+)'!\$?([A-Z]{1,3})\$?(\d+)(?::\$?([A-Z]{1,3})\$?(\d+))?")
_PLAIN_REF_RE = re.compile(r"(?<![A-Z0-9_'])([A-Za-z0-9_]+?)!\$?([A-Z]{1,3})\$?(\d+)(?::\$?([A-Z]{1,3})\$?(\d+))?")
_CELL_COL_RE = re.compile(r"^([A-Z]+)(\d+)$")


def _norm_tr(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower().replace("\u0307", "")


def _extract_path_from_cmdline(cmdline: str) -> Path | None:
    if not cmdline:
        return None
    for m in re.finditer(r'"([^"]+\.(?:xlsx|xlsm|xls))"', cmdline, flags=re.IGNORECASE):
        p = Path(m.group(1))
        if p.is_file():
            return p
    for m in re.finditer(r'([A-Za-z]:\\[^\s"]+\.(?:xlsx|xlsm|xls))', cmdline, flags=re.IGNORECASE):
        p = Path(m.group(1))
        if p.is_file():
            return p
    return None


def _find_by_window_title(win_titles: list[str]) -> Path | None:
    """COM/CommandLine boşsa Excel pencere başlığındaki dosya adını sık kullanılan klasörlerde arar."""
    names: list[str] = []
    for title in win_titles:
        m = re.search(r"([^\\/:*?\"<>|]+\.(?:xlsx|xlsm|xls))", title, flags=re.IGNORECASE)
        if m:
            names.append(m.group(1).strip())
    if not names:
        return None

    home = Path.home()
    search_roots = [
        home / "Downloads",
        home / "Desktop",
        home / "Documents",
        home / "AppData" / "Local" / "Temp" / "MicrosoftEdgeDownloads",
    ]
    for name in names:
        target_norm = _norm_tr(name)
        for root in search_roots:
            if not root.is_dir():
                continue
            direct = root / name
            if direct.is_file():
                return direct
            try:
                for p in root.rglob(f"*{Path(name).suffix}"):
                    if p.is_file() and _norm_tr(p.name) == target_norm:
                        return p
            except OSError:
                continue
    return None


def find_active_excel_path(active_window_title: str = "") -> Path | None:
    """Windows'ta açık Excel sürecinin (veya aktif pencere başlığındaki) çalışma kitabı yolunu bulur."""
    if sys.platform != "win32":
        return None

    # 1. Hızlı ve COM-bağımsız sorgu (Excel hücre düzenleme veya lisans uyarısı modundayken COM takılmaz)
    ps_fast = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false);"
        "$procs = Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'EXCEL*' };"
        "foreach ($p in $procs) { Write-Output ('CMD|' + $p.CommandLine) };"
        "foreach ($gp in (Get-Process EXCEL -ErrorAction SilentlyContinue)) { "
        "if ($gp.MainWindowTitle) { Write-Output ('WIN|' + $gp.MainWindowTitle) } }"
    )
    cmd_paths: list[Path] = []
    win_titles: list[str] = []
    if active_window_title:
        win_titles.append(active_window_title)

    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_fast],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for line in res.stdout.splitlines():
            if line.startswith("CMD|"):
                p = _extract_path_from_cmdline(line[4:])
                if p is not None and p not in cmd_paths:
                    cmd_paths.append(p)
            elif line.startswith("WIN|"):
                wt = line[4:].strip()
                if wt and wt not in win_titles:
                    win_titles.append(wt)
    except Exception:
        pass

    if cmd_paths:
        if active_window_title:
            title_lower = _norm_tr(active_window_title)
            for p in cmd_paths:
                if _norm_tr(p.stem) in title_lower or _norm_tr(p.name) in title_lower:
                    return p
        return cmd_paths[0]

    # 2. Pencere başlığından dosya adı eşleşmesi (anında, COM yok)
    by_title = _find_by_window_title(win_titles)
    if by_title is not None:
        return by_title

    # 3. Son çare: kısa zaman aşımılı Excel COM sorgusu
    ps_com = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false);"
        "try { "
        "$xl = [Runtime.InteropServices.Marshal]::GetActiveObject('Excel.Application'); "
        "if ($xl) { "
        "if ($xl.ActiveWorkbook -and $xl.ActiveWorkbook.FullName) { Write-Output ('COM|' + $xl.ActiveWorkbook.FullName) }; "
        "foreach ($wb in $xl.Workbooks) { if ($wb.FullName) { Write-Output ('COM|' + $wb.FullName) } } "
        "} "
        "} catch {}"
    )
    com_paths: list[Path] = []
    try:
        res_com = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_com],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2.5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for line in res_com.stdout.splitlines():
            if line.startswith("COM|"):
                p = Path(line[4:].strip())
                if p.is_file() and p not in com_paths:
                    com_paths.append(p)
    except Exception:
        pass

    if not com_paths:
        return None
    if active_window_title:
        title_lower = _norm_tr(active_window_title)
        for p in com_paths:
            if _norm_tr(p.stem) in title_lower or _norm_tr(p.name) in title_lower:
                return p
    return com_paths[0]


def _col_to_index(col: str) -> int:
    idx = 0
    for ch in col.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx


def _parse_cell_value(c_el: ET.Element, sst: list[str]) -> tuple[str, str | None, bool]:
    t = c_el.attrib.get("t", "")
    v_el = c_el.find("m:v", _NS)
    f_el = c_el.find("m:f", _NS)
    formula = f_el.text.strip() if (f_el is not None and f_el.text) else None

    raw_val = v_el.text if (v_el is not None and v_el.text is not None) else ""
    if t == "s" and raw_val.isdigit():
        idx = int(raw_val)
        val = sst[idx] if 0 <= idx < len(sst) else raw_val
    elif t == "inlineStr":
        val = "".join(x.text or "" for x in c_el.iter(f"{{{_MAIN_NS}}}t"))
    else:
        val = raw_val

    is_err = (t == "e") or (isinstance(val, str) and val.startswith("#"))
    return val, formula, is_err


def inspect_xlsx_file(path: str | Path) -> dict[str, Any]:
    """Bir .xlsx/.xlsm dosyasını geçici kopyadan salt-okunur okuyarak sheetler arası yapı ve tutarlılık analizi yapar."""
    src = Path(path)
    if not src.is_file():
        return {"ok": False, "error": f"Dosya bulunamadı: {src}"}

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_xlsx = Path(tmpdir) / src.name
        shutil.copy2(src, tmp_xlsx)

        with zipfile.ZipFile(tmp_xlsx) as z:
            wb_root = ET.fromstring(z.read("xl/workbook.xml"))
            rels_root = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            rel_map = {r.attrib["Id"]: r.attrib["Target"] for r in rels_root}

            sst: list[str] = []
            if "xl/sharedStrings.xml" in z.namelist():
                sst_root = ET.fromstring(z.read("xl/sharedStrings.xml"))
                for si in sst_root.findall("m:si", _NS):
                    sst.append("".join(t.text or "" for t in si.iter(f"{{{_MAIN_NS}}}t")))

            sheet_entries: list[tuple[str, str]] = []
            for sh in wb_root.findall(".//m:sheet", _NS):
                name = sh.attrib["name"]
                rid = sh.attrib[f"{{{_REL_NS}}}id"]
                target = rel_map[rid].lstrip("/")
                if not target.startswith("xl/"):
                    target = "xl/" + target
                sheet_entries.append((name, target))

            sheet_names = [s[0] for s in sheet_entries]
            sheet_name_set = set(sheet_names)

            sheets_info: dict[str, dict[str, Any]] = {}
            all_errors: list[dict[str, str]] = []
            cross_refs: list[dict[str, Any]] = []
            seen_ref_keys: set[tuple[str, str, str, int, int]] = set()

            for name, target in sheet_entries:
                root = ET.fromstring(z.read(target))
                rows_el = root.findall(".//m:sheetData/m:row", _NS)
                col_cells: dict[str, dict[int, str]] = {}
                sample_rows: list[dict[str, Any]] = []
                formula_count = 0
                sheet_errors = 0
                max_row_num = 0

                for r_el in rows_el:
                    r_num = int(r_el.attrib.get("r", "0") or 0)
                    if r_num > max_row_num:
                        max_row_num = r_num
                    row_preview: dict[str, str] = {}

                    for c_el in r_el.findall("m:c", _NS):
                        ref = c_el.attrib.get("r", "")
                        m_cell = _CELL_COL_RE.match(ref)
                        val, formula, is_err = _parse_cell_value(c_el, sst)

                        if m_cell and val != "":
                            col_letter = m_cell.group(1)
                            col_cells.setdefault(col_letter, {})[int(m_cell.group(2))] = val

                        if r_num <= 8 and (val or formula) and len(row_preview) < 18:
                            row_preview[ref] = f"{val[:45]}" + (f" [={formula[:50]}]" if formula else "")

                        if is_err:
                            sheet_errors += 1
                            if len(all_errors) < 30:
                                all_errors.append(
                                    {"sheet": name, "cell": ref, "value": val, "formula": formula or ""}
                                )

                        if formula:
                            formula_count += 1
                            for ref_pat in (_QUOTED_REF_RE, _PLAIN_REF_RE):
                                for fm in ref_pat.finditer(formula):
                                    tgt_sheet = fm.group(1)
                                    c1, r1 = fm.group(2), int(fm.group(3))
                                    r2 = int(fm.group(5)) if fm.group(5) else r1
                                    rkey = (name, tgt_sheet, c1, r1, r2)
                                    if rkey not in seen_ref_keys:
                                        seen_ref_keys.add(rkey)
                                        cross_refs.append(
                                            {
                                                "from_sheet": name,
                                                "target_sheet": tgt_sheet,
                                                "col": c1,
                                                "start_row": r1,
                                                "end_row": r2,
                                                "sample_cell": ref,
                                                "src_col": m_cell.group(1) if m_cell else "",
                                            }
                                        )

                    if row_preview and len(sample_rows) < 6:
                        sample_rows.append({"row": r_num, "cells": row_preview})

                sheets_info[name] = {
                    "row_count": len(rows_el),
                    "max_row_num": max_row_num,
                    "formula_count": formula_count,
                    "error_count": sheet_errors,
                    "sample_rows": sample_rows,
                    "_col_cells": col_cells,
                    "_formula_cols": {cr["src_col"] for cr in cross_refs if cr["from_sheet"] == name and cr["src_col"]},
                }

            # Sheetler arası yapısal uyumsuzluk analizleri
            mismatches: list[dict[str, Any]] = []

            # 1. Hedef sheet adı ve satır aralığı kontrolleri
            for cref in cross_refs:
                tgt = cref["target_sheet"]
                if tgt not in sheet_name_set:
                    mismatches.append(
                        {
                            "type": "missing_target_sheet",
                            "from_sheet": cref["from_sheet"],
                            "target_sheet": tgt,
                            "detail": f"'{cref['from_sheet']}' formülü bulunmayan '{tgt}' sheetine başvuruyor ({cref['sample_cell']}).",
                        }
                    )
                    continue
                tgt_max = sheets_info[tgt]["max_row_num"]
                if cref["end_row"] > cref["start_row"] and tgt_max > cref["end_row"]:
                    mismatches.append(
                        {
                            "type": "range_truncated",
                            "from_sheet": cref["from_sheet"],
                            "target_sheet": tgt,
                            "detail": (
                                f"'{cref['from_sheet']}' formülü '{tgt}' içinde {cref['start_row']}:{cref['end_row']} "
                                f"aralığına bakıyor ancak '{tgt}' {tgt_max} satıra kadar uzanıyor."
                            ),
                        }
                    )

            # 2. Yalnızca hedef sheete formülle bağlı sütunların başlıklarını karşılaştır
            src_to_tgt_cols: dict[tuple[str, str, str], set[str]] = {}
            for cref in cross_refs:
                if cref["target_sheet"] in sheets_info and cref.get("src_col"):
                    src_to_tgt_cols.setdefault(
                        (cref["from_sheet"], cref["target_sheet"], cref["col"]),
                        set(),
                    ).add(cref["src_col"])

            for (src_sheet, tgt, tgt_col), linked_src_cols in src_to_tgt_cols.items():
                # Tüm veri sütunları arasından yalnız bu hedefe bağlı olanları al
                tgt_vals = {
                    v.strip()
                    for r, v in sheets_info[tgt]["_col_cells"].get(tgt_col, {}).items()
                    if r >= 2 and v.strip()
                }
                if not tgt_vals:
                    continue

                src_cols = sheets_info[src_sheet]["_col_cells"]
                for hdr_row in range(1, 7):
                    row_vals = [
                        (c_l, src_cols[c_l][hdr_row].strip())
                        for c_l in sorted(linked_src_cols, key=_col_to_index)
                        if c_l in src_cols and hdr_row in src_cols[c_l] and src_cols[c_l][hdr_row].strip()
                    ]
                    if len(row_vals) < 3:
                        continue
                    overlap = [v for _, v in row_vals if v in tgt_vals]
                    if len(overlap) >= 2:
                        missing_in_tgt = [f"{c}{hdr_row}: {v}" for c, v in row_vals if v not in tgt_vals]
                        missing_in_src = sorted(v for v in tgt_vals if v not in {v for _, v in row_vals})
                        if missing_in_tgt or missing_in_src:
                            mismatches.append(
                                {
                                    "type": "lookup_key_mismatch",
                                    "from_sheet": src_sheet,
                                    "target_sheet": tgt,
                                    "detail": (
                                        f"'{src_sheet}' satır {hdr_row} başlıkları ile '{tgt}' {tgt_col} sütunu arasında fark var."
                                    ),
                                    "only_in_source_row": missing_in_tgt[:12],
                                    "only_in_target_col": missing_in_src[:12],
                                }
                            )
                        break

            # 3. Kaynak/personel listelerinde boş anahtar (ör. boş Sicil No veya tek kelimelik Ad) kontrolü
            for sname, sinfo in sheets_info.items():
                if sinfo["formula_count"] > 0:
                    continue
                col_a = sinfo["_col_cells"].get("A", {})
                col_b = sinfo["_col_cells"].get("B", {})
                hdr_a = _norm_tr(col_a.get(1, "").strip())
                if "sicil" in hdr_a and sinfo["max_row_num"] >= 2:
                    empty_rows = [
                        {"row": rn, "name": col_b.get(rn, "")}
                        for rn in range(2, sinfo["max_row_num"] + 1)
                        if col_b.get(rn, "").strip() and not col_a.get(rn, "").strip()
                    ]
                    if empty_rows:
                        mismatches.append(
                            {
                                "type": "missing_primary_key",
                                "from_sheet": sname,
                                "target_sheet": sname,
                                "detail": (
                                    f"'{sname}' sayfasında {len(empty_rows)} satırda '{col_a.get(1, 'A')}' boş "
                                    f"(isimle yedek eşleşme veya tek isimli kayıtlarda eşleşmeme riski)."
                                ),
                                "sample_rows": empty_rows[:12],
                            }
                        )

            for sinfo in sheets_info.values():
                sinfo.pop("_col_cells", None)
                sinfo.pop("_formula_cols", None)

            compact_sheets = {
                sname: {
                    "rows": sinfo["row_count"],
                    "formulas": sinfo["formula_count"],
                    "errors": sinfo["error_count"],
                }
                for sname, sinfo in sheets_info.items()
            }

            return {
                "ok": True,
                "workbook_name": src.name,
                "sheet_names": sheet_names,
                "formula_errors": all_errors,
                "cross_sheet_mismatches": mismatches,
                "sheets_summary": compact_sheets,
                "cross_references_count": len(cross_refs),
                "sheets": sheets_info,
                "workbook": str(src),
            }


def inspect_active_excel(active_window_title: str = "") -> dict[str, Any]:
    path = find_active_excel_path(active_window_title=active_window_title)
    if path is None:
        return {
            "ok": False,
            "error": "Açık bir yerel Excel (.xlsx/.xlsm) dosyası bulunamadı.",
        }
    return inspect_xlsx_file(path)


if __name__ == "__main__":
    print(json.dumps(inspect_active_excel(), ensure_ascii=False, indent=2))
