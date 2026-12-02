"""OAuth helper executed on the HOST to authenticate and securely export token to shorts_secrets."""

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

COMPOSE_PROJECT = "shorts-sandbox"
PROJECT_DIR = Path(__file__).resolve().parent.parent


def authenticate_on_host(client_secrets_path: Path) -> Path:
    """Runs OAuth 2.0 flow locally on the host machine to obtain token.json."""
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        print("[ERROR] Por favor instala 'google-auth-oauthlib' no host: pip install google-auth-oauthlib")
        sys.exit(1)

    scopes = [
        "https://www.googleapis.com/auth/youtube",
        "https://www.googleapis.com/auth/youtube.upload",
        "https://www.googleapis.com/auth/youtube.force-ssl",
    ]

    print(f"[AUTH] A iniciar fluxo OAuth local usando {client_secrets_path}...")
    flow = InstalledAppFlow.from_client_secrets_file(str(client_secrets_path), scopes)
    creds = flow.run_local_server(port=0)

    token_file = PROJECT_DIR / "token_host.json"
    with open(token_file, "w", encoding="utf-8") as f:
        f.write(creds.to_json())

    print(f"[AUTH] Token obtido com sucesso e guardado temporariamente em {token_file}")
    return token_file


def _find_secrets_volume() -> str:
    """Finds the Docker named volume for shorts_secrets using the compose project label."""
    proc = subprocess.run(
        [
            "docker", "volume", "ls", "-q",
            "-f", f"label=com.docker.compose.project={COMPOSE_PROJECT}",
        ],
        capture_output=True,
        text=True,
    )
    if proc.returncode == 0:
        for line in proc.stdout.splitlines():
            if "shorts_secrets" in line:
                return line.strip()
    return f"{COMPOSE_PROJECT}_shorts_secrets"


def import_token_to_volume(token_file: Path) -> None:
    """Imports the host token file into the named Docker volume 'shorts_secrets'."""
    print("[AUTH] A importar token para o volume seguro 'shorts_secrets'...")
    vol_name = _find_secrets_volume()

    # Ensure volume exists (e.g. if compose hasn't created it yet)
    subprocess.run(
        [
            "docker", "volume", "create",
            "--label", f"com.docker.compose.project={COMPOSE_PROJECT}",
            vol_name,
        ],
        capture_output=True,
        text=True,
    )

    token_bytes = Path(token_file).read_bytes()
    cmd = [
        "docker", "run", "--rm", "-i",
        "-v", f"{vol_name}:/secrets_rw",
        "--entrypoint", "sh",
        "python:3.11-slim-bookworm",
        "-c", "cat > /secrets_rw/token.json && chmod 600 /secrets_rw/token.json && chown 10001:10001 /secrets_rw/token.json",
    ]
    proc = subprocess.run(cmd, input=token_bytes, cwd=str(PROJECT_DIR), capture_output=True)
    if proc.returncode == 0:
        print(f"[AUTH] Token importado com sucesso para o volume '{vol_name}' (/run/secrets/token.json).")
        # Remove temporary host token file to maintain zero-trace on host
        if token_file.is_file():
            token_file.unlink()
            print("[AUTH] Token temporário do host removido.")
    else:
        err = proc.stderr.decode(errors="ignore")
        print(f"[ERRO] Falha ao importar token para o volume '{vol_name}': {err}")


if __name__ == "__main__":
    secrets_file = PROJECT_DIR / "client_secrets.json"
    if not secrets_file.is_file():
        print(f"[AVISO] Coloca o teu ficheiro 'client_secrets.json' em {secrets_file}")
        sys.exit(1)

    tmp_token = authenticate_on_host(secrets_file)
    import_token_to_volume(tmp_token)
