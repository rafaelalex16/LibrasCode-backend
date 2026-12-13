# 🚀 LibrasCode - Back-end API

O **LibrasCode Back-end** é o cérebro que faz a ponte entre o professor e os alunos. Ele é responsável por receber o texto falado pelo professor e enviá-lo, em tempo real através de sockets, para todos os alunos que estão assistindo à aula.

---

## 🛠 Tecnologias e Stack
* **Linguagem:** Python 3.x
* **Framework:** [FastAPI](https://fastapi.tiangolo.com/) (Framework moderno e assíncrono)
* **Servidor:** [Uvicorn](https://www.uvicorn.org/) (Servidor ASGI de alto desempenho)
* **Comunicação:** Protocolo WebSocket (Full-duplex para tempo real)
* **Banco de dados e login:** [Supabase](https://supabase.com/) (PostgreSQL + Auth)

---

## 🏗 Arquitetura do Sistema
O back-end atua como o **Hub de Dados** da aplicação, gerenciando o ciclo de vida das conexões e a propagação de mensagens entre os clientes (estudantes e professores).

* Cada **turma é uma sala**: a fala do professor só chega aos alunos daquela turma.
* Ao conectar, o navegador envia o token de login do Supabase. O servidor confere no Supabase quem é o usuário e se ele participa da turma; só o professor da turma pode transmitir.
* Se a conexão de um aluno cair, só ele sai da sala e o professor continua transmitindo.

## 🤖 Pipeline de IA
1. **Whisper-base** (`ia.py`, com [faster-whisper](https://github.com/SYSTRAN/faster-whisper) em int8 na CPU, para caber em 4 GB de RAM): o navegador do professor envia blocos de áudio cortados nas pausas da fala (de 1,2 a 5 segundos, sem partir palavras; blocos só de silêncio não são enviados) e o servidor transcreve em português. Na primeira execução o modelo é baixado (cerca de 150 MB).
2. **Gemini**: reescreve cada frase em português simples na ordem SOV da Libras; é essa versão que o avatar VLibras sinaliza. Precisa de `GEMINI_API_KEY` no `.env` (chave gratuita em [Google AI Studio](https://aistudio.google.com/apikey)). O plano gratuito limita os pedidos por minuto: o servidor respeita `GEMINI_MAXIMO_POR_MINUTO` (padrão 10) e, acima dele, envia a frase original e avisa o professor no Modo Aula quantas falas foram sem SOV.
3. **Latência (H4)**: o servidor mede o tempo do Whisper e do Gemini; o navegador do aluno mede da fala até o avatar começar a sinalizar (meta: menos de 4 segundos).

Se o Whisper não carregar, o professor usa a transcrição do próprio navegador (Chrome/Edge); se o Gemini falhar ou não tiver chave, vai a frase original. O microfone só funciona com o site em **https** ou **localhost**.

Mensagens da sala: o professor envia texto JSON (`parcial`/`final`) ou áudio binário (4 bytes com o tamanho do cabeçalho + cabeçalho JSON `{aula_id, capturado_em}` + áudio). O servidor responde `{"tipo": "capacidades", "whisper", "gemini"}` ao conectar (e de novo a todos quando o Whisper termina de carregar) e envia a todos `{"tipo": "final", "texto", "texto_sov", "origem", "aula_id", "capturado_em", "metricas", "sem_sov"}` (e `{"tipo": "andamento", "pendentes", "falhou"}` para o professor acompanhar a transcrição; `sem_sov`: `"limite"` ou `"erro"` quando o Gemini não reescreveu a frase).

## 🗄 Banco de dados (Supabase)
As migrações ficam em `supabase/migrations/`:

| Arquivo | Conteúdo |
| --- | --- |
| `20261113000000_estrutura_inicial.sql` | Perfis (aluno/professor), turmas, matrículas, aulas, falas, glossário, regras de acesso (RLS) e funções `entrar_na_turma` e `excluir_minha_conta` |
| `20261113000100_glossario_inicial.sql` | Os 213 termos do glossário Python ↔ Libras |
| `20261119000000_eventos_aprendizagem.sql` | Eventos de aprendizagem do aluno (Trilha, erros da IDE, termos consultados) para o painel do professor |
| `20261209000000_validacao_pesquisa.sql` | Pesquisa de validação: grupo da turma (LibrasCode ou controle), aceite de participação e respostas da Escala SUS |
| `20261210000000_pipeline_ia.sql` | Pipeline de IA: versão SOV e origem das falas e medições de latência (H4) |
| `20261212000000_convite_preteste_trilha.sql` | Código de convite para cadastro de professor, data de início do experimento (pré-teste da H1) e conteúdo da Trilha editável no banco |

**Código de convite de professor:** depois de aplicar a última migração, rode no SQL Editor (troque o código):
```sql
insert into public.configuracoes values ('codigo_convite_professor', 'TROQUE-ESTE-CODIGO');
```
Sem essa linha, qualquer pessoa pode criar conta de professor. Ninguém lê essa tabela pelo site.

**Trilha:** o conteúdo dos módulos fica na tabela `trilha_modulos` (coluna `conteudo` em JSON e `icone` com o nome do ícone). Edite pelo Table Editor do Supabase; se um módulo ficar incompleto, o site usa o conteúdo embutido no código.

Para aplicar: no painel do Supabase abra **SQL Editor**, cole e execute os arquivos na ordem (ou use `supabase db push` com a [Supabase CLI](https://supabase.com/docs/guides/cli)).

**LGPD:** o cadastro só é aceito com o consentimento da política de privacidade; menores de idade informam o nome do responsável. O áudio da aula não é guardado, só o texto transcrito. Cada pessoa vê apenas os dados das próprias turmas e pode excluir a conta, o que apaga seus dados em cascata.

---

## 🚀 Guia de Configuração (Quick Start)

### 1. Pré-requisitos
Certifique-se de ter o [Python](https://www.python.org/) instalado em sua máquina.

### 2. Instalação
Clone o repositório e instale as dependências necessárias:
```bash
### Criar ambiente virtual 

python3 -m venv venv
```

### Ativar ambiente virtual no Linux

```bash
source venv/bin/activate
```

### Ativar ambiente virtual no Windows

```bash
venv\Scripts\activate
```

# Instalar dependências

1. No diretório do projeto, instale as dependências: 

```bash
pip install -r requirements.txt
```

### 3. Configuração
Copie `.env.example` para `.env` e preencha `SUPABASE_URL` e `SUPABASE_ANON_KEY` com os dados do projeto (Supabase > Project Settings > API).

`LOGIN_ATIVO` controla o login na aula ao vivo:
* `false` (padrão): ninguém precisa de conta; todos entram na sala `geral` e quem abre o Modo Aula do professor transmite.
* `true`: o servidor confere no Supabase o token de cada pessoa e se ela é da turma. Use junto com `VITE_LOGIN_ATIVO=true` no frontend.

`CODIGO_PROFESSOR` (só com `LOGIN_ATIVO=false`): se preenchido, o Modo Aula pede esse código para transmitir; sem ele, qualquer pessoa que abrir a Área do Professor transmite para a sala.

## 🧪 Testes
* Servidor: `pip install -r requirements-dev.txt` e `pytest` (Whisper e Gemini são simulados; não precisa de chave nem do modelo).
* Banco: `npm install` e `npm run test:banco` (aplica todas as migrações num Postgres local e confere as regras de acesso).
* O GitHub Actions roda os dois a cada envio (`.github/workflows/ci.yml`).

## 🚀 Como Rodar
1. Inicie o servidor: `uvicorn main:app --reload --port 8003`
2. Ou com Docker: `docker compose up --build` (lê o arquivo `.env`)

OBS: é de suma importância rodar nessa porta, pois é nela que o frontend da aplicação está se conectando com o webSocket para a transmissão ao Vivo da funcionalidade de aula.


## 🔗 Conectando ao Front-end

Este servidor está preparado para receber conexões do cliente React:

1. O endpoint WebSocket está disponível em `ws://localhost:8003/librasCodeWebsocket/{id_da_turma}`. A primeira mensagem deve ser `{"tipo": "auth", "token": "<token do Supabase>", "papel": "professor" | "aluno", "codigo": "<CODIGO_PROFESSOR, se houver>"}`.

Para colocar na escola ou na internet (https, wss, servidor), veja o guia de implantação no repositório do frontend: `docs/IMPLANTACAO.md`.

2. Para executar o front-end, clone o repositório:

[Repositório LibrasCode-Frontend](https://github.com/rafaelalex16/LibrasCode-frontend.git)

3. Após clonar, siga as instruções descritas no README do projeto para instalação das dependências e execução da aplicação.


## 📸 Estrutura de Fluxo

O sistema funciona por meio de comunicação em tempo real entre professor, servidor e alunos. A fala do professor é capturada pelo navegador, convertida em texto utilizando reconhecimento de voz e enviada para o servidor através de WebSocket. O servidor recebe essas mensagens e as retransmite para os alunos conectados, permitindo que a transcrição seja exibida instantaneamente durante a aula.

![Estrutura do fluxo](fluxo.png)

