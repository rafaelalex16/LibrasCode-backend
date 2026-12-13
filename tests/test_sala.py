"""Salas da aula ao vivo: transmissão, pipeline de IA (simulado) e regras de acesso."""

import asyncio
import json

import ia
import main
from tests.apoio import FalsoWS, bloco, entrar, esperar, preparar, sair


async def test_salas_separadas_e_professor_continua_quando_aluno_cai(monkeypatch):
    preparar(monkeypatch)
    prof, ana, caiu, outra = FalsoWS(), FalsoWS(), FalsoWS(quebrado=True), FalsoWS()
    conexoes = [(prof, await entrar(prof, "professor", "A")), (ana, await entrar(ana, "aluno", "A"))]
    t_caiu = await entrar(caiu, "aluno", "A")
    conexoes.append((outra, await entrar(outra, "aluno", "B")))

    await prof.fila.put(json.dumps({"tipo": "parcial", "texto": "agora vamos"}))
    await esperar()
    assert any(m.get("tipo") == "parcial" for m in ana.recebidas if isinstance(m, dict))
    assert not any(m.get("tipo") == "parcial" for m in outra.recebidas if isinstance(m, dict)), "turma B não recebe a turma A"
    assert caiu not in main.salas["A"] and prof in main.salas["A"], "aluno que caiu sai; professor continua"

    t_caiu.cancel()
    await sair(*conexoes)
    assert not main.salas and not main.filas and not main.processadores, "salas vazias são encerradas"


async def test_capacidades_ao_conectar(monkeypatch):
    preparar(monkeypatch)
    ana = FalsoWS()
    tarefa = await entrar(ana, "aluno")
    assert ana.recebidas[0] == {"tipo": "capacidades", "whisper": True, "gemini": True}
    await sair((ana, tarefa))


async def test_capacidades_avisadas_quando_whisper_termina_de_carregar(monkeypatch):
    preparar(monkeypatch)
    monkeypatch.setattr(ia, "_modelo", None)
    prof = FalsoWS()
    tarefa = await entrar(prof, "professor")
    assert prof.recebidas[0]["whisper"] is False

    monkeypatch.setattr(ia, "carregar_whisper", lambda: setattr(ia, "_modelo", object()))
    await main.carregar_whisper_e_avisar()
    assert prof.recebidas[-1] == {"tipo": "capacidades", "whisper": True, "gemini": True}
    await sair((prof, tarefa))


async def test_audio_transcrito_em_ordem_com_sov_e_tempos(monkeypatch):
    preparar(monkeypatch)
    prof, ana = FalsoWS(), FalsoWS()
    conexoes = [(prof, await entrar(prof, "professor")), (ana, await entrar(ana, "aluno"))]

    await prof.fila.put(bloco(b"audio-1"))
    await asyncio.sleep(0.005)
    await prof.fila.put(bloco(b"audio-2", capturado=4000))
    await esperar()
    finais = ana.finais()
    assert [m["texto"] for m in finais] == ["o laço while repete o bloco", "agora o for"]
    assert finais[0]["texto_sov"] == "Laço while bloco repete." and finais[0]["origem"] == "whisper"
    assert finais[0]["aula_id"] == "aula-1" and finais[0]["capturado_em"] == 1000
    metricas = finais[0]["metricas"]
    assert metricas["transcricao_ms"] is not None and metricas["gemini_ms"] is not None
    assert len(prof.finais()) == 2, "professor recebe as falas finais para salvar no histórico"
    await sair(*conexoes)


async def test_frase_do_navegador_passa_pelo_gemini_e_falha_vira_original(monkeypatch):
    preparar(monkeypatch)
    prof, ana = FalsoWS(), FalsoWS()
    conexoes = [(prof, await entrar(prof, "professor")), (ana, await entrar(ana, "aluno"))]

    await prof.fila.put(json.dumps({"tipo": "final", "texto": "agora o for", "aula_id": "a", "capturado_em": 9}))
    await prof.fila.put(json.dumps({"tipo": "final", "texto": "frase sem resposta", "origem": "anotacao"}))
    await esperar()
    navegador, sem_resposta = ana.finais()
    assert navegador["origem"] == "navegador" and navegador["texto_sov"] == "Agora for." and navegador["sem_sov"] is None
    assert sem_resposta["texto"] == "frase sem resposta" and sem_resposta["texto_sov"] is None
    assert sem_resposta["sem_sov"] == "erro" and sem_resposta["origem"] == "anotacao", "professor é avisado da falha"
    await sair(*conexoes)


