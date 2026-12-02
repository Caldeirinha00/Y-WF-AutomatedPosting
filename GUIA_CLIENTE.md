# Guia de Utilização — Gerador Automático de YouTube Shorts

Este guia explica passo a passo como configurar, testar, aprovar e publicar séries de **YouTube Shorts** a partir de dois canais:
- **Canal Principal (`SOURCE_CHANNEL_URL`)**: de onde vêm o **áudio**, a transcrição e os momentos de corte.
- **Canal de Fundo (`BACKGROUND_CHANNEL_URL`)**: de onde vêm os **vídeos satisfatórios / engajantes** para a imagem.

---

## 1. Pré-requisitos no PC

1. **Docker Desktop** instalado e aberto (ícone da baleia ativo na barra de tarefas).
2. **Python 3.10+** instalado (para correr o painel de controlo local e autenticação).
   Instalar dependências do painel no host (apenas 1 vez):
   ```powershell
   pip install fastapi uvicorn pydantic pyyaml google-auth-oauthlib
   ```

---

## 2. Configurar Canais e Chaves (`.env`)

Abre o ficheiro `.env` na pasta `shorts-sandbox` com o Bloco de Notas (ou VS Code) e preenche:

```env
# 1. Chave Gemini (IA que escolhe os melhores cortes de 20 a 59s)
# Obtém em: https://aistudio.google.com/
GEMINI_API_KEYS=tua_chave_gemini_1,tua_chave_gemini_2

# 2. Chave YouTube Data API v3 (para detetar novos vídeos nos canais)
# Obtém em: https://console.cloud.google.com/apis/library/youtube.googleapis.com
YOUTUBE_API_KEYS=tua_chave_youtube_1,tua_chave_youtube_2

# 3. Canais
SOURCE_CHANNEL_URL=https://www.youtube.com/@canal_principal_audio
BACKGROUND_CHANNEL_URL=https://www.youtube.com/@canal_videos_satisfatorios

# Layout: "fullscreen" (só vídeo satisfatório + áudio do canal principal)
# ou "split" (ecrã dividido: vídeo principal em cima, satisfatório em baixo)
BACKGROUND_LAYOUT=fullscreen

# 4. Segurança inicial (recomendado começar com true)
DRY_RUN=true
REQUIRE_APPROVAL=true
```

> **Dica:** Se colocares várias chaves separadas por vírgula em `GEMINI_API_KEYS` ou `YOUTUBE_API_KEYS`, o sistema troca automaticamente de chave se uma atingir o limite diário.

---

## 3. Ligar o Sistema (Modo Teste Seguro)

Abre o PowerShell dentro da pasta `shorts-sandbox` e executa:

1. **Construir e iniciar os contentores isolados:**
   ```powershell
   docker compose -p shorts-sandbox up -d --build
   ```
   *(Na primeira vez demora alguns minutos a descarregar o Python, `ffmpeg` e o Whisper.)*

2. **Abrir o Painel de Controlo no teu PC:**
   ```powershell
   python -m src.web
   ```
   Abre o browser em **[http://127.0.0.1:8080](http://127.0.0.1:8080)**.

---

## 4. Como Testar Sem Publicar Nada (`DRY_RUN=true`)

Com `DRY_RUN=true`:
1. O sistema monitoriza o canal principal (a cada `30` minutos) ou processa imediatamente qualquer ficheiro `.mp4` que copies para a pasta de entrada do volume `/data/input`.
2. Gera os Shorts em `1080x1920` com legendas queimadas, overlay `PARTE X/Y` e áudio normalizado.
3. Os clipes ficam listados em **[http://127.0.0.1:8080](http://127.0.0.1:8080)** na **Fila de Aprovação Manual**.
4. Clica em **Ver** para assistir ao vídeo diretamente no navegador e em **Aprovar** para simular a publicação.
5. Para ver os logs em tempo real:
   ```powershell
   docker compose -p shorts-sandbox logs -f worker
   ```

---

## 5. Passar para Publicação Real no YouTube

Quando estiveres satisfeito com os vídeos gerados em teste:

1. **Criar credencial OAuth na Google Cloud Console:**
   - Vai a *APIs & Services → Credentials → Create Credentials → OAuth client ID*.
   - Escolhe **Desktop app** e descarrega o ficheiro JSON.
   - Guarda-o como `client_secrets.json` dentro da pasta `shorts-sandbox\`.

2. **Autorizar o teu canal de YouTube (1 vez):**
   ```powershell
   python -m src.auth
   ```
   Vai abrir o browser para fazeres login na conta Google do canal onde queres publicar os Shorts. O token é enviado para o volume seguro do Docker e apagado do teu PC.

3. **Ativar publicação real no `.env`:**
   Altera no `.env`:
   ```env
   DRY_RUN=false
   REQUIRE_APPROVAL=true
   DAILY_UPLOAD_LIMIT=3
   ```
   Reinicia o worker para aplicar:
   ```powershell
   docker compose -p shorts-sandbox up -d
   ```

> **Recomendação:** Mantém `REQUIRE_APPROVAL=true` para continuar a aprovar cada Short em `http://127.0.0.1:8080` antes de subir para o teu canal.

---

## 6. Parar ou Apagar Tudo com 1 Clique ("Nuke")

- **Apenas pausar o sistema** (mantém vídeos e base de dados):
  ```powershell
  docker compose -p shorts-sandbox stop
  ```

- **Apagar 100% do ambiente do PC** (contentores, base de dados, tokens OAuth e vídeos temporários):
  - **Pelo Painel Web:** Em [http://127.0.0.1:8080](http://127.0.0.1:8080), escreve `APAGAR` na Zona de Perigo e clica em **Destruir Ambiente (Nuke)**.
  - **Pela consola:**
    ```powershell
    .\nuke.ps1
    ```
  - Opções úteis do `nuke.ps1`:
    - `.\nuke.ps1 -KeepModels` → apaga tudo menos os modelos Whisper já descarregados (reinício mais rápido no futuro).
    - `.\nuke.ps1 -WithRemote` → além de apagar tudo localmente, também apaga do YouTube os Shorts que foram publicados por este sistema.
