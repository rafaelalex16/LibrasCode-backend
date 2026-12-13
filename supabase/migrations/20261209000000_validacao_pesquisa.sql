-- LibrasCode: coleta de dados para a validação (PDF, seções 2 e 7)
-- H1: tempo de correção de erros, grupo LibrasCode x grupo controle
-- Escala SUS (meta >= 80) e aceite de participação na pesquisa, separado do aceite de uso.

-- Grupo da turma na pesquisa: "controle" usa a IDE sem os recursos de Libras
alter table public.turmas
  add column grupo text not null default 'librascode' check (grupo in ('librascode', 'controle'));

grant insert (nome, professor_id, grupo) on public.turmas to authenticated;
grant update (nome, grupo) on public.turmas to authenticated;

-- Aceite de participação na pesquisa (null = não participa)
alter table public.perfis
  add column consentimento_pesquisa_em timestamptz,
  add column responsavel_autorizou_pesquisa boolean not null default false;

-- Aceitar ou retirar a participação. Menor de idade precisa da autorização do responsável.
create function public.definir_participacao_pesquisa(aceita boolean, responsavel_autorizou boolean default false)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  menor boolean;
begin
  select menor_de_idade into menor from public.perfis where id = auth.uid();
  if menor is null then
    raise exception 'Perfil não encontrado';
  end if;
  if aceita and menor and not responsavel_autorizou then
    raise exception 'Menores de idade precisam da autorização do responsável para participar da pesquisa';
  end if;

  update public.perfis
  set consentimento_pesquisa_em = case when aceita then now() else null end,
      responsavel_autorizou_pesquisa = aceita and responsavel_autorizou
  where id = auth.uid();
end;
$$;

revoke execute on function public.definir_participacao_pesquisa(boolean, boolean) from public, anon;
grant execute on function public.definir_participacao_pesquisa(boolean, boolean) to authenticated;

-- Execução da IDE sem erro: fecha o intervalo do tempo de correção (H1)
alter table public.eventos_aprendizagem drop constraint eventos_aprendizagem_tipo_check;
alter table public.eventos_aprendizagem
  add constraint eventos_aprendizagem_tipo_check
  check (tipo in ('tentativa', 'item_concluido', 'erro_ide', 'execucao_ide', 'consulta_termo'));

-- Respostas da Escala SUS (10 itens, de 1 = discordo totalmente a 5 = concordo totalmente)
create table public.respostas_sus (
  id bigint generated always as identity primary key,
  usuario_id uuid not null default auth.uid() references public.perfis (id) on delete cascade,
  respostas smallint[] not null check (
    array_length(respostas, 1) = 10 and 1 <= all (respostas) and 5 >= all (respostas)
  ),
  -- Pontuação SUS (0 a 100): itens ímpares valem (r - 1), pares valem (5 - r), soma x 2,5
  pontuacao numeric generated always as (
    ((respostas[1] - 1) + (5 - respostas[2]) + (respostas[3] - 1) + (5 - respostas[4]) + (respostas[5] - 1)
     + (5 - respostas[6]) + (respostas[7] - 1) + (5 - respostas[8]) + (respostas[9] - 1) + (5 - respostas[10])) * 2.5
  ) stored,
  criado_em timestamptz not null default now()
);

create index respostas_sus_usuario_idx on public.respostas_sus (usuario_id, criado_em);

alter table public.respostas_sus enable row level security;

create policy "participante responde o SUS" on public.respostas_sus
  for insert to authenticated
  with check (
    usuario_id = (select auth.uid())
    and exists (select 1 from public.perfis where id = (select auth.uid()) and consentimento_pesquisa_em is not null)
  );

create policy "ver as próprias respostas ou as dos alunos da turma" on public.respostas_sus
  for select to authenticated
  using (usuario_id = (select auth.uid()) or public.compartilha_turma(usuario_id));

revoke all on public.respostas_sus from anon, authenticated;
grant select on public.respostas_sus to authenticated;
grant insert (respostas) on public.respostas_sus to authenticated;
