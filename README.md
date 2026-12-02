# Criador Automático de YouTube Shorts

Este programa transforma vídeos longos do YouTube em **séries de YouTube Shorts** prontas a publicar (**Parte 1**, **Parte 2**, etc.):

1. Escuta um **Canal Principal** (de onde tira a voz/áudio e o assunto).
2. Escolhe os melhores momentos (20 a 59 segundos) e cria legendas automáticas.
3. Junta essa voz com a imagem de um **Canal de Vídeos Satisfatórios** (à tua escolha).
4. Mostra-te os vídeos prontos numa página privada no teu computador para **aprovares antes de publicar**.

> **Nota de segurança:** Por defeito, o programa vem em **Modo de Teste** (`DRY_RUN=true`). Ele cria os vídeos para tu veres, mas **não publica nada no YouTube** até tu mudares essa opção.

---

## Passo 1: Instalar 2 programas gratuitos (só na primeira vez)

Se já tens **Docker Desktop** e **Python** no computador, salta para o **Passo 2**.

1. **Docker Desktop** *(cria uma "caixa fechada" segura onde o programa corre)*:
   - Descarrega e instala em: https://www.docker.com/products/docker-desktop/
   - Depois de instalar, abre o **Docker Desktop** e espera até aparecer no canto inferior esquerdo que está ligado (*Engine running* / ícone verde).
   - **Importante:** Sempre que quiseres usar o programa, o Docker Desktop tem de estar aberto.

2. **Python** *(para abrir o painel de controlo no teu navegador)*:
   - Descarrega em: https://www.python.org/downloads/
   - ⚠️ **MUITO IMPORTANTE na instalação:** Antes de clicar em *Install Now*, marca a caixinha em baixo que diz **"Add Python to PATH"**.

---

## Passo 2: Obter as 2 Chaves Gratuitas da Google

O programa precisa de 2 códigos gratuitos da Google para funcionar:

### A) Chave da Inteligência Artificial (Gemini) — *escolhe os cortes*
1. Entra em: https://aistudio.google.com/ e faz login com a tua conta Google.
2. Clica em **Get API key** → **Create API key**.
3. Copia o código que aparece (começa por `AIza...`) e guarda-o num bloco de notas.

### B) Chave do YouTube (Data API v3) — *deteta vídeos novos nos canais*
1. Entra em: https://console.cloud.google.com/ e faz login.
2. Em cima, cria um projeto novo (ex.: `Shorts`).
3. Na barra de pesquisa em cima, escreve **`YouTube Data API v3`**, clica no resultado e carrega no botão azul **Ativar (Enable)**.
4. No menu esquerdo, vai a **Credenciais (Credentials)** → **+ Criar Credenciais (+ Create Credentials)** → **Chave de API (API key)**.
5. Copia esse código (também começa por `AIza...`).

---

## Passo 3: Escolher os Canais e Colar as Chaves

1. Abre a pasta `shorts-sandbox`.
2. Procura o ficheiro chamado **`.env`** *(se o Windows esconder o nome, é o ficheiro do tipo `ENV` ou sem nome antes do ponto)*.
3. Clica com o **botão direito** em cima do `.env` → **Abrir com** → **Bloco de Notas**.
4. Preenche apenas estas 4 linhas (deixa o resto igual) e **guarda (`Ctrl + S`)**:

```env
GEMINI_API_KEYS=COLA_AQUI_A_CHAVE_DO_GEMINI
YOUTUBE_API_KEYS=COLA_AQUI_A_CHAVE_DO_YOUTUBE

SOURCE_CHANNEL_URL=https://www.youtube.com/@canal_que_tem_a_voz
BACKGROUND_CHANNEL_URL=https://www.youtube.com/@canal_de_videos_satisfatorios
```

> **Dica — Estilo de vídeo (`BACKGROUND_LAYOUT`):**
> - `fullscreen` → Mostra só o vídeo satisfatório no ecrã todo + a voz do canal principal.
> - `split` → Divide o ecrã ao meio (vídeo principal em cima, vídeo satisfatório em baixo).

---

## Passo 4: Ligar o Programa (Modo Teste)

1. Certifica-te de que o **Docker Desktop** está aberto.
2. Abre a pasta `shorts-sandbox`, clica numa zona vazia com o **botão direito do rato** e escolhe **Abrir no Terminal** (ou *Open PowerShell window here*).
3. Copia e cola este comando e carrega em **Enter**:

   ```powershell
   docker compose -p shorts-sandbox up -d --build
   ```
   *(Na primeira vez demora cerca de 2 a 4 minutos enquanto prepara tudo. Nas vezes seguintes demora 5 segundos.)*

