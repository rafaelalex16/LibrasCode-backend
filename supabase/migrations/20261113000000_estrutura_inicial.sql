-- LibrasCode: estrutura inicial do banco (Supabase / PostgreSQL)
-- Perfis, turmas, matrículas, aulas ao vivo, falas transcritas e glossário Python ↔ Libras.
-- Toda tabela tem RLS: cada pessoa só enxerga os dados das próprias turmas (LGPD).

-- ============================================================
-- PERFIS (1 por usuário do Supabase Auth)
-- ============================================================
create table public.perfis (
  id uuid primary key references auth.users (id) on delete cascade,
  nome text not null check (char_length(trim(nome)) between 1 and 120),
  papel text not null check (papel in ('aluno', 'professor')),
  menor_de_idade boolean not null default false,
  responsavel_nome text check (responsavel_nome is null or char_length(trim(responsavel_nome)) between 1 and 120),
  consentimento_em timestamptz not null default now(),
  versao_termos text not null,
  criado_em timestamptz not null default now(),
  -- LGPD: menor de idade precisa do consentimento de um responsável
  constraint responsavel_de_menor check (not menor_de_idade or responsavel_nome is not null)
);

comment on table public.perfis is 'Dados mínimos do usuário. Áudio da aula não é guardado, só o texto transcrito.';

-- Cria o perfil a partir dos dados enviados no cadastro (supabase.auth.signUp options.data)
create function public.criar_perfil()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  dados jsonb := coalesce(new.raw_user_meta_data, '{}'::jsonb);
begin
  if coalesce((dados ->> 'consentimento_lgpd')::boolean, false) is not true then
    raise exception 'É preciso aceitar a política de privacidade para criar a conta';
  end if;

  insert into public.perfis (id, nome, papel, menor_de_idade, responsavel_nome, versao_termos)
  values (
    new.id,
    trim(dados ->> 'nome'),
    dados ->> 'papel',
    coalesce((dados ->> 'menor_de_idade')::boolean, false),
    nullif(trim(dados ->> 'responsavel_nome'), ''),
    coalesce(dados ->> 'versao_termos', 'desconhecida')
  );
  return new;
end;
$$;

create trigger ao_criar_usuario
  after insert on auth.users
  for each row execute function public.criar_perfil();

-- ============================================================
-- TURMAS, MATRÍCULAS, AULAS E FALAS
-- ============================================================

-- Código curto para o aluno entrar na turma (sem letras/números parecidos: O/0, I/1)
create function public.gerar_codigo_turma()
returns text
language plpgsql
volatile
as $$
declare
  alfabeto constant text := 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
  codigo text := '';
begin
  for i in 1..6 loop
    codigo := codigo || substr(alfabeto, 1 + floor(random() * length(alfabeto))::int, 1);
  end loop;
  return codigo;
end;
$$;

create table public.turmas (
  id uuid primary key default gen_random_uuid(),
  nome text not null check (char_length(trim(nome)) between 1 and 80),
  codigo text not null unique default public.gerar_codigo_turma(),
  professor_id uuid not null references public.perfis (id) on delete cascade,
  criado_em timestamptz not null default now()
);

create table public.matriculas (
  turma_id uuid not null references public.turmas (id) on delete cascade,
  aluno_id uuid not null references public.perfis (id) on delete cascade,
  criado_em timestamptz not null default now(),
  primary key (turma_id, aluno_id)
);

-- Cada vez que o professor inicia o Modo Aula
create table public.aulas (
  id uuid primary key default gen_random_uuid(),
  turma_id uuid not null references public.turmas (id) on delete cascade,
  iniciada_em timestamptz not null default now(),
  encerrada_em timestamptz
);

-- Frases finais transcritas da fala do professor (histórico para revisão do aluno)
create table public.falas (
  id bigint generated always as identity primary key,
  aula_id uuid not null references public.aulas (id) on delete cascade,
  texto text not null check (char_length(texto) between 1 and 2000),
  termos text[] not null default '{}',
  criado_em timestamptz not null default now()
);

create index turmas_professor_idx on public.turmas (professor_id);
create index matriculas_aluno_idx on public.matriculas (aluno_id);
create index aulas_turma_idx on public.aulas (turma_id, iniciada_em desc);
create index falas_aula_idx on public.falas (aula_id, criado_em);

-- ============================================================
-- GLOSSÁRIO (leitura pública; edição só pelo painel do Supabase / comissão)
-- ============================================================
create table public.glossario (
  termo text primary key,
  traducao text not null,
  categoria text not null,
  explicacao_sov text not null,
  exemplo text,
  sinonimos text[] not null default '{}',
  eh_codigo boolean not null,
  validacao text not null default 'pendente' check (validacao in ('pendente', 'validado')),
  video_url text,
  ordem int not null default 0,
  atualizado_em timestamptz not null default now()
);

-- ============================================================
-- FUNÇÕES AUXILIARES DE PERMISSÃO
-- security definer evita recursão entre as políticas de RLS
-- ============================================================
create function public.eh_professor()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (select 1 from public.perfis where id = auth.uid() and papel = 'professor');
$$;

