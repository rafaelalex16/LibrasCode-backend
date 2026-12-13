// Valida as migrações do LibrasCode num Postgres local (PGlite), simulando o Supabase Auth.
// Uso: npm install && npm run test:banco
import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";

const pastaMigracoes = process.argv[2];
const db = new PGlite();

await db.exec(`
  create role anon nologin;
  create role authenticated nologin;
  create schema auth;
  create table auth.users (id uuid primary key default gen_random_uuid(), raw_user_meta_data jsonb);
  create function auth.uid() returns uuid language sql stable as
    $$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
  grant usage on schema public, auth to anon, authenticated;
  grant execute on function auth.uid() to anon, authenticated;
`);

const migracoes = readdirSync(pastaMigracoes).filter((a) => a.endsWith(".sql")).sort();
for (const arquivo of migracoes) {
  await db.exec(readFileSync(join(pastaMigracoes, arquivo), "utf8"));
  console.log("migração aplicada:", arquivo);
}

let falhas = 0;
const ok = (cond, msg) => { console.log(cond ? "  ✔" : "  ✘", msg); if (!cond) falhas++; };
const falha = async (fn, msg) => { try { await fn(); ok(false, msg + " (deveria falhar)"); } catch (e) { ok(true, msg + " → " + e.message.split("\n")[0]); } };

async function criarUsuario(dados) {
  const r = await db.query("insert into auth.users (raw_user_meta_data) values ($1) returning id", [JSON.stringify(dados)]);
  return r.rows[0].id;
}
async function como(uid, sql, params = []) {
  await db.exec(`reset role; select set_config('request.jwt.claim.sub', '${uid ?? ""}', false); set role ${uid ? "authenticated" : "anon"};`);
  try { return (await db.query(sql, params)).rows; } finally { await db.exec("reset role"); }
}

console.log("\nCadastro (LGPD)");
await falha(() => criarUsuario({ nome: "Sem consentimento", papel: "aluno" }), "cadastro sem consentimento é bloqueado");
await falha(() => criarUsuario({ nome: "Menor", papel: "aluno", menor_de_idade: true, consentimento_lgpd: true }), "menor sem responsável é bloqueado");
const prof = await criarUsuario({ nome: "Prof. Vitor", papel: "professor", consentimento_lgpd: true, versao_termos: "2026-11" });
const aluna = await criarUsuario({ nome: "Ana", papel: "aluno", menor_de_idade: true, responsavel_nome: "Maria", consentimento_lgpd: true, versao_termos: "2026-11" });
const outro = await criarUsuario({ nome: "Bruno", papel: "aluno", consentimento_lgpd: true, versao_termos: "2026-11" });
ok((await db.query("select count(*)::int n from public.perfis")).rows[0].n === 3, "3 perfis criados pelo gatilho");

console.log("\nTurmas");
const [turma] = await como(prof, "insert into public.turmas (nome, professor_id) values ('DS 1º ano', $1) returning id, codigo", [prof]);
ok(/^[A-HJ-NP-Z2-9]{6}$/.test(turma.codigo), "código da turma gerado: " + turma.codigo);
await falha(() => como(aluna, "insert into public.turmas (nome, professor_id) values ('x', $1)", [aluna]), "aluno não cria turma");
const entrou = await como(aluna, "select * from public.entrar_na_turma($1)", [" " + turma.codigo.toLowerCase() + " "]);
ok(entrou[0]?.nome === "DS 1º ano", "aluna entra pelo código");
ok((await como(outro, "select * from public.turmas")).length === 0, "aluno de fora não vê a turma");

console.log("\nAula e falas");
const [aula] = await como(prof, "insert into public.aulas (turma_id) values ($1) returning id", [turma.id]);
await como(prof, "insert into public.falas (aula_id, texto, termos) values ($1, 'o laço while repete', array['while'])", [aula.id]);
await falha(() => como(aluna, "insert into public.falas (aula_id, texto) values ($1, 'invasão')", [aula.id]), "aluno não registra falas");
ok((await como(aluna, "select texto from public.falas")).length === 1, "aluna vê as falas da aula");
ok((await como(outro, "select texto from public.falas")).length === 0, "aluno de fora não vê falas");

console.log("\nPerfis e permissões por coluna");
await falha(() => como(aluna, "update public.perfis set papel = 'professor' where id = $1", [aluna]), "aluno não troca o próprio papel");
await falha(() => como(prof, "update public.turmas set professor_id = $1", [outro]), "professor não transfere o dono da turma");
await falha(() => como(aluna, "update public.perfis set consentimento_pesquisa_em = now() where id = $1", [aluna]), "aceite da pesquisa só pela função");

