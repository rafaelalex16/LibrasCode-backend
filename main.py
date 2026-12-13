import asyncio
import json
import logging
import os
import time
from collections import defaultdict
from contextlib import asynccontextmanager

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware

import ia

# carregando configurações do arquivo .env
load_dotenv()
SUPABASE_URL = os.getenv("SUPABASE_URL", "").rstrip("/")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY", "")
ORIGENS_PERMITIDAS = [origem.strip() for origem in os.getenv("ORIGENS_PERMITIDAS", "*").split(",")]

# false (padrão): ninguém precisa de login; quem se identifica como professor transmite.
# true: confere no Supabase o token do usuário e se ele é da turma.
LOGIN_ATIVO = os.getenv("LOGIN_ATIVO", "false").strip().lower() == "true"
# Sem login: se definido, só transmite quem informar este código no Modo Aula
CODIGO_PROFESSOR = os.getenv("CODIGO_PROFESSOR", "").strip()

# tempo para o navegador enviar o token depois de conectar
TEMPO_AUTENTICACAO = 10
# blocos de áudio maiores que isto são ignorados (um bloco de 3 segundos tem poucos KB)
TAMANHO_MAXIMO_AUDIO = 2 * 1024 * 1024
# se o servidor atrasar, descarta blocos antigos em vez de acumular atraso
TAMANHO_MAXIMO_FILA = 20
# O Whisper analisa sempre uma janela de 30 segundos: transcrever 6 trechos de até 5 s juntos custa pouco mais
# que transcrever um. Num computador lento, isso impede que o atraso cresça sem parar.
MAXIMO_TRECHOS_JUNTOS = 6

logger = logging.getLogger("librascode")


async def carregar_whisper_e_avisar() -> None:
    # O modelo pode levar minutos para baixar: quem já está conectado é avisado quando ficar pronto
    await asyncio.to_thread(ia.carregar_whisper)
    for turma_id in list(salas):
        await transmitir(turma_id, mensagem_capacidades())


@asynccontextmanager
async def ciclo_de_vida(_app: FastAPI):
    # Carrega o Whisper em segundo plano: o servidor já aceita conexões enquanto isso
    carregamento = asyncio.create_task(carregar_whisper_e_avisar())
    yield
    carregamento.cancel()


# iniciando framework fastapi
app = FastAPI(lifespan=ciclo_de_vida)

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
# falas esperando o pipeline de IA, em ordem, uma fila por sala
filas: dict[str, asyncio.Queue] = {}
processadores: dict[str, asyncio.Task] = {}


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


def mensagem_capacidades() -> str:
    return json.dumps({"tipo": "capacidades", "whisper": ia.whisper_pronto(), "gemini": ia.gemini_configurado()})


async def transmitir(turma_id: str, texto: str, exceto: WebSocket | None = None) -> None:
    """Envia para a sala; quem caiu sai da sala e os outros continuam recebendo."""
    sala = salas.get(turma_id, set())
    for participante in list(sala):
        if participante is exceto:
            continue
        try:
            await participante.send_text(texto)
        except Exception:
            sala.discard(participante)