4. Agora instala as ferramentas do painel (só na 1.ª vez) e abre o painel:

   ```powershell
   pip install fastapi uvicorn pydantic pyyaml google-auth-oauthlib
   ```
   ```powershell
   python -m src.web
   ```

5. Abre o teu navegador (Chrome, Edge, etc.) e entra neste endereço:
   👉 **http://127.0.0.1:8080**

---

## Passo 5: Ver e Aprovar os Shorts

No painel **http://127.0.0.1:8080**:
1. Em cima vês se o sistema está **● Worker Ativo**.
2. Quando o programa terminar de cortar e legendar um vídeo, os Shorts aparecem na lista **Fila de Aprovação Manual**.
3. Clica em **Ver** para assistir ao vídeo completo com legendas antes de qualquer publicação.
4. Clica em **Aprovar** nos clipes que quiseres publicar.

*(Como está em Modo de Teste `DRY_RUN=true`, ao clicar em Aprovar ele simula a publicação para confirmar que tudo correu bem, sem enviar nada para o YouTube.)*

---

## Passo 6: Publicar de Verdade no Teu Canal (quando estiveres pronto)

Quando já tiveres testado e gostado dos vídeos gerados:

1. **Dar permissão ao teu canal do YouTube (só 1 vez):**
   - No mesmo site da Google (https://console.cloud.google.com/) → **Credenciais** → **+ Criar Credenciais** → **ID do cliente OAuth (OAuth client ID)**.
   - Se pedir para configurar o *Ecrã de Consentimento*, escolhe **Externo (External)**, dá um nome qualquer, guarda e adiciona o teu próprio email em **Utilizadores de teste (Test users)**.
   - Em Tipo de aplicação, escolhe **App de computador (Desktop app)** → **Criar** → **Transferir JSON**.
   - Muda o nome desse ficheiro descarregado para **`client_secrets.json`** e coloca-o dentro da pasta `shorts-sandbox`.
   - No terminal da pasta, corre:
     ```powershell
     python -m src.auth
     ```
   - Vai abrir o navegador para entrares na tua conta Google e clicares em **Permitir**.

2. **Desligar o Modo de Teste:**
   - Abre o ficheiro `.env` no Bloco de Notas e muda `DRY_RUN=true` para:
     ```env
     DRY_RUN=false
     ```
   - Guarda (`Ctrl + S`) e aplica a alteração com este comando no terminal:
     ```powershell
     docker compose -p shorts-sandbox up -d
     ```

A partir daí, tudo o que aprovares no painel **http://127.0.0.1:8080** vai diretamente para o teu YouTube (máximo de 3 vídeos por dia por defeito, já com título, descrição, `#Shorts`, playlist e comentário a ligar Parte 1 → Parte 2).

---

## Como Parar ou Apagar Tudo do PC

- **Pausar o programa** *(podes ligar novamente depois)*:
  ```powershell
  docker compose -p shorts-sandbox stop
  ```

- **Apagar TUDO do computador com 1 clique** *(remove contentores, base de dados, vídeos temporários e desliga o acesso à tua conta Google)*:
  - **Pelo painel web:** Em **http://127.0.0.1:8080**, vai ao quadrado vermelho em baixo, escreve **`APAGAR`** e clica em **Destruir Ambiente (Nuke)**.
  - **Ou pelo terminal:** escreve `.\nuke.ps1` e carrega em Enter.

---

## Se Algo Der Errado (Resolução Rápida)

| Problema | Solução |
| :--- | :--- |
| **"docker is not recognized" ou erro de ligação** | Abre o **Docker Desktop** no Menu Iniciar e espera 30 segundos até ficar ativo. |
| **"python is not recognized"** | Reinstala o Python e garante que marcas **"Add Python to PATH"** no primeiro ecrã. |
| **O site `127.0.0.1:8080` não abre** | O terminal onde correste `python -m src.web` tem de ficar aberto enquanto usas o painel. |
| **Demora muito no 1.º vídeo** | Na primeira utilização, o programa descarrega o modelo de voz (Whisper) para o teu PC (~500 MB). Nos vídeos seguintes já é imediato. |
| **Quero ver o que o programa está a fazer agora** | Corre no terminal: `docker compose -p shorts-sandbox logs -f worker` |
