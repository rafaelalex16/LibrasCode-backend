"""Bibliotecas de verdade (sem baixar o modelo): pega versões incompatíveis, que os testes simulados não veem."""

import io
import math
import struct
import wave
from types import SimpleNamespace

from faster_whisper import WhisperModel  # noqa: F401 - falha aqui se faltar alguma dependência do Whisper
from faster_whisper.audio import decode_audio

import ia


def gravar_som() -> io.BytesIO:
    arquivo = io.BytesIO()
    with wave.open(arquivo, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(48000)
        audio.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 20))) for i in range(48000)))
    arquivo.seek(0)
    return arquivo


def test_whisper_consegue_abrir_o_audio():
    # 1 segundo de áudio vira 16000 amostras, o formato que o Whisper usa
    assert abs(len(decode_audio(gravar_som())) - 16000) < 100


def test_frase_inventada_pelo_whisper_e_descartada(monkeypatch):
    opcoes = {}

    def transcribe(_audio, **recebidas):
        opcoes.update(recebidas)
        # (texto, confiança, repetição, chance de não ser fala): medidos com fala real e com vozes ao fundo
        medidos = [
            (" Use a função print.", -0.32, 0.9, 0.01),
            (" E aí, vamos ver, vamos ver.", -1.60, 1.2, 0.49),
            (" a gente vai ver a gente, a gente vai ver a gente, a gente vai ver", -0.19, 6.0, 0.26),
            (" de ter sido a gente", -0.22, 1.1, 0.72),
        ]
        nomes = ("text", "avg_logprob", "compression_ratio", "no_speech_prob")
        return [SimpleNamespace(**dict(zip(nomes, medido))) for medido in medidos], None

    monkeypatch.setattr(ia, "_modelo", SimpleNamespace(transcribe=transcribe))
    assert ia.transcrever([gravar_som().getvalue()]) == "Use a função print."
    assert opcoes["temperature"] == 0, "sem novas tentativas no chute quando o Whisper está inseguro"


def test_ruido_num_trecho_nao_apaga_a_fala_dos_trechos_vizinhos(monkeypatch):
    def segmento(texto, repeticao):
        return SimpleNamespace(text=texto, avg_logprob=-0.2, compression_ratio=repeticao, no_speech_prob=0.0)

    separados = iter([segmento("Use a função print.", 0.9), segmento("vamos ver vamos ver", 7.0), segmento("E pronto.", 0.9)])

    def transcribe(som, **_opcoes):
        # Juntos, os trechos dividem a mesma nota: o ruído do meio estraga a nota da fala também
        juntos = len(som) > 20000
        return [segmento("Use a função print. vamos ver vamos ver E pronto.", 7.0) if juntos else next(separados)], None

    monkeypatch.setattr(ia, "_modelo", SimpleNamespace(transcribe=transcribe))
    assert ia.transcrever([gravar_som().getvalue()] * 3) == "Use a função print. E pronto."