console.log("\nGlossário");
ok((await como(null, "select count(*)::int n from public.glossario"))[0].n === 213, "visitante lê os 213 termos");

console.log("\nEventos de aprendizagem");
await como(aluna, "insert into public.eventos_aprendizagem (tipo, modulo, item, aprovado) values ('tentativa', 'repeticao', 'um-a-cinco', false)");
ok((await db.query("select aluno_id from public.eventos_aprendizagem")).rows[0]?.aluno_id === aluna, "banco preenche aluno_id");
await falha(() => como(aluna, "insert into public.eventos_aprendizagem (aluno_id, tipo) values ($1, 'erro_ide')", [outro]), "aluna não grava evento em nome de outro");
await falha(() => como(prof, "insert into public.eventos_aprendizagem (tipo) values ('erro_ide')"), "professor não grava eventos");
await como(outro, "insert into public.eventos_aprendizagem (tipo, erro_tipo) values ('erro_ide', 'NameError')");
ok((await como(prof, "select * from public.eventos_aprendizagem")).length === 1, "professor vê só eventos dos alunos da turma");

console.log("\nValidação: grupo, aceite da pesquisa e SUS");
ok((await db.query("select grupo from public.turmas where id = $1", [turma.id])).rows[0].grupo === "librascode", "turma nasce no grupo librascode");
await como(prof, "update public.turmas set grupo = 'controle' where id = $1", [turma.id]);
ok((await db.query("select grupo from public.turmas where id = $1", [turma.id])).rows[0].grupo === "controle", "professor muda a turma para o grupo controle");
await falha(() => como(prof, "update public.turmas set grupo = 'outro' where id = $1", [turma.id]), "grupo inválido é recusado");
const [turma2] = await como(prof, "insert into public.turmas (nome, professor_id, grupo) values ('DS controle', $1, 'controle') returning grupo", [prof]);
ok(turma2.grupo === "controle", "professor cria turma já no grupo controle");
const sus = "{4,2,4,2,4,2,4,2,4,2}";
await falha(() => como(aluna, `insert into public.respostas_sus (respostas) values ('${sus}')`), "SUS sem aceite da pesquisa é recusado");
await falha(() => como(aluna, "select public.definir_participacao_pesquisa(true, false)"), "menor sem autorização do responsável não participa");
await como(aluna, "select public.definir_participacao_pesquisa(true, true)");
ok((await db.query("select consentimento_pesquisa_em is not null as ok, responsavel_autorizou_pesquisa as resp from public.perfis where id = $1", [aluna])).rows[0].resp === true, "menor com autorização passa a participar");
await como(aluna, `insert into public.respostas_sus (respostas) values ('${sus}')`);
ok(Number((await db.query("select pontuacao from public.respostas_sus")).rows[0].pontuacao) === 75, "pontuação SUS calculada pelo banco (75)");
await falha(() => como(aluna, "insert into public.respostas_sus (respostas) values ('{1,2,3}')"), "SUS com menos de 10 respostas é recusado");
await falha(() => como(aluna, "insert into public.respostas_sus (respostas) values ('{6,2,4,2,4,2,4,2,4,2}')"), "resposta fora de 1 a 5 é recusada");
await falha(() => como(aluna, `insert into public.respostas_sus (usuario_id, respostas) values ($1, '${sus}')`, [outro]), "SUS não é gravado em nome de outro");
ok((await como(prof, "select pontuacao from public.respostas_sus")).length === 1, "professor vê o SUS dos alunos da turma");
ok((await como(outro, "select pontuacao from public.respostas_sus")).length === 0, "aluno de fora não vê o SUS dos outros");
await como(outro, "select public.definir_participacao_pesquisa(true)");
ok((await db.query("select consentimento_pesquisa_em is not null as ok from public.perfis where id = $1", [outro])).rows[0].ok, "maior de idade participa sem responsável");
await como(aluna, "insert into public.eventos_aprendizagem (tipo) values ('execucao_ide')");
ok((await db.query("select count(*)::int n from public.eventos_aprendizagem where tipo = 'execucao_ide'")).rows[0].n === 1, "evento execucao_ide aceito");
await como(aluna, "select public.definir_participacao_pesquisa(false)");
ok((await db.query("select consentimento_pesquisa_em is null as ok from public.perfis where id = $1", [aluna])).rows[0].ok, "aluna retira a participação");

