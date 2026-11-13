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

## 🗄 Banco de dados (Supabase)
As migrações ficam em `supabase/migrations/`:

| Arquivo | Conteúdo |
| --- | --- |
| `20261113000000_estrutura_inicial.sql` | Perfis (aluno/professor), turmas, matrículas, aulas, falas, glossário, regras de acesso (RLS) e funções `entrar_na_turma` e `excluir_minha_conta` |
| `20261113000100_glossario_inicial.sql` | Os 213 termos do glossário Python ↔ Libras |

Para aplicar: no painel do Supabase abra **SQL Editor**, cole e execute os dois arquivos na ordem (ou use `supabase db push` com a [Supabase CLI](https://supabase.com/docs/guides/cli)).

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

## 🚀 Como Rodar
1. Inicie o servidor: `uvicorn main:app --reload --port 8003`
2. Ou com Docker: `docker compose up --build` (lê o arquivo `.env`)

OBS: é de suma importância rodar nessa porta, pois é nela que o frontend da aplicação está se conectando com o webSocket para a transmissão ao Vivo da funcionalidade de aula.


## 🔗 Conectando ao Front-end

Este servidor está preparado para receber conexões do cliente React:

1. O endpoint WebSocket está disponível em `ws://localhost:8003/librasCodeWebsocket/{id_da_turma}`. A primeira mensagem deve ser `{"tipo": "auth", "token": "<token do Supabase>"}`.

2. Para executar o front-end, clone o repositório:

[Repositório LibrasCode-Frontend](https://github.com/rafaelalex16/LibrasCode-frontend.git)

3. Após clonar, siga as instruções descritas no README do projeto para instalação das dependências e execução da aplicação.


## 📸 Estrutura de Fluxo

O sistema funciona por meio de comunicação em tempo real entre professor, servidor e alunos. A fala do professor é capturada pelo navegador, convertida em texto utilizando reconhecimento de voz e enviada para o servidor através de WebSocket. O servidor recebe essas mensagens e as retransmite para os alunos conectados, permitindo que a transcrição seja exibida instantaneamente durante a aula.

![Estrutura do fluxo](fluxo.png)

