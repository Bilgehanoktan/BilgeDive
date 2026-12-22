"""Yalnızca 127.0.0.1 üzerinde çalışan FastAPI Yerel Denetim Paneli."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse

from bilgedive.safety.redaction import redact_sensitive

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

HTML_PAGE = """<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>BilgeDive — Yerel Denetim Paneli</title>
<style>
  :root {
    --bg: #0f172a; --card: #1e293b; --border: #334155;
    --text: #f1f5f9; --muted: #94a3b8;
    --green: #10b981; --amber: #f59e0b; --purple: #8b5cf6; --red: #ef4444;
  }
  * { box-sizing: border-box; font-family: system-ui, -apple-system, sans-serif; }
  body { margin: 0; background: var(--bg); color: var(--text); padding: 20px; }
  h1 { margin: 0 0 16px; font-size: 20px; font-weight: 700; }
  .stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 16px; }
  .stat { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; }
  .stat-label { font-size: 12px; color: var(--muted); }
  .stat-val { font-size: 22px; font-weight: 700; margin-top: 4px; }
  .filters { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 16px; background: var(--card); padding: 12px; border-radius: 10px; border: 1px solid var(--border); }
  .filters select, .filters input, .filters button {
    background: var(--bg); color: var(--text); border: 1px solid var(--border);
    border-radius: 6px; padding: 7px 10px; font-size: 13px;
  }
  .filters button { background: #2563eb; border-color: #2563eb; cursor: pointer; font-weight: 600; }
  table { width: 100%; border-collapse: collapse; background: var(--card); border-radius: 10px; overflow: hidden; font-size: 13px; }
  th, td { padding: 10px 12px; text-align: left; border-bottom: 1px solid var(--border); vertical-align: top; }
  th { color: var(--muted); font-weight: 600; background: rgba(15, 23, 42, 0.5); }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; }
  .b-local { background: rgba(16,185,129,.2); color: #6ee7b7; }
  .b-free { background: rgba(245,158,11,.2); color: #fcd34d; }
  .b-paid { background: rgba(139,92,246,.2); color: #c4b5fd; }
  .b-tier3 { background: rgba(239,68,68,.2); color: #fca5a5; }
  .b-tier2 { background: rgba(245,158,11,.2); color: #fcd34d; }
  .b-tier0 { background: rgba(148,163,184,.2); color: #cbd5e1; }
  .mono { font-family: Consolas, monospace; font-size: 12px; color: #cbd5e1; }
  .err { color: #fca5a5; }
</style>
</head>
<body>
  <h1>BilgeDive — Yerel Denetim Paneli (127.0.0.1)</h1>
  <div class="stats">
    <div class="stat"><div class="stat-label">Toplam Kayıt</div><div class="stat-val" id="sTotal">0</div></div>
    <div class="stat"><div class="stat-label">Yerel (Ollama)</div><div class="stat-val" id="sLocal" style="color:var(--green)">0</div></div>
    <div class="stat"><div class="stat-label">Ücretsiz Bulut</div><div class="stat-val" id="sCloudFree" style="color:var(--amber)">0</div></div>
    <div class="stat"><div class="stat-label">Ücretli / Hata</div><div class="stat-val" id="sPaidErr" style="color:var(--red)">0 / 0</div></div>
  </div>
  <div class="filters">
    <select id="fDate"><option value="">Tüm Tarihler</option></select>
    <select id="fTierName">
      <option value="">Tüm Kademeler</option>
      <option value="local_free">Kademe 0 (Yerel)</option>
      <option value="cloud_free">Kademe 1 (Ücretsiz Bulut)</option>
      <option value="cloud_paid">Kademe 2 (Ücretli)</option>
    </select>
    <select id="fRisk">
      <option value="">Tüm Riskler</option>
      <option value="0">Tier 0</option><option value="1">Tier 1</option>
      <option value="2">Tier 2</option><option value="3">Tier 3</option>
    </select>
    <input id="fTask" type="text" placeholder="Task ID (örn. tsk_...)" />
    <input id="fQuery" type="text" placeholder="Araç, olay veya hata ara..." style="flex:1; min-width:180px;" />
    <button onclick="loadLogs()">Yenile</button>
  </div>
  <table>
    <thead><tr><th>Zaman (UTC)</th><th>Task / Adım</th><th>Kademe / Model</th><th>Araç / Olay</th><th>Risk &amp; Onay</th><th>Süre</th><th>Durum / Hata</th></tr></thead>
    <tbody id="logBody"></tbody>
  </table>
<script>
function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
}
async function loadDates() {
  const res = await fetch('/api/dates'); const data = await res.json();
  const sel = document.getElementById('fDate');
  sel.innerHTML = '<option value="">Tüm Tarihler</option>';
  for (const d of data.dates) {
    const safe = escapeHtml(d);
    sel.innerHTML += `<option value="${safe}">${safe}</option>`;
  }
}
async function loadLogs() {
  const params = new URLSearchParams();
  for (const [k, id] of [['date','fDate'],['tier_name','fTierName'],['risk','fRisk'],['task_id','fTask'],['q','fQuery']]) {
    const v = document.getElementById(id).value.trim();
    if (v !== '') params.set(k, v);
  }
  const res = await fetch('/api/logs?' + params.toString()); const data = await res.json();
  document.getElementById('sTotal').textContent = data.stats.total;
  document.getElementById('sLocal').textContent = data.stats.local_free;
  document.getElementById('sCloudFree').textContent = data.stats.cloud_free;
  document.getElementById('sPaidErr').textContent = `${data.stats.cloud_paid} / ${data.stats.errors}`;
  document.getElementById('logBody').innerHTML = data.items.map(row => {
    const routeStr = row.route || '-';
    const tName = row.tier_name || (routeStr.startsWith('ollama/') ? 'local_free' : '');
    const routeCls = tName === 'cloud_paid' ? 'b-paid' : (tName === 'cloud_free' ? 'b-free' : (tName === 'local_free' ? 'b-local' : 'b-tier0'));
    const riskVal = row.tier != null ? `Tier ${row.tier}` : '-';
    const riskCls = row.tier >= 3 ? 'b-tier3' : (row.tier === 2 ? 'b-tier2' : 'b-tier0');
    const detail = row.error || row.reason || row.rationale || (row.ui_changed === false ? 'UI değişmedi' : 'OK');
    const errCls = (row.error || String(row.event || '').includes('BLOCKED') || String(row.event || '').includes('DENIED') || String(row.event || '').includes('KILL')) ? 'err' : '';
    return `<tr>
      <td class="mono">${escapeHtml((row.timestamp || '').slice(0, 19).replace('T', ' '))}</td>
      <td class="mono">${escapeHtml(row.task_id || '-')} ${row.step ? '#' + row.step : ''}</td>
      <td><span class="badge ${routeCls}">${escapeHtml(routeStr)}</span></td>
      <td class="mono">${escapeHtml(row.tool || row.event || '-')}</td>
      <td><span class="badge ${riskCls}">${escapeHtml(riskVal)}</span> <span class="mono">${escapeHtml(row.approval || '')}</span></td>
      <td class="mono">${row.duration_ms != null ? row.duration_ms + ' ms' : '-'}</td>
      <td class="${errCls}">${escapeHtml(detail)}</td>
    </tr>`;
  }).join('');
}
['fDate','fTierName','fRisk'].forEach(id => document.getElementById(id).addEventListener('change', loadLogs));
['fTask','fQuery'].forEach(id => document.getElementById(id).addEventListener('keydown', e => { if (e.key === 'Enter') loadLogs(); }));
loadDates().then(loadLogs);
</script>
</body>
</html>
"""


def _norm_tr(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower().replace("\u0307", "")


def _read_jsonl_files(log_dir: Path, date_filter: str | None = None) -> list[dict[str, Any]]:
    if not log_dir.exists():
        return []
    if date_filter is not None:
        if not _DATE_RE.match(date_filter):
            return []
        paths = [log_dir / f"audit-{date_filter}.jsonl"]
        paths = [p for p in paths if p.is_file()]
    else:
        paths = sorted(log_dir.glob("audit-*.jsonl"), reverse=True)

    records: list[dict[str, Any]] = []
    for path in paths:
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                    if isinstance(parsed, dict):
                        records.append(redact_sensitive(parsed))
                except json.JSONDecodeError:
                    continue
        except OSError:
            continue
    records.sort(key=lambda r: str(r.get("timestamp", "")), reverse=True)
    return records


def create_audit_app(log_dir: str | Path = "logs") -> FastAPI:
    base_dir = Path(log_dir)
    app = FastAPI(title="BilgeDive Yerel Denetim Paneli", docs_url=None, redoc_url=None)

    @app.get("/", response_class=HTMLResponse)
    async def index() -> str:
        return HTML_PAGE

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "bind": "127.0.0.1", "log_dir": str(base_dir)}

    @app.get("/api/dates")
    async def list_dates() -> dict[str, list[str]]:
        if not base_dir.exists():
            return {"dates": []}
        dates = [
            p.stem.removeprefix("audit-")
            for p in sorted(base_dir.glob("audit-*.jsonl"), reverse=True)
            if _DATE_RE.match(p.stem.removeprefix("audit-"))
        ]
        return {"dates": dates}

    @app.get("/api/logs")
    async def get_logs(
        date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
        tier_name: str | None = Query(default=None),
        risk: int | None = Query(default=None),
        task_id: str | None = Query(default=None),
        q: str | None = Query(default=None),
        limit: int = Query(default=250, ge=1, le=2000),
    ) -> dict[str, Any]:
        rows = _read_jsonl_files(base_dir, date_filter=date)
        filtered: list[dict[str, Any]] = []
        q_lower = _norm_tr(q) if q else None
        task_lower = task_id.lower() if task_id else None

        for row in rows:
            row_tname = str(row.get("tier_name") or ("local_free" if str(row.get("route", "")).startswith("ollama/") else ""))
            if tier_name and row_tname != tier_name:
                continue
            if risk is not None and row.get("tier") != risk:
                continue
            if task_lower and task_lower not in str(row.get("task_id", "")).lower():
                continue
            if q_lower and q_lower not in _norm_tr(json.dumps(row, ensure_ascii=False)):
                continue
            filtered.append(row)

        stats = {
            "total": len(filtered),
            "local_free": sum(
                1 for r in filtered
                if r.get("tier_name") == "local_free" or str(r.get("route", "")).startswith("ollama/")
            ),
            "cloud_free": sum(1 for r in filtered if r.get("tier_name") == "cloud_free"),
            "cloud_paid": sum(1 for r in filtered if r.get("tier_name") == "cloud_paid"),
            "errors": sum(
                1 for r in filtered
                if r.get("error")
                or any(k in str(r.get("event", "")) for k in ("BLOCKED", "DENIED", "KILL", "REJECTED"))
            ),
        }
        return {"stats": stats, "items": filtered[:limit]}

    return app


def run_audit_server(log_dir: str | Path = "logs", port: int = 8765) -> None:
    app = create_audit_app(log_dir=log_dir)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", log_config=None)


if __name__ == "__main__":
    run_audit_server()