console.log("\nPipeline de IA: SOV nas falas e latência (H4)");
const [aula2] = await como(prof, "insert into public.aulas (turma_id) values ($1) returning id", [turma.id]);
await como(prof, "insert into public.falas (aula_id, texto, texto_sov, origem) values ($1, 'o while repete o bloco', 'While bloco repete.', 'whisper')", [aula2.id]);
ok((await db.query("select texto_sov from public.falas where origem = 'whisper'")).rows[0]?.texto_sov === "While bloco repete.", "fala guarda o texto SOV e a origem");
await falha(() => como(prof, "insert into public.falas (aula_id, texto, origem) values ($1, 'x', 'outra')", [aula2.id]), "origem inválida é recusada");
await como(outro, "select 1");
const aluno2 = await criarUsuario({ nome: "Caio", papel: "aluno", consentimento_lgpd: true, versao_termos: "2026-11" });
await como(aluno2, "select * from public.entrar_na_turma($1)", [turma.codigo]);
await como(aluno2, "insert into public.medicoes_latencia (aula_id, origem, captura_ate_chegada_ms, transcricao_ms, gemini_ms, chegada_ate_avatar_ms, total_ms) values ($1, 'whisper', 2100, 700, 600, 900, 3000)", [aula2.id]);
ok((await db.query("select aluno_id from public.medicoes_latencia")).rows[0]?.aluno_id === aluno2, "aluno grava medição de latência (banco preenche o aluno)");
await falha(() => como(prof, "insert into public.medicoes_latencia (total_ms) values (100)"), "professor não grava medições");
await falha(() => como(aluno2, "insert into public.medicoes_latencia (aluno_id, total_ms) values ($1, 100)", [outro]), "aluno não grava medição em nome de outro");
await falha(() => como(aluno2, "insert into public.medicoes_latencia (total_ms) values (-5)"), "latência negativa é recusada");
ok((await como(prof, "select total_ms from public.medicoes_latencia")).length === 1, "professor vê as medições dos alunos da turma");
ok((await como(outro, "select total_ms from public.medicoes_latencia")).length === 0, "aluno de fora não vê as medições");

console.log("\nConvite de professor, pré-teste e Trilha no banco");
await db.exec(readFileSync(join(pastaMigracoes, migracoes.at(-1)), "utf8"));
ok(true, "a migração mais nova pode ser rodada de novo sem erro");
const semConvite = await criarUsuario({ nome: "Prof sem convite configurado", papel: "professor", consentimento_lgpd: true });
ok(Boolean(semConvite), "sem código configurado, professor se cadastra normalmente");
await db.exec("insert into public.configuracoes values ('codigo_convite_professor', 'ESCOLA2026')");
await falha(() => criarUsuario({ nome: "Falso professor", papel: "professor", consentimento_lgpd: true }), "com código configurado, professor sem convite é recusado");
await falha(() => criarUsuario({ nome: "Falso professor", papel: "professor", codigo_convite: "errado", consentimento_lgpd: true }), "código de convite errado é recusado");
ok(Boolean(await criarUsuario({ nome: "Prof convidado", papel: "professor", codigo_convite: " ESCOLA2026 ", consentimento_lgpd: true })), "código certo permite o cadastro");
ok(Boolean(await criarUsuario({ nome: "Aluno", papel: "aluno", consentimento_lgpd: true })), "aluno não precisa de convite");
await falha(() => como(aluna, "select * from public.configuracoes"), "ninguém lê o código pelo site");
await como(prof, "update public.turmas set inicio_experimento = '2026-12-01' where id = $1", [turma.id]);
ok(String((await db.query("select inicio_experimento from public.turmas where id = $1", [turma.id])).rows[0].inicio_experimento).includes("2026"), "professor define a data de início do experimento (pré-teste)");
const modulos = await como(null, "select id, numero, icone, conteudo from public.trilha_modulos order by numero");
ok(modulos.length === 5 && modulos[0].icone === "Monitor" && modulos[0].conteudo.exercicios.length === 2, "visitante lê os 5 módulos da Trilha com ícone e exercícios");
await falha(() => como(prof, "update public.trilha_modulos set icone = 'x'"), "a Trilha só é editada pelo painel do Supabase");

console.log("\nExclusão de conta (LGPD)");
await como(aluna, "select public.excluir_minha_conta()");
ok((await db.query("select count(*)::int n from public.respostas_sus")).rows[0].n === 0, "respostas SUS apagadas com a conta");
ok((await db.query("select count(*)::int n from public.eventos_aprendizagem where aluno_id = $1", [aluna])).rows[0].n === 0, "eventos apagados com a conta");
await como(prof, "select public.excluir_minha_conta()");
ok((await db.query("select (select count(*) from public.turmas) + (select count(*) from public.aulas) + (select count(*) from public.falas) n")).rows[0].n == 0, "turmas, aulas e falas do professor apagadas");

console.log(falhas ? `\n${falhas} FALHA(S)` : "\nTudo certo");
process.exit(falhas ? 1 : 0);
