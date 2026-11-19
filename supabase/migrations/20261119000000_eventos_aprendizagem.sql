-- LibrasCode: eventos de aprendizagem para o painel do professor (Progresso da Turma)
-- Gravados só com o login ligado. O aluno grava e lê os próprios eventos;
-- o professor lê os eventos dos alunos das turmas dele.

create table public.eventos_aprendizagem (
  id bigint generated always as identity primary key,
  -- preenchido pelo banco: o aluno não consegue gravar em nome de outro
  aluno_id uuid not null default auth.uid() references public.perfis (id) on delete cascade,
  tipo text not null check (tipo in ('tentativa', 'item_concluido', 'erro_ide', 'consulta_termo')),
  modulo text check (char_length(modulo) <= 60),
  item text check (char_length(item) <= 60),
  termo text check (char_length(termo) <= 60),
  erro_tipo text check (char_length(erro_tipo) <= 60),
  aprovado boolean,
  criado_em timestamptz not null default now()
);

comment on table public.eventos_aprendizagem is
  'Tentativas e itens da Trilha, erros da IDE e termos consultados. Base do painel do professor.';

create index eventos_aluno_idx on public.eventos_aprendizagem (aluno_id, criado_em);

alter table public.eventos_aprendizagem enable row level security;

create policy "aluno grava os próprios eventos" on public.eventos_aprendizagem
  for insert to authenticated
  with check (
    aluno_id = (select auth.uid())
    and exists (select 1 from public.perfis where id = (select auth.uid()) and papel = 'aluno')
  );

create policy "ver os próprios eventos ou os dos alunos da turma" on public.eventos_aprendizagem
  for select to authenticated
  using (aluno_id = (select auth.uid()) or public.compartilha_turma(aluno_id));

revoke all on public.eventos_aprendizagem from anon, authenticated;
grant select on public.eventos_aprendizagem to authenticated;
-- aluno_id e criado_em ficam de fora: o banco preenche
grant insert (tipo, modulo, item, termo, erro_tipo, aprovado) on public.eventos_aprendizagem to authenticated;
