"""Pipeline de IA do LibrasCode.

1. Whisper-base (faster-whisper, int8 na CPU): transforma o áudio do professor em texto.
2. Gemini: reescreve a frase em português simples na ordem SOV usada na Libras.
Se o Whisper não carregar, o professor usa a transcrição do navegador; se o Gemini falhar, vai a frase original.
"""

import io
import logging
import os
import time
from collections import deque

import httpx
from dotenv import load_dotenv

load_dotenv()

WHISPER_ATIVO = os.getenv("WHISPER_ATIVO", "true").strip().lower() == "true"
WHISPER_MODELO = os.getenv("WHISPER_MODELO", "base")
GEMINI_CHAVE = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODELO = os.getenv("GEMINI_MODELO", "gemini-2.5-flash")
GEMINI_TEMPO_LIMITE = float(os.getenv("GEMINI_TEMPO_LIMITE", "3"))
# Plano gratuito do Gemini tem limite de pedidos por minuto: acima dele, vai a frase original
GEMINI_MAXIMO_POR_MINUTO = int(os.getenv("GEMINI_MAXIMO_POR_MINUTO", "10"))

# Com vozes ao fundo ou pedaços de palavra, o Whisper inventa frases. Estes são os limites que ele mesmo usa para
# desconfiar do resultado. Nas medições, a fala nítida ficou longe deles: confiança de -0,2 a -0,6 e repetição de 0,9.
CONFIANCA_MINIMA = -1.0
REPETICAO_MAXIMA = 2.4
CHANCE_MAXIMA_DE_NAO_SER_FALA = 0.6

logger = logging.getLogger("librascode.ia")

_modelo = None
_pedidos_gemini: deque[float] = deque()


def carregar_whisper() -> None:
    """Carrega o modelo uma vez (na primeira vez baixa cerca de 150 MB). Bloqueante: rodar em outra thread."""
    global _modelo
    if not WHISPER_ATIVO:
        return
    try:
        from faster_whisper import WhisperModel

        # int8 na CPU: cabe nos computadores de 4 GB de RAM dos laboratórios
        _modelo = WhisperModel(WHISPER_MODELO, device="cpu", compute_type="int8")
        logger.info("Whisper %s carregado", WHISPER_MODELO)
    except Exception as erro:
        logger.warning("Whisper indisponível (%s): o professor usará a transcrição do navegador", erro)


def whisper_pronto() -> bool:
    return _modelo is not None


def gemini_configurado() -> bool:
    return bool(GEMINI_CHAVE)


def _parece_fala(segmento) -> bool:
    return (
        segmento.avg_logprob >= CONFIANCA_MINIMA
        and segmento.compression_ratio <= REPETICAO_MAXIMA
        and segmento.no_speech_prob <= CHANCE_MAXIMA_DE_NAO_SER_FALA
    )


def _transcrever_som(som) -> tuple[str, bool]:
    """Devolve o texto e se alguma frase foi descartada por parecer inventada."""
    segmentos, _ = _modelo.transcribe(
        som,
        language="pt",
        beam_size=1,  # mais rápido; os blocos são curtos
        vad_filter=True,  # ignora os silêncios
        condition_on_previous_text=False,
        temperature=0,  # sem isso, quando está inseguro ele tenta de novo sorteando palavras (inventa mais e demora)
    )
    segmentos = list(segmentos)
    aceitos = [segmento.text.strip() for segmento in segmentos if _parece_fala(segmento)]
    return " ".join(aceitos).strip(), len(aceitos) < len(segmentos)


def transcrever(audios: list[bytes]) -> str:
    """Transcreve, de uma vez, blocos seguidos de áudio (WebM/Opus ou MP4 gravados pelo navegador).

    Bloqueante: rodar em outra thread.
    """
    import numpy
    from faster_whisper.audio import decode_audio

    sons = [decode_audio(io.BytesIO(audio)) for audio in audios]
    texto, descartou = _transcrever_som(numpy.concatenate(sons))
    if descartou and len(sons) > 1:
        # O Whisper dá uma nota só para o áudio junto: separando, sai o trecho com ruído e fica a fala dos outros
        texto = " ".join(filter(None, (_transcrever_som(som)[0] for som in sons)))
    return texto


INSTRUCOES_SOV = (
    "Você ajuda estudantes surdos numa aula de programação em Python. "
    "Reescreva a frase do professor em português simples, na ordem Sujeito-Objeto-Verbo (SOV) usada na Libras, "
    "sem artigos e sem palavras desnecessárias. Exemplos: "
    "'O computador mostra a mensagem na tela' -> 'Computador mensagem na tela mostra.'; "
    "'o laço while repete o bloco enquanto a condição for verdadeira' -> 'Laço while bloco repete enquanto condição verdadeira.' "
    "Mantenha os nomes dos comandos de Python (print, input, if, else, for, while, def, list...) exatamente como estão. "
    "Não explique nada. Responda apenas com a frase reescrita."
)


def _dentro_do_limite() -> bool:
    """Janela de 60 segundos com no máximo GEMINI_MAXIMO_POR_MINUTO pedidos."""
    agora = time.monotonic()
    while _pedidos_gemini and agora - _pedidos_gemini[0] > 60:
        _pedidos_gemini.popleft()
    if len(_pedidos_gemini) >= GEMINI_MAXIMO_POR_MINUTO:
        return False
    _pedidos_gemini.append(agora)
    return True


async def reestruturar_sov(texto: str) -> tuple[str | None, str | None]:
    """Pede ao Gemini a frase em ordem SOV.

    Devolve (frase_sov, motivo). Sem a frase, o motivo explica: "sem_chave", "limite" (pedidos por minuto)
    ou "erro" (falha, resposta vazia ou tempo limite). Quem chama envia a frase original nesses casos.
    """
    if not GEMINI_CHAVE:
        return None, "sem_chave"
    if not texto.strip():
        return None, None
    if not _dentro_do_limite():
        return None, "limite"

    configuracao: dict = {"temperature": 0.2, "maxOutputTokens": 200}
    if "2.5-flash" in GEMINI_MODELO:
        # Sem "raciocínio" extra: a resposta chega mais rápido (meta de menos de 4 segundos)
        configuracao["thinkingConfig"] = {"thinkingBudget": 0}

    corpo = {
        "systemInstruction": {"parts": [{"text": INSTRUCOES_SOV}]},
        "contents": [{"role": "user", "parts": [{"text": texto}]}],
        "generationConfig": configuracao,
    }
    try:
        async with httpx.AsyncClient(timeout=GEMINI_TEMPO_LIMITE) as cliente:
            resposta = await cliente.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODELO}:generateContent",
                headers={"x-goog-api-key": GEMINI_CHAVE},
                json=corpo,
            )
        if resposta.status_code == 429:
            return None, "limite"
        if resposta.status_code != 200:
            logger.warning("Gemini respondeu %s: %s", resposta.status_code, resposta.text[:200])
            return None, "erro"
        partes = resposta.json()["candidates"][0]["content"]["parts"]
        sov = "".join(parte.get("text", "") for parte in partes).strip()[:2000]
        return (sov, None) if sov else (None, "erro")
    except Exception as erro:
        logger.warning("Gemini indisponível (%s): enviando a frase original", erro)
        return None, "erro"
