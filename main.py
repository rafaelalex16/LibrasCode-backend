import asyncio
import json
import logging
import os
from collections import defaultdict

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware

# carregando configurações do arquivo .env
load_dotenv()
SUPABASE_URL = os.getenv("SUPABASE_URL", "").rstrip("/")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY", "")
ORIGENS_PERMITIDAS = [origem.strip() for origem in os.getenv("ORIGENS_PERMITIDAS", "*").split(",")]

# false (padrão): ninguém precisa de login; quem se identifica como professor transmite.
# true: confere no Supabase o token do usuário e se ele é da turma.
LOGIN_ATIVO = os.getenv("LOGIN_ATIVO", "false").strip().lower() == "true"

# tempo para o navegador enviar o token depois de conectar
TEMPO_AUTENTICACAO = 10

logger = logging.getLogger("librascode")

# iniciando framework fastapi
app = FastAPI()

# configurando cors
app.add_middleware(
    CORSMiddleware,
    allow_origins=ORIGENS_PERMITIDAS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# conexões abertas, separadas por turma (cada turma é uma sala)
salas: dict[str, set[WebSocket]] = defaultdict(set)


async def verificar_acesso(token: str, turma_id: str) -> tuple[bool, bool]:
    """Confere no Supabase quem é o usuário e se ele participa da turma.

    Retorna (pode_entrar, eh_professor). A consulta usa o token do próprio usuário,
    então as regras de acesso (RLS) do banco decidem quais turmas ele enxerga.
    """
    if not SUPABASE_URL or not SUPABASE_ANON_KEY:
        logger.error("SUPABASE_URL e SUPABASE_ANON_KEY não configurados: conexão recusada")
        return False, False

    cabecalhos = {"apikey": SUPABASE_ANON_KEY, "Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(timeout=10) as cliente:
        usuario = await cliente.get(f"{SUPABASE_URL}/auth/v1/user", headers=cabecalhos)
        if usuario.status_code != 200:
            return False, False

        turma = await cliente.get(
            f"{SUPABASE_URL}/rest/v1/turmas",
            params={"id": f"eq.{turma_id}", "select": "professor_id"},
            headers=cabecalhos,
        )
        linhas = turma.json() if turma.status_code == 200 else []
        if not linhas:
            return False, False

        return True, linhas[0]["professor_id"] == usuario.json()["id"]


async def receber_identificacao(usuarioConectado: WebSocket) -> dict:
    """A primeira mensagem deve ser {"tipo": "auth", "token": "...", "papel": "aluno" | "professor"}.

    O token não vai na URL para não aparecer em logs.
    """
    mensagem = await asyncio.wait_for(usuarioConectado.receive_text(), TEMPO_AUTENTICACAO)
    dados = json.loads(mensagem)
    if not isinstance(dados, dict) or dados.get("tipo") != "auth":
        raise ValueError("primeira mensagem não é de identificação")
    return dados


# criando rota endpoint websocket: uma sala por turma
@app.websocket("/librasCodeWebsocket/{turma_id}")
async def websocket_endpoint(usuarioConectado: WebSocket, turma_id: str):

    # Aceita a conexão e espera a identificação do usuário
    await usuarioConectado.accept()
    try:
        identificacao = await receber_identificacao(usuarioConectado)
        if LOGIN_ATIVO:
            pode_entrar, eh_professor = await verificar_acesso(identificacao.get("token", ""), turma_id)
        else:
            pode_entrar, eh_professor = True, identificacao.get("papel") == "professor"
    except Exception:
        pode_entrar, eh_professor = False, False

    if not pode_entrar:
        await usuarioConectado.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    # Adiciona o usuário na sala da turma
    sala = salas[turma_id]
    sala.add(usuarioConectado)

    try:
        # Loop infinito: fica ouvindo mensagens o tempo todo
        while True:
            aulaTranscrita = await usuarioConectado.receive_text()

            # Só o professor da turma transmite a aula
            if not eh_professor:
                continue

            # Envia para os outros participantes da sala
            for estudante in list(sala):
                if estudante is usuarioConectado:
                    continue
                try:
                    await estudante.send_text(aulaTranscrita)
                except Exception:
                    # quem caiu sai da sala; o professor continua transmitindo
                    sala.discard(estudante)

    except WebSocketDisconnect:
        pass
    finally:
        # remove só a própria conexão e apaga a sala vazia
        sala.discard(usuarioConectado)
        if not sala:
            salas.pop(turma_id, None)
