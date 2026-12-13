-- LibrasCode: pipeline de IA (Whisper + Gemini) e medição de latência (H4: sinalização em menos de 4 segundos)

-- Frase reestruturada em ordem SOV pelo Gemini (o que o avatar sinaliza)
alter table public.falas
  add column texto_sov text check (texto_sov is null or char_length(texto_sov) <= 2000),
  add column origem text check (origem is null or origem in ('whisper', 'navegador', 'anotacao'));

grant insert (aula_id, texto, termos, texto_sov, origem) on public.falas to authenticated;

-- Medições de latência feitas no navegador do aluno, uma por fala sinalizada
create table public.medicoes_latencia (
  id bigint generated always as identity primary key,
  aluno_id uuid not null default auth.uid() references public.perfis (id) on delete cascade,
  aula_id uuid references public.aulas (id) on delete set null,
  origem text check (origem in ('whisper', 'navegador', 'anotacao')),
  captura_ate_chegada_ms int check (captura_ate_chegada_ms between 0 and 600000),
  transcricao_ms int check (transcricao_ms between 0 and 600000),
  gemini_ms int check (gemini_ms between 0 and 600000),
  chegada_ate_avatar_ms int check (chegada_ate_avatar_ms between 0 and 600000),
  total_ms int not null check (total_ms between 0 and 600000),
  criado_em timestamptz not null default now()
);

create index medicoes_latencia_aluno_idx on public.medicoes_latencia (aluno_id, criado_em);

alter table public.medicoes_latencia enable row level security;

create policy "aluno grava as próprias medições" on public.medicoes_latencia
  for insert to authenticated
  with check (
    aluno_id = (select auth.uid())
    and exists (select 1 from public.perfis where id = (select auth.uid()) and papel = 'aluno')
  );

create policy "ver as próprias medições ou as dos alunos da turma" on public.medicoes_latencia
  for select to authenticated
  using (aluno_id = (select auth.uid()) or public.compartilha_turma(aluno_id));

revoke all on public.medicoes_latencia from anon, authenticated;
grant select on public.medicoes_latencia to authenticated;
grant insert (aula_id, origem, captura_ate_chegada_ms, transcricao_ms, gemini_ms, chegada_ate_avatar_ms, total_ms)
  on public.medicoes_latencia to authenticated;