def ler_bloco_de_audio(dados: bytes) -> dict | None:
    """Bloco binário: 4 bytes com o tamanho do cabeçalho, cabeçalho JSON e depois o áudio."""
    if len(dados) < 4 or len(dados) > TAMANHO_MAXIMO_AUDIO:
        return None
    tamanho = int.from_bytes(dados[:4], "big")
    try:
        cabecalho = json.loads(dados[4 : 4 + tamanho].decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    audio = dados[4 + tamanho :]
    if not isinstance(cabecalho, dict) or not audio:
        return None
    return {"tipo": "audio", "audios": [audio], "aula_id": cabecalho.get("aula_id"), "capturado_em": cabecalho.get("capturado_em")}


async def processar(item: dict) -> dict | None:
    """Whisper (se for áudio) e Gemini. Mede o tempo de cada etapa para a hipótese H4.

    Marca item["falhou"] quando a transcrição dá erro, para o professor ser avisado.
    """
    inicio = time.perf_counter()
    transcricao_ms = None
    if item["tipo"] == "audio":
        try:
            texto = await asyncio.to_thread(ia.transcrever, item["audios"])
        except Exception as erro:
            logger.warning("Não foi possível transcrever um bloco de áudio: %s", erro)
            item["falhou"] = True
            return None
        transcricao_ms = round((time.perf_counter() - inicio) * 1000)
        origem = "whisper"
    else:
        texto = item["texto"]
        origem = item.get("origem", "navegador")

    if not texto:
        return None  # bloco só com silêncio

    inicio_gemini = time.perf_counter()
    texto_sov, motivo_sem_sov = await ia.reestruturar_sov(texto)
    gemini_ms = round((time.perf_counter() - inicio_gemini) * 1000) if ia.gemini_configurado() else None

    return {
        "tipo": "final",
        "texto": texto,
        "texto_sov": texto_sov,
        # Por que a frase foi sem SOV: "limite" (pedidos por minuto do Gemini) ou "erro"; o professor é avisado
        "sem_sov": motivo_sem_sov if motivo_sem_sov in ("limite", "erro") else None,
        "aula_id": item.get("aula_id"),
        "origem": origem,
        "capturado_em": item.get("capturado_em"),
        "metricas": {
            "transcricao_ms": transcricao_ms,
            "gemini_ms": gemini_ms,
            "processamento_ms": round((time.perf_counter() - inicio) * 1000),
        },
    }


def mensagem_andamento(pendentes: int, falhou: bool = False) -> str:
    """Quantos trechos ainda esperam a transcrição (o professor acompanha; os alunos ignoram)."""
    return json.dumps({"tipo": "andamento", "pendentes": pendentes, "falhou": falhou})


def juntar_trechos(item: dict, fila: asyncio.Queue) -> dict | None:
    """Acrescenta ao item os trechos de áudio da mesma aula que já estavam esperando.

    Devolve o primeiro item que não pôde ser juntado (texto ou outra aula), para ser processado em seguida.
    """
    while item["tipo"] == "audio" and len(item["audios"]) < MAXIMO_TRECHOS_JUNTOS and not fila.empty():
        proximo = fila.get_nowait()
        if proximo["tipo"] != "audio" or proximo["aula_id"] != item["aula_id"]:
            return proximo
        item["audios"] += proximo["audios"]
    return None


async def processar_fila(turma_id: str) -> None:
    """Uma fila por sala: as falas chegam aos alunos na mesma ordem em que o professor falou."""
    fila = filas[turma_id]
    guardado = None
    while True:
        item = guardado or await fila.get()
        guardado = juntar_trechos(item, fila)
        resultado = await processar(item)
        if resultado:
            # Vai para todos, inclusive o professor, que guarda a fala no histórico
            await transmitir(turma_id, json.dumps(resultado, ensure_ascii=False))
        pendentes = fila.qsize() + (1 if guardado else 0)
        await transmitir(turma_id, mensagem_andamento(pendentes, item.get("falhou", False)))


def enfileirar(turma_id: str, item: dict) -> None:
    if turma_id not in filas:
        filas[turma_id] = asyncio.Queue(maxsize=TAMANHO_MAXIMO_FILA)
        processadores[turma_id] = asyncio.create_task(processar_fila(turma_id))
    fila = filas[turma_id]
    if fila.full():
        logger.warning("Sala %s atrasada: trecho mais antigo descartado", turma_id)
        fila.get_nowait()
    fila.put_nowait(item)


def encerrar_sala(turma_id: str) -> None:
    salas.pop(turma_id, None)
    filas.pop(turma_id, None)
    processador = processadores.pop(turma_id, None)
    if processador:
        processador.cancel()


async def receber_do_professor(turma_id: str, professor: WebSocket, mensagem: dict) -> None:
    # Áudio gravado pelo navegador: vai para o Whisper
    if mensagem.get("bytes") is not None:
        bloco = ler_bloco_de_audio(mensagem["bytes"])
        if bloco and ia.whisper_pronto():
            enfileirar(turma_id, bloco)
            await transmitir(turma_id, mensagem_andamento(filas[turma_id].qsize()))
        return

    texto = mensagem.get("text")
    if texto is None:
        return
    try:
        dados = json.loads(texto)
    except ValueError:
        dados = None

    # Frase final (transcrição do navegador ou anotação): passa pelo Gemini antes de ir para a turma
    if isinstance(dados, dict) and dados.get("tipo") == "final" and isinstance(dados.get("texto"), str):
        enfileirar(
            turma_id,
            {
                "tipo": "texto",
                "texto": dados["texto"].strip(),
                "origem": dados.get("origem", "navegador"),
                "aula_id": dados.get("aula_id"),
                "capturado_em": dados.get("capturado_em"),
            },
        )
        return

    # Texto parcial (enquanto o professor fala): vai direto para os alunos
    await transmitir(turma_id, texto, exceto=professor)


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
            eh_professor = identificacao.get("papel") == "professor"
            # Com código definido, quem diz ser professor precisa informá-lo; sem o código certo, não entra
            pode_entrar = not eh_professor or not CODIGO_PROFESSOR or identificacao.get("codigo") == CODIGO_PROFESSOR
    except Exception:
        pode_entrar, eh_professor = False, False

    if not pode_entrar:
        await usuarioConectado.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    # Adiciona o usuário na sala da turma
    sala = salas[turma_id]
    sala.add(usuarioConectado)

    # Avisa o que o servidor consegue fazer (o professor escolhe entre Whisper e o navegador)
    await usuarioConectado.send_text(mensagem_capacidades())

    try:
        # Loop infinito: fica ouvindo mensagens o tempo todo
        while True:
            mensagem = await usuarioConectado.receive()
            if mensagem["type"] == "websocket.disconnect":
                break

            # Só o professor da turma transmite a aula
            if eh_professor:
                await receber_do_professor(turma_id, usuarioConectado, mensagem)

    except WebSocketDisconnect:
        pass
    finally:
        # remove só a própria conexão e apaga a sala vazia
        sala.discard(usuarioConectado)
        if not sala:
            encerrar_sala(turma_id)
