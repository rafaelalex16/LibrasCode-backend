"""Chamada ao Gemini (rede simulada) e limite de pedidos por minuto."""

import json

import httpx

import ia

pedidos: list[httpx.Request] = []
# Guardado antes de qualquer troca, para cada teste partir do cliente de verdade
CLIENTE_ORIGINAL = httpx.AsyncClient


def usar_resposta(monkeypatch, status: int, corpo: dict) -> None:
    """Troca a rede por uma resposta fixa e guarda os pedidos feitos."""
    pedidos.clear()

    def responder(pedido: httpx.Request) -> httpx.Response:
        pedidos.append(pedido)
        return httpx.Response(status, json=corpo)

    class ClienteFalso(CLIENTE_ORIGINAL):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(responder)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(ia.httpx, "AsyncClient", ClienteFalso)
    monkeypatch.setattr(ia, "GEMINI_CHAVE", "chave-teste")
    monkeypatch.setattr(ia, "GEMINI_MODELO", "gemini-2.5-flash")
    ia._pedidos_gemini.clear()


RESPOSTA_OK = {"candidates": [{"content": {"parts": [{"text": " Computador mensagem tela mostra. "}]}}]}


async def test_sem_chave_nao_chama(monkeypatch):
    usar_resposta(monkeypatch, 200, RESPOSTA_OK)
    monkeypatch.setattr(ia, "GEMINI_CHAVE", "")
    assert await ia.reestruturar_sov("o print mostra") == (None, "sem_chave")
    assert pedidos == []


async def test_pedido_e_resposta(monkeypatch):
    usar_resposta(monkeypatch, 200, RESPOSTA_OK)
    assert await ia.reestruturar_sov("o computador mostra a mensagem na tela") == ("Computador mensagem tela mostra.", None)
    pedido = pedidos[-1]
    corpo = json.loads(pedido.content)
    assert str(pedido.url) == "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    assert pedido.headers["x-goog-api-key"] == "chave-teste" and "key=" not in str(pedido.url), "chave no cabeçalho"
    assert corpo["generationConfig"]["thinkingConfig"]["thinkingBudget"] == 0
    assert "SOV" in corpo["systemInstruction"]["parts"][0]["text"]


async def test_erros_viram_motivo(monkeypatch):
    usar_resposta(monkeypatch, 429, {"error": "limite"})
    assert await ia.reestruturar_sov("frase") == (None, "limite")
    usar_resposta(monkeypatch, 500, {"error": "falha"})
    assert await ia.reestruturar_sov("frase") == (None, "erro")
    usar_resposta(monkeypatch, 200, {"candidates": []})
    assert await ia.reestruturar_sov("frase") == (None, "erro")


async def test_limite_por_minuto_evita_pedidos_demais(monkeypatch):
    usar_resposta(monkeypatch, 200, RESPOSTA_OK)
    monkeypatch.setattr(ia, "GEMINI_MAXIMO_POR_MINUTO", 2)
    assert (await ia.reestruturar_sov("um"))[1] is None
    assert (await ia.reestruturar_sov("dois"))[1] is None
    assert await ia.reestruturar_sov("três") == (None, "limite")
    assert len(pedidos) == 2, "o terceiro pedido nem sai do servidor"
