"""Host-side lightweight control panel and approval dashboard (127.0.0.1:8080)."""

import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel
from src.config import load_config

logger = logging.getLogger("web")
app = FastAPI(title="Shorts Sandbox Control Panel")

PROJECT_DIR = Path(__file__).resolve().parent.parent
COMPOSE_PROJECT = "shorts-sandbox"


def run_docker_cmd(cmd_list: list[str]) -> tuple[int, str]:
    """Executes a docker command on the host."""
    try:
        proc = subprocess.run(
            cmd_list,
            cwd=str(PROJECT_DIR),
            capture_output=True,
            text=True,
            timeout=20,
        )
        return proc.returncode, proc.stdout.strip()
    except Exception as e:
        return 1, str(e)


def get_worker_state() -> Dict[str, Any]:
    """Fetches container state and pipeline stats via docker compose."""
    code, out = run_docker_cmd([
        "docker", "compose", "-p", COMPOSE_PROJECT, "ps", "--format", "json"
    ])
    containers = []
    if code == 0 and out:
        for line in out.splitlines():
            line = line.strip()
            if line:
                try:
                    containers.append(json.loads(line))
                except Exception:
                    pass

    # Try querying stats from SQLite inside worker
    stats: Dict[str, Any] = {"total_videos": 0, "total_clips": 0, "video_states": {}, "clip_states": {}}
    unapproved: list[Dict[str, Any]] = []

    query_code = """
import json
from src.state import StateManager
mgr = StateManager('/data/db/state.db')
print(json.dumps({'stats': mgr.get_pipeline_stats(), 'unapproved': mgr.get_unapproved_clips()}))
"""
    code_stats, out_stats = run_docker_cmd([
        "docker", "compose", "-p", COMPOSE_PROJECT, "exec", "-T", "worker", "python", "-c", query_code
    ])
    if code_stats == 0 and out_stats:
        try:
            data = json.loads(out_stats)
            stats = data.get("stats", stats)
            unapproved = data.get("unapproved", unapproved)
        except Exception:
            pass

    cfg = load_config(PROJECT_DIR / "config.yaml")
    return {
        "containers": containers,
        "is_running": any(c.get("State") == "running" for c in containers),
        "mode": {
            "dry_run": cfg.dry_run,
            "require_approval": cfg.require_approval,
            "source_channel": cfg.source_channel_url,
            "background_channel": cfg.background_channel_url or "Nenhum (usa vídeo principal)",
            "background_layout": cfg.background_layout,
        },
        "stats": stats,
        "unapproved": unapproved,
    }


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="pt-PT">
<head>
  <meta charset="UTF-8">
  <title>Shorts Sandbox | Painel de Controlo</title>
  <style>
    :root {
      --bg: #0f172a; --card: #1e293b; --text: #f8fafc;
      --muted: #94a3b8; --primary: #38bdf8; --danger: #ef4444;
      --danger-hover: #dc2626; --success: #22c55e; --border: #334155;
    }
    body {
      margin: 0; padding: 2rem; background: var(--bg); color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }
    .container { max-width: 900px; margin: 0 auto; }
    h1, h2, h3 { margin-top: 0; }
    .badge {
      display: inline-block; padding: 0.25rem 0.6rem; border-radius: 9999px;
      font-size: 0.8rem; font-weight: 600;
    }
    .badge-running { background: #14532d; color: #4ade80; }
    .badge-stopped { background: #450a0a; color: #f87171; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 1rem; margin: 1.5rem 0; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 1.25rem; }
    .card h3 { color: var(--muted); font-size: 0.85rem; text-transform: uppercase; margin-bottom: 0.5rem; }
    .card .val { font-size: 2rem; font-weight: 700; color: var(--primary); }
    .table { width: 100%; border-collapse: collapse; margin-top: 1rem; }
    .table th, .table td { padding: 0.75rem; text-align: left; border-bottom: 1px solid var(--border); }
    .table th { color: var(--muted); font-size: 0.85rem; }
    button {
      cursor: pointer; padding: 0.5rem 1rem; border-radius: 6px; border: none;
      font-weight: 600; transition: background 0.2s;
    }
    .btn-approve { background: var(--success); color: #fff; }
    .btn-approve:hover { background: #16a34a; }
    .danger-zone {
      margin-top: 3rem; border: 2px solid var(--danger); border-radius: 8px;
      padding: 1.5rem; background: #1c1015;
    }
    .danger-zone input {
      padding: 0.5rem 0.75rem; border-radius: 6px; border: 1px solid var(--border);
      background: var(--bg); color: var(--text); font-size: 1rem; margin-right: 0.5rem;
    }
    .btn-nuke { background: var(--danger); color: #fff; }
    .btn-nuke:hover { background: var(--danger-hover); }
    #nuke-status { margin-top: 1rem; font-weight: bold; }
  </style>
</head>
<body>
  <div class="container">
    <div style="display: flex; justify-content: space-between; align-items: center;">
      <div>
        <h1 style="margin-bottom: 0.25rem;">Shorts Sandbox</h1>
        <div id="mode-info" style="color: var(--muted); font-size: 0.85rem;"></div>
      </div>
      <div id="status-badge">A carregar...</div>
    </div>

    <div class="grid">
      <div class="card">
        <h3>Vídeos Registados</h3>
        <div class="val" id="stat-videos">-</div>
      </div>
      <div class="card">
        <h3>Clipes Planeados</h3>
        <div class="val" id="stat-clips">-</div>
      </div>
      <div class="card">
        <h3>Clipes Publicados</h3>
        <div class="val" id="stat-published">-</div>
      </div>
    </div>

    <div class="card">
      <h2>Fila de Aprovação Manual (REQUIRE_APPROVAL)</h2>
      <div id="approval-list">Sem clipes pendentes de aprovação.</div>
      <div id="preview-box" style="display:none; margin-top: 1rem;">
        <h3 style="color: var(--muted); margin-bottom: 0.5rem;">Pré-visualização do Short</h3>
        <video id="preview-player" controls style="max-height: 480px; border-radius: 8px; background: #000;"></video>
      </div>
    </div>

    <div class="danger-zone">
      <h2 style="color: var(--danger);">⚠️ Zona de Perigo: Botão de Destruição (Nuke)</h2>
      <p style="color: var(--muted);">
        Remove 100% dos contentores, volumes e imagens com a label <code>com.docker.compose.project=shorts-sandbox</code>,
        revoga o token OAuth e apaga todos os dados sem tocar noutros projetos.
      </p>
      <div style="margin-bottom: 0.75rem;">
        <label><input type="checkbox" id="chk-keep-models" checked> Preservar modelos Whisper em /models (--keep-models)</label>
      </div>
      <div style="margin-bottom: 0.75rem;">
        <label><input type="checkbox" id="chk-with-remote"> Apagar também Shorts publicados no YouTube (--with-remote)</label>
      </div>
      <div>
        <input type="text" id="confirm-input" placeholder="Escreve APAGAR">
        <button class="btn-nuke" onclick="triggerNuke()">Destruir Ambiente (Nuke)</button>
      </div>
      <div id="nuke-status"></div>
    </div>
  </div>

  <script>
    function esc(s) {
      return String(s ?? '').replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
    }

    function previewClip(clipId) {
      const box = document.getElementById('preview-box');
      const player = document.getElementById('preview-player');
      player.src = `/api/preview/${encodeURIComponent(clipId)}?t=${Date.now()}`;
      box.style.display = 'block';
      player.play().catch(() => {});
    }

    async function loadData() {
      try {
        const res = await fetch('/api/status');
        const data = await res.json();
        
        const badge = document.getElementById('status-badge');
        if (data.is_running) {
          badge.innerHTML = '<span class="badge badge-running">● Worker Ativo</span>';
        } else {
          badge.innerHTML = '<span class="badge badge-stopped">○ Contentor Parado</span>';
        }

        if (data.mode) {
          const modeLabel = data.mode.dry_run ? 'SIMULAÇÃO (DRY_RUN)' : 'PRODUÇÃO (UPLOADS REAIS)';
          document.getElementById('mode-info').innerText =
            `Modo: ${modeLabel} | Layout: ${data.mode.background_layout}`;
        }

        document.getElementById('stat-videos').innerText = data.stats.total_videos || 0;
        document.getElementById('stat-clips').innerText = data.stats.total_clips || 0;
        document.getElementById('stat-published').innerText = data.stats.clip_states?.PUBLISHED || 0;

        const listDiv = document.getElementById('approval-list');
        if (data.unapproved && data.unapproved.length > 0) {
          let html = '<table class="table"><thead><tr><th>ID</th><th>Vídeo</th><th>Parte</th><th>Hook</th><th>Ação</th></tr></thead><tbody>';
          for (const c of data.unapproved) {
            html += `<tr>
              <td><code>${esc(c.id)}</code></td>
              <td>${esc(c.video_title || c.video_id)}</td>
              <td>Parte ${esc(c.part_number)}/${esc(c.total_parts)}</td>
              <td><strong>${esc(c.hook)}</strong></td>
              <td style="white-space: nowrap;">
                <button style="background:#334155;color:#fff;margin-right:0.4rem;" onclick="previewClip('${esc(c.id)}')">Ver</button>
                <button class="btn-approve" onclick="approveClip('${esc(c.id)}')">Aprovar</button>
              </td>
            </tr>`;
          }
          html += '</tbody></table>';
          listDiv.innerHTML = html;
        } else {
          listDiv.innerHTML = '<p style="color: var(--muted);">Sem clipes pendentes de aprovação no momento.</p>';
        }
      } catch (e) {
        console.error(e);
      }
    }

    async function approveClip(clipId) {
      const res = await fetch(`/api/approve/${clipId}`, { method: 'POST' });
      if (res.ok) {
        loadData();
      } else {
        alert('Falha ao aprovar clipe.');
      }
    }

    async function triggerNuke() {
      const txt = document.getElementById('confirm-input').value.trim();
      if (txt !== 'APAGAR') {
        alert("Para destruir o ambiente, deves escrever exatamente 'APAGAR'.");
        return;
      }
      const keepModels = document.getElementById('chk-keep-models').checked;
      const withRemote = document.getElementById('chk-with-remote').checked;

      const statusDiv = document.getElementById('nuke-status');
      statusDiv.style.color = '#f87171';
      statusDiv.innerText = 'A executar destruição do ambiente... Aguarda.';

      const res = await fetch('/api/nuke', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ confirmation: txt, keep_models: keepModels, with_remote: withRemote })
      });
      const ret = await res.json();
      if (ret.success) {
        statusDiv.style.color = '#4ade80';
        statusDiv.innerText = 'Ambiente removido com sucesso. Nada restou no PC.';
        loadData();
      } else {
        statusDiv.innerText = 'Erro durante nuke: ' + ret.error;
      }
    }

    setInterval(loadData, 5000);
    loadData();
  </script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def index():
    return HTMLResponse(content=HTML_TEMPLATE)


@app.get("/api/status")
def status_endpoint():
    return JSONResponse(content=get_worker_state())


@app.get("/api/preview/{clip_id}")
def preview_endpoint(clip_id: str):
    """Streams a rendered MP4 clip from /data/output inside the worker container."""
    query_cmd = (
        "import sys; "
        "from src.state import StateManager; "
        "c = StateManager('/data/db/state.db').get_clip(sys.argv[1]); "
        "print(c['render_path'] if c and c.get('render_path') else '')"
    )
    code, render_path = run_docker_cmd([
        "docker", "compose", "-p", COMPOSE_PROJECT, "exec", "-T", "worker",
        "python", "-c", query_cmd, clip_id,
    ])
    if code != 0 or not render_path.startswith("/data/output/"):
        raise HTTPException(status_code=404, detail="Clip preview not found")

    try:
        proc = subprocess.run(
            ["docker", "compose", "-p", COMPOSE_PROJECT, "exec", "-T", "worker", "cat", render_path],
            cwd=str(PROJECT_DIR),
            capture_output=True,
            timeout=30,
        )
        if proc.returncode != 0 or not proc.stdout:
            raise HTTPException(status_code=404, detail="Could not read rendered video")
        return Response(content=proc.stdout, media_type="video/mp4")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/approve/{clip_id}")
def approve_endpoint(clip_id: str):
    code_cmd = (
        "import sys; "
        "from src.state import StateManager; "
        "mgr = StateManager('/data/db/state.db'); "
        "ok = mgr.approve_clip(sys.argv[1]); "
        "sys.exit(0 if ok else 2)"
    )
    code, out = run_docker_cmd([
        "docker", "compose", "-p", COMPOSE_PROJECT, "exec", "-T", "worker",
        "python", "-c", code_cmd, clip_id,
    ])
    if code != 0:
        raise HTTPException(status_code=500, detail=f"Failed to approve clip: {out}")
    return {"success": True, "clip_id": clip_id}


class NukeRequest(BaseModel):
    confirmation: str
    keep_models: bool = True
    with_remote: bool = False


@app.post("/api/nuke")
def nuke_endpoint(req: NukeRequest):
    if req.confirmation != "APAGAR":
        raise HTTPException(status_code=400, detail="Confirmation must be 'APAGAR'")

    # Invoke host nuke script
    script_name = "nuke.ps1" if sys.platform == "win32" else "nuke.sh"
    script_path = PROJECT_DIR / script_name

    args = []
    if sys.platform == "win32":
        cmd = ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(script_path)]
        if req.keep_models:
            cmd.append("-KeepModels")
        if req.with_remote:
            cmd.append("-WithRemote")
    else:
        cmd = ["/bin/bash", str(script_path)]
        if req.keep_models:
            cmd.append("--keep-models")
        if req.with_remote:
            cmd.append("--with-remote")

    try:
        proc = subprocess.run(cmd, cwd=str(PROJECT_DIR), capture_output=True, text=True, timeout=120)
        if proc.returncode == 0:
            return {"success": True, "output": proc.stdout}
        else:
            return {"success": False, "error": proc.stderr or proc.stdout}
    except Exception as e:
        return {"success": False, "error": str(e)}


if __name__ == "__main__":
    print("Starting Shorts Sandbox Dashboard on http://127.0.0.1:8080 ...")
    uvicorn.run(app, host="127.0.0.1", port=8080, log_level="info")
