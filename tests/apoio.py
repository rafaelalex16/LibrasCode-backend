"""Peças de teste compartilhadas: WebSocket simulado e preparação do servidor."""

import asyncio
import json

from fastapi import WebSocketDisconnect

import ia
import main


class FalsoWS:
    """WebSocket simulado: as mensagens recebidas pelo servidor entram por fila; as enviadas ficam em `recebidas`."""

    def __init__(self, quebrado: bool = False):
        self.quebrado = quebrado
        self.fila: asyncio.Queue = asyncio.Queue()
        self.recebidas: list = []
        self.fechado: int | None = None

    async def accept(self):
        pass

    async def receive_text(self):
        item = await self.fila.get()
        if item is None:
            raise WebSocketDisconnect()
        return item

    async def receive(self):
        item = await self.fila.get()
        if item is None:
            return {"type": "websocket.disconnect"}
        if isinstance(item, bytes):
            return {"type": "websocket.receive", "bytes": item}
        return {"type": "websocket.receive", "text": item}

    async def send_text(self, texto: str):
        if self.quebrado:
            raise RuntimeError("conexão caiu")
        self.recebidas.append(json.loads(texto) if texto.startswith("{") else texto)

    async def close(self, code: int = 1000):
        self.fechado = code

    def finais(self) -> list[dict]:
        return [m for m in self.recebidas if isinstance(m, dict) and m.get("tipo") == "final"]


async def _sem_thread(funcao, *args):
    return funcao(*args)


TRANSCRICOES = {b"audio-1": "o laço while repete o bloco", b"audio-2": "agora o for", b"silencio": ""}
RESPOSTAS_GEMINI = {"o laço while repete o bloco": "Laço while bloco repete.", "agora o for": "Agora for."}


def transcrever_falso(audios: list[bytes]) -> str:
    if b"corrompido" in audios:
        raise ValueError("áudio inválido")
    return " ".join(filter(None, (TRANSCRICOES.get(audio, audio.decode()) for audio in audios)))


async def gemini_falso(texto: str):
    # A primeira frase demora mais: a ordem de chegada aos alunos deve continuar a mesma
    await asyncio.sleep(0.02 if "while" in texto else 0)
    sov = RESPOSTAS_GEMINI.get(texto)
    return (sov, None) if sov else (None, "erro")


def preparar(monkeypatch, login: bool = False, codigo_professor: str = "") -> None:
    """Servidor limpo, com Whisper e Gemini simulados."""
    main.salas.clear()
    main.filas.clear()
    main.processadores.clear()
    monkeypatch.setattr(main, "LOGIN_ATIVO", login)
    monkeypatch.setattr(main, "CODIGO_PROFESSOR", codigo_professor)
    monkeypatch.setattr(main.asyncio, "to_thread", _sem_thread)
    monkeypatch.setattr(ia, "_modelo", object())
    monkeypatch.setattr(ia, "transcrever", transcrever_falso)
    monkeypatch.setattr(ia, "GEMINI_CHAVE", "chave-de-teste")
    monkeypatch.setattr(ia, "reestruturar_sov", gemini_falso)


def bloco(audio: bytes, aula: str = "aula-1", capturado: int = 1000) -> bytes:
    """Mesmo formato que o navegador do professor envia."""
    cabecalho = json.dumps({"aula_id": aula, "capturado_em": capturado}).encode()
    return len(cabecalho).to_bytes(4, "big") + cabecalho + audio


async def entrar(ws: FalsoWS, papel: str, sala: str = "geral", **extra) -> asyncio.Task:
    tarefa = asyncio.create_task(main.websocket_endpoint(ws, sala))
    await ws.fila.put(json.dumps({"tipo": "auth", "token": extra.pop("token", ""), "papel": papel, **extra}))
    await asyncio.sleep(0.01)
    return tarefa


async def esperar() -> None:
    await asyncio.sleep(0.1)


async def sair(*conexoes: tuple[FalsoWS, asyncio.Task]) -> None:
    for ws, _ in conexoes:
        await ws.fila.put(None)
    await asyncio.gather(*(tarefa for _, tarefa in conexoes), return_exceptions=True)