async def test_entradas_invalidas_sao_ignoradas(monkeypatch):
    preparar(monkeypatch)
    prof, ana = FalsoWS(), FalsoWS()
    conexoes = [(prof, await entrar(prof, "professor")), (ana, await entrar(ana, "aluno"))]

    await prof.fila.put(bloco(b"silencio"))
    await prof.fila.put(bloco(b"corrompido"))
    await prof.fila.put(b"\x00\x00\x00\x09lixo")
    await ana.fila.put(bloco(b"audio-1"))
    await ana.fila.put(json.dumps({"tipo": "final", "texto": "aluno tentando transmitir"}))
    await esperar()
    assert ana.finais() == [], "silêncio, áudio corrompido, bloco malformado e mensagens de aluno não viram fala"

    monkeypatch.setattr(ia, "_modelo", None)
    await prof.fila.put(bloco(b"audio-1"))
    await esperar()
    assert ana.finais() == [], "Whisper indisponível: áudio ignorado"
    await sair(*conexoes)


async def test_codigo_do_professor_sem_login(monkeypatch):
    preparar(monkeypatch, codigo_professor="1234")
    sem_codigo, errado, certo, aluno = FalsoWS(), FalsoWS(), FalsoWS(), FalsoWS()
    await (await entrar(sem_codigo, "professor"))
    await (await entrar(errado, "professor", codigo="0000"))
    assert sem_codigo.fechado == 1008 and errado.fechado == 1008
    conexoes = [(certo, await entrar(certo, "professor", codigo="1234")), (aluno, await entrar(aluno, "aluno"))]
    assert certo.fechado is None and aluno.fechado is None, "aluno não precisa de código"
    await sair(*conexoes)


async def test_com_login_token_e_papel_vem_do_supabase(monkeypatch):
    preparar(monkeypatch, login=True)

    async def acesso(token, turma):
        return token in ("prof", "aluno"), token == "prof"

    monkeypatch.setattr(main, "verificar_acesso", acesso)
    intruso, aluno, finge_prof = FalsoWS(), FalsoWS(), FalsoWS()
    await (await entrar(intruso, "professor", token="outro"))
    assert intruso.fechado == 1008, "token inválido é recusado"

    conexoes = [(aluno, await entrar(aluno, "aluno", token="aluno")), (finge_prof, await entrar(finge_prof, "professor", token="aluno"))]
    await finge_prof.fila.put(json.dumps({"tipo": "parcial", "texto": "invasão"}))
    await esperar()
    assert not any(m.get("tipo") == "parcial" for m in aluno.recebidas), "aluno que diz ser professor não transmite"
    await sair(*conexoes)


async def test_primeira_mensagem_sem_identificacao_fecha(monkeypatch):
    preparar(monkeypatch)
    ws = FalsoWS()
    tarefa = asyncio.create_task(main.websocket_endpoint(ws, "geral"))
    await ws.fila.put("oi")
    await tarefa
    assert ws.fechado == 1008


async def test_whisper_lento_junta_os_trechos_em_vez_de_acumular_atraso(monkeypatch):
    preparar(monkeypatch)
    chamadas = []

    async def whisper_lento(_funcao, audios):
        chamadas.append(len(audios))
        await asyncio.sleep(0.15)
        return " ".join(audio.decode() for audio in audios)

    monkeypatch.setattr(main.asyncio, "to_thread", whisper_lento)
    prof, ana = FalsoWS(), FalsoWS()
    conexoes = [(prof, await entrar(prof, "professor")), (ana, await entrar(ana, "aluno"))]
    for n in range(7):
        await prof.fila.put(bloco(f"p{n}".encode(), capturado=1000 + n))
        await asyncio.sleep(0.005)
    await asyncio.sleep(0.5)

    finais = ana.finais()
    assert " ".join(m["texto"] for m in finais) == "p0 p1 p2 p3 p4 p5 p6", "nenhuma palavra se perde, na ordem"
    assert chamadas == [1, main.MAXIMO_TRECHOS_JUNTOS], "o que esperava na fila vai numa transcrição só"
    assert finais[1]["capturado_em"] == 1001, "o atraso é medido pelo trecho mais antigo"
    await sair(*conexoes)


async def test_professor_acompanha_os_trechos_em_espera_e_as_falhas(monkeypatch):
    preparar(monkeypatch)
    prof = FalsoWS()
    tarefa = await entrar(prof, "professor")
    await prof.fila.put(bloco(b"audio-1"))
    await esperar()
    andamento = [m for m in prof.recebidas if m.get("tipo") == "andamento"]
    assert andamento[0]["pendentes"] == 1 and andamento[-1] == {"tipo": "andamento", "pendentes": 0, "falhou": False}

    await prof.fila.put(bloco(b"corrompido"))
    await esperar()
    assert prof.recebidas[-1] == {"tipo": "andamento", "pendentes": 0, "falhou": True}, "falha não fica escondida"
    await sair((prof, tarefa))