create function public.eh_professor_da_turma(turma uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (select 1 from public.turmas where id = turma and professor_id = auth.uid());
$$;

create function public.eh_aluno_da_turma(turma uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (select 1 from public.matriculas where turma_id = turma and aluno_id = auth.uid());
$$;

-- Professor e aluno da mesma turma podem ver o nome um do outro
create function public.compartilha_turma(outro uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1
    from public.turmas t
    join public.matriculas m on m.turma_id = t.id
    where (t.professor_id = auth.uid() and m.aluno_id = outro)
       or (t.professor_id = outro and m.aluno_id = auth.uid())
  );
$$;

create function public.turma_da_aula(aula uuid)
returns uuid
language sql
stable
security definer
set search_path = ''
as $$
  select turma_id from public.aulas where id = aula;
$$;

-- ============================================================
-- RLS
-- ============================================================
alter table public.perfis enable row level security;
alter table public.turmas enable row level security;
alter table public.matriculas enable row level security;
alter table public.aulas enable row level security;
alter table public.falas enable row level security;
alter table public.glossario enable row level security;

-- Perfis
create policy "ver o próprio perfil e o de colegas de turma" on public.perfis
  for select to authenticated
  using (id = (select auth.uid()) or public.compartilha_turma(id));

create policy "editar o próprio nome" on public.perfis
  for update to authenticated
  using (id = (select auth.uid()))
  with check (id = (select auth.uid()));

-- Turmas
create policy "ver turmas que ensina ou em que está matriculado" on public.turmas
  for select to authenticated
  using (professor_id = (select auth.uid()) or public.eh_aluno_da_turma(id));

create policy "professor cria turma" on public.turmas
  for insert to authenticated
  with check (professor_id = (select auth.uid()) and public.eh_professor());

create policy "professor edita a própria turma" on public.turmas
  for update to authenticated
  using (professor_id = (select auth.uid()))
  with check (professor_id = (select auth.uid()));

create policy "professor apaga a própria turma" on public.turmas
  for delete to authenticated
  using (professor_id = (select auth.uid()));

-- Matrículas (entrada só pela função entrar_na_turma)
create policy "ver matrículas próprias ou da turma que ensina" on public.matriculas
  for select to authenticated
  using (aluno_id = (select auth.uid()) or public.eh_professor_da_turma(turma_id));

create policy "aluno sai ou professor remove" on public.matriculas
  for delete to authenticated
  using (aluno_id = (select auth.uid()) or public.eh_professor_da_turma(turma_id));

-- Aulas
create policy "ver aulas da turma" on public.aulas
  for select to authenticated
  using (public.eh_professor_da_turma(turma_id) or public.eh_aluno_da_turma(turma_id));

create policy "professor inicia aula" on public.aulas
  for insert to authenticated
  with check (public.eh_professor_da_turma(turma_id));

create policy "professor encerra aula" on public.aulas
  for update to authenticated
  using (public.eh_professor_da_turma(turma_id))
  with check (public.eh_professor_da_turma(turma_id));

-- Falas
create policy "ver falas das aulas da turma" on public.falas
  for select to authenticated
  using (
    public.eh_professor_da_turma(public.turma_da_aula(aula_id))
    or public.eh_aluno_da_turma(public.turma_da_aula(aula_id))
  );

create policy "professor registra falas" on public.falas
  for insert to authenticated
  with check (public.eh_professor_da_turma(public.turma_da_aula(aula_id)));

-- Glossário
create policy "glossário é público" on public.glossario
  for select to anon, authenticated
  using (true);

-- ============================================================
-- PERMISSÕES POR COLUNA (evita trocar papel, dono da turma etc.)
-- ============================================================
revoke all on public.perfis, public.turmas, public.matriculas, public.aulas, public.falas, public.glossario from anon, authenticated;

grant select on public.glossario to anon, authenticated;
grant select on public.perfis to authenticated;
grant update (nome) on public.perfis to authenticated;
grant select, delete on public.turmas to authenticated;
grant insert (nome, professor_id) on public.turmas to authenticated;
grant update (nome) on public.turmas to authenticated;
grant select, delete on public.matriculas to authenticated;
grant select on public.aulas to authenticated;
grant insert (turma_id) on public.aulas to authenticated;
grant update (encerrada_em) on public.aulas to authenticated;
grant select on public.falas to authenticated;
grant insert (aula_id, texto, termos) on public.falas to authenticated;

-- ============================================================
-- FUNÇÕES CHAMADAS PELO SITE (RPC)
-- ============================================================

-- Aluno entra na turma pelo código que o professor compartilhou
create function public.entrar_na_turma(codigo_turma text)
returns table (id uuid, nome text)
language plpgsql
security definer
set search_path = ''
as $$
declare
  turma public.turmas;
begin
  if not exists (select 1 from public.perfis where perfis.id = auth.uid() and papel = 'aluno') then
    raise exception 'Somente alunos podem entrar em turmas';
  end if;

  select * into turma from public.turmas where turmas.codigo = upper(trim(codigo_turma));
  if turma.id is null then
    raise exception 'Turma não encontrada. Confira o código com o professor';
  end if;

  insert into public.matriculas (turma_id, aluno_id)
  values (turma.id, auth.uid())
  on conflict do nothing;

  return query select turma.id, turma.nome;
end;
$$;

-- LGPD: direito de eliminação. Apaga a conta e, em cascata, perfil, matrículas,
-- turmas do professor e o histórico dessas turmas.
create function public.excluir_minha_conta()
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  if auth.uid() is null then
    raise exception 'Usuário não autenticado';
  end if;
  delete from auth.users where id = auth.uid();
end;
$$;

revoke execute on function
  public.entrar_na_turma(text),
  public.excluir_minha_conta(),
  public.eh_professor(),
  public.eh_professor_da_turma(uuid),
  public.eh_aluno_da_turma(uuid),
  public.compartilha_turma(uuid),
  public.turma_da_aula(uuid),
  public.gerar_codigo_turma()
from public, anon;

grant execute on function
  public.entrar_na_turma(text),
  public.excluir_minha_conta(),
  public.eh_professor(),
  public.eh_professor_da_turma(uuid),
  public.eh_aluno_da_turma(uuid),
  public.compartilha_turma(uuid),
  public.turma_da_aula(uuid),
  public.gerar_codigo_turma()
to authenticated;
