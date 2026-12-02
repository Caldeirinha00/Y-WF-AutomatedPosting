# Script de Destruição Total do Shorts Sandbox (Windows PowerShell)
# Descarte limpo e verificado: apenas recursos com label com.docker.compose.project=shorts-sandbox

param (
    [switch]$KeepModels,
    [switch]$WithRemote
)

$ErrorActionPreference = "Continue"
$project = "shorts-sandbox"
$rootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $rootDir

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "      DESTRUIÇÃO TOTAL DO AMBIENTE (SHORTS-SANDBOX)       " -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan

# 1. Parar o worker com segurança (liberta SQLite WAL e evita novos uploads)
Write-Host "==> [1/6] A parar o worker..." -ForegroundColor Magenta
docker compose -p $project stop worker 2>$null

# 2. Opcional: Eliminar vídeos publicados no YouTube (--with-remote)
if ($WithRemote) {
    Write-Host "==> [2/6] (--with-remote) A consultar e eliminar Shorts no YouTube..." -ForegroundColor Yellow
    $pyRemoteDelete = @"
import json, urllib.request, urllib.error
from src.state import StateManager

mgr = StateManager('/data/db/state.db')
ids = mgr.get_published_youtube_ids()
if not ids:
    print('NO_REMOTE_IDS')
else:
    token = None
    try:
        with open('/run/secrets/token.json', 'r', encoding='utf-8') as f:
            token = json.load(f).get('access_token')
    except Exception:
        pass
    for vid_id in ids:
        if vid_id.startswith('dry_run_'):
            print(f'SKIP_DRY_RUN:{vid_id}')
            continue
        if not token:
            print(f'NO_TOKEN_FOR:{vid_id}')
            continue
        req = urllib.request.Request(
            f'https://www.googleapis.com/youtube/v3/videos?id={vid_id}',
            headers={'Authorization': f'Bearer {token}'},
            method='DELETE',
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                print(f'DELETED:{vid_id}')
        except Exception as e:
            print(f'DELETE_FAILED:{vid_id}:{e}')
"@
    $remoteOut = docker compose -p $project run --rm -T worker python -c "$pyRemoteDelete" 2>$null
    if ($remoteOut) {
        $remoteOut | ForEach-Object { Write-Host "  $_" -ForegroundColor Gray }
    }
} else {
    Write-Host "==> [2/6] (--with-remote desativado) Nenhum conteúdo remoto será apagado no YouTube." -ForegroundColor Gray
}

# 3. Revogar token OAuth (executa via container temporário ligado ao proxy)
Write-Host "==> [3/6] A revogar token OAuth na Google..." -ForegroundColor Magenta
$pyRevoke = @"
import json, urllib.request, urllib.parse
try:
    with open('/run/secrets/token.json') as f:
        data_tok = json.load(f)
        t = data_tok.get('refresh_token') or data_tok.get('access_token')
    if t:
        data = urllib.parse.urlencode({'token': t}).encode('utf-8')
        req = urllib.request.Request('https://oauth2.googleapis.com/revoke', data=data, method='POST')
        with urllib.request.urlopen(req, timeout=10) as resp:
            print('TOKEN_REVOKED')
except Exception:
    print('NO_TOKEN_OR_REVOKE_SKIPPED')
"@
$revokeRes = docker compose -p $project run --rm -T worker python -c "$pyRevoke" 2>$null
if ($revokeRes -match "TOKEN_REVOKED") {
    Write-Host "[OK] Token OAuth revogado com sucesso." -ForegroundColor Green
} else {
    Write-Host "[INFO] Sem token OAuth ativo para revogação." -ForegroundColor Gray
}

# 4. Docker compose down e remoção de volumes/imagens
Write-Host "==> [4/6] A remover contentores, volumes e imagens do projeto shorts-sandbox..." -ForegroundColor Magenta
if ($KeepModels) {
    Write-Host "[INFO] A preservar volume de modelos (--keep-models ativo)." -ForegroundColor Cyan
    docker compose -p $project down --rmi local --remove-orphans 2>$null
    # Eliminar volumes do projeto exceto shorts_models
    $vols = docker volume ls -q -f "label=com.docker.compose.project=shorts-sandbox"
    foreach ($v in $vols) {
        if ($v -notmatch "shorts_models") {
            docker volume rm -f $v 2>$null
        }
    }
} else {
    docker compose -p $project down -v --rmi local --remove-orphans 2>$null
}

# 5. Limpar caches locais do projeto
Write-Host "==> [5/6] A limpar temporários locais..." -ForegroundColor Magenta
Get-ChildItem -Path $rootDir -Recurse -Include "__pycache__", ".pytest_cache" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
if (Test-Path "$rootDir/token_host.json") {
    Remove-Item "$rootDir/token_host.json" -Force -ErrorAction SilentlyContinue
}

# 6. Verificação final estrita por label
Write-Host "==> [6/6] A verificar vestígios por label com.docker.compose.project=shorts-sandbox..." -ForegroundColor Magenta
$remainingContainers = docker ps -a -q -f "label=com.docker.compose.project=shorts-sandbox"
$remainingImages = docker images -q -f "label=com.docker.compose.project=shorts-sandbox"
$remainingVols = docker volume ls -q -f "label=com.docker.compose.project=shorts-sandbox"
$remainingNets = docker network ls -q -f "label=com.docker.compose.project=shorts-sandbox"

if ($KeepModels) {
    $remainingVols = $remainingVols | Where-Object { $_ -notmatch "shorts_models" }
}

if ($remainingContainers -or $remainingImages -or $remainingVols -or $remainingNets) {
    Write-Host "[AVISO] Alguns recursos com a label ainda existem:" -ForegroundColor Red
    if ($remainingContainers) { Write-Host "Contentores: $remainingContainers" }
    if ($remainingImages) { Write-Host "Imagens: $remainingImages" }
    if ($remainingVols) { Write-Host "Volumes: $remainingVols" }
    if ($remainingNets) { Write-Host "Redes: $remainingNets" }
} else {
    Write-Host "Ambiente removido" -ForegroundColor Green
}
