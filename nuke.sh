#!/usr/bin/env bash
# Script de Destruição Total do Shorts Sandbox (Linux / macOS)
# Descarte limpo e verificado: apenas recursos com label com.docker.compose.project=shorts-sandbox

set -e

KEEP_MODELS=false
WITH_REMOTE=false

for arg in "$@"; do
  case $arg in
    --keep-models)
      KEEP_MODELS=true
      shift
      ;;
    --with-remote)
      WITH_REMOTE=true
      shift
      ;;
  esac
done

PROJECT="shorts-sandbox"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

echo "=========================================================="
echo "      DESTRUIÇÃO TOTAL DO AMBIENTE (SHORTS-SANDBOX)       "
echo "=========================================================="

# 1. Parar o worker
echo "==> [1/6] A parar o worker..."
docker compose -p "$PROJECT" stop worker 2>/dev/null || true

# 2. Opcional: Eliminar vídeos publicados no YouTube (--with-remote)
if [ "$WITH_REMOTE" = true ]; then
  echo "==> [2/6] (--with-remote) A consultar e eliminar Shorts no YouTube..."
  docker compose -p "$PROJECT" run --rm -T worker python -c "
import json, urllib.request
from src.state import StateManager

mgr = StateManager('/data/db/state.db')
ids = mgr.get_published_youtube_ids()
token = None
try:
    with open('/run/secrets/token.json', 'r', encoding='utf-8') as f:
        token = json.load(f).get('access_token')
except Exception:
    pass
for vid_id in ids:
    if vid_id.startswith('dry_run_') or not token:
        print(f'SKIP:{vid_id}')
        continue
    req = urllib.request.Request(
        f'https://www.googleapis.com/youtube/v3/videos?id={vid_id}',
        headers={'Authorization': f'Bearer {token}'},
        method='DELETE',
    )
    try:
        urllib.request.urlopen(req, timeout=15)
        print(f'DELETED:{vid_id}')
    except Exception as e:
        print(f'DELETE_FAILED:{vid_id}:{e}')
" 2>/dev/null || true
else
  echo "==> [2/6] (--with-remote desativado) Nenhum conteúdo remoto será apagado no YouTube."
fi

# 3. Revogar token OAuth
echo "==> [3/6] A revogar token OAuth na Google..."
docker compose -p "$PROJECT" run --rm -T worker python -c "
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
    pass
" 2>/dev/null || true

# 4. Docker compose down
echo "==> [4/6] A remover contentores, volumes e imagens do projeto shorts-sandbox..."
if [ "$KEEP_MODELS" = true ]; then
  echo "[INFO] A preservar volume de modelos (--keep-models ativo)."
  docker compose -p "$PROJECT" down --rmi local --remove-orphans 2>/dev/null || true
  VOLS=$(docker volume ls -q -f "label=com.docker.compose.project=shorts-sandbox" | grep -v "shorts_models" || true)
  if [ -n "$VOLS" ]; then
    docker volume rm -f $VOLS 2>/dev/null || true
  fi
else
  docker compose -p "$PROJECT" down -v --rmi local --remove-orphans 2>/dev/null || true
fi

# 5. Limpar caches locais do projeto
echo "==> [5/6] A limpar temporários locais..."
find "$ROOT_DIR" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
find "$ROOT_DIR" -type d -name ".pytest_cache" -exec rm -rf {} + 2>/dev/null || true
rm -f "$ROOT_DIR/token_host.json" 2>/dev/null || true

# 6. Verificação final estrita por label
echo "==> [6/6] A verificar vestígios por label com.docker.compose.project=shorts-sandbox..."
REMAINING_CONTAINERS=$(docker ps -a -q -f "label=com.docker.compose.project=shorts-sandbox")
REMAINING_IMAGES=$(docker images -q -f "label=com.docker.compose.project=shorts-sandbox")
REMAINING_VOLS=$(docker volume ls -q -f "label=com.docker.compose.project=shorts-sandbox")
REMAINING_NETS=$(docker network ls -q -f "label=com.docker.compose.project=shorts-sandbox")

if [ "$KEEP_MODELS" = true ]; then
  REMAINING_VOLS=$(echo "$REMAINING_VOLS" | grep -v "shorts_models" || true)
fi

if [ -n "$REMAINING_CONTAINERS" ] || [ -n "$REMAINING_IMAGES" ] || [ -n "$REMAINING_VOLS" ] || [ -n "$REMAINING_NETS" ]; then
  echo "[AVISO] Alguns recursos ainda existem:"
  [ -n "$REMAINING_CONTAINERS" ] && echo "Contentores: $REMAINING_CONTAINERS"
  [ -n "$REMAINING_IMAGES" ] && echo "Imagens: $REMAINING_IMAGES"
  [ -n "$REMAINING_VOLS" ] && echo "Volumes: $REMAINING_VOLS"
  [ -n "$REMAINING_NETS" ] && echo "Redes: $REMAINING_NETS"
else
  echo "Ambiente removido"
fi
