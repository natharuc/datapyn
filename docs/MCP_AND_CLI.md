# MCP e linha de comando

Agentes de IA, como Claude, Codex, Cursor, Copilot e Gemini, podem consultar e
alterar os bancos que você já salvou no DataPyn. Eles usam o servidor MCP do
aplicativo. No terminal, você e os seus scripts têm o mesmo acesso com o comando
`datapyn`.

Os dois só alcançam as conexões que você liberar. Nelas, podem tudo o que o usuário
da conexão pode: ler, gravar, apagar e mudar tabelas. O acesso começa desligado. O
DataPyn não precisa ficar aberto.

## Ligar

1. Abra **Configurações → MCP** e ligue **Permitir que agentes de IA usem suas
   conexões**.
2. Em **Conexões liberadas**, marque as que os agentes podem usar.
3. Em **Conectar um agente**, escolha o seu e copie o comando ou a configuração.
   O texto já traz o caminho desta instalação.

A mudança vale na hora, mesmo para um agente que já está aberto. Desligar o acesso
fecha as conexões que ele estiver usando.

## O que o agente recebe

| Ferramenta | O que faz |
| --- | --- |
| `list_connections` | Mostra o nome, o tipo e o banco de cada conexão liberada |
| `list_databases` | Lista os bancos do servidor |
| `list_tables` | Lista ou procura tabelas e views por partes do nome |
| `describe_table` | Mostra colunas, tipos, chaves, índices, comentários e o SQL das views |
| `query` | Executa uma consulta, só para leitura, e devolve as primeiras linhas |
| `execute` | Roda qualquer comando ou script: `INSERT`, `UPDATE`, `DELETE`, `CREATE`, `ALTER`, `DROP`, `EXEC`, `CALL` e os demais |
| `export_query` | Salva todas as linhas de uma consulta em um arquivo `.csv`, `.parquet` ou `.xlsx` novo |

O DataPyn não passa ao agente a senha, o usuário nem o endereço do servidor, e tira
esses dados das mensagens de erro. Uma consulta ainda pode perguntar ao próprio banco
o nome do servidor e o usuário conectado.

O que o agente lê vai para o serviço de IA que você usa com ele. Libere só as
conexões cujos dados podem sair do computador.

## Alterar dados e tabelas

O `execute` roda um comando ou um script inteiro, com `GO` no SQL Server, e tem os
mesmos direitos do usuário da conexão. A resposta traz as linhas afetadas por cada
comando e as linhas de cada resultado.

- **Cada comando grava assim que roda.** Para gravar tudo ou nada, ponha o `BEGIN` e o
  `COMMIT` na mesma chamada. Uma transação que ficar aberta é desfeita no fim.
- **Cada chamada tem a própria sessão.** `USE`, `SET` e tabelas temporárias não passam
  para a chamada seguinte.
- **Um erro no meio de um script não desfaz o que já rodou.** A resposta diz o que foi
  executado antes dele.
- **Se a conexão cair no meio, o comando não é repetido.** Confira o que ficou gravado
  antes de rodar de novo.
- **Elasticsearch, MongoDB e Cosmos DB só aceitam leitura**, também no `execute`.

O servidor MCP avisa ao agente que `query` só lê e que `execute` pode apagar dados. Por
isso, a maioria dos agentes pede a sua confirmação antes de cada `execute`. Quem
pergunta é o agente: se você escolher nele "sempre permitir", ele não pergunta mais.

Para um agente só ler um banco, libere uma conexão cujo usuário só tenha permissão de
leitura. Assim, quem garante é o próprio banco. A permissão é por conexão, não por
tabela.

## Como o `query` garante a leitura

O `query` e o `export_query` checam cada consulta antes de ir ao banco. A checagem
aceita um único comando de leitura e recusa comandos que alteram dados, consultas que
bloqueiam linhas e funções que agem fora da consulta ou rodam um texto como outra
consulta. Textos que dois servidores poderiam interpretar de formas diferentes também
são recusados. O servidor recebe exatamente o texto checado, sem os comentários.

| Banco | Segunda barreira |
| --- | --- |
| PostgreSQL, MySQL, MariaDB | A consulta roda em uma transação somente leitura, desfeita no fim |
| SQLite | O arquivo fica em modo somente leitura durante a consulta |
| Elasticsearch, MongoDB, Cosmos DB | O conector só sabe ler |
| SQL Server | A consulta roda em uma transação desfeita no fim. O servidor não tem um modo somente leitura, e isso não desfaz tudo, então a checagem é a barreira principal |
| Databricks | Não há. A checagem é a única barreira |

A checagem não conhece o que as funções criadas no seu banco fazem. Isso importa
principalmente no SQL Server e no Databricks.

## Limites

| Limite | Padrão | Onde muda |
| --- | --- | --- |
| Linhas de cada resultado | 5.000.000 | **Limites por comando**, até 5.000.000 |
| Tempo por comando ou script | 10 minutos | **Limites por comando**, até 24 horas |
| Linhas que vêm sem pedir mais | 100 | `max_rows` no MCP e `--max-rows` no terminal, até o limite |
| Tamanho de uma resposta do MCP | 40.000 caracteres | Com `max_rows`, até 64 milhões |

Quando há mais linhas, a resposta diz que está incompleta. Tudo o que o agente pede
passa pelo contexto dele, então ele deve pedir só o que vai ler. Para um resultado
grande, ele usa o `export_query`: a exportação não tem limite de linhas, tem no mínimo
10 minutos para terminar e nunca substitui um arquivo existente.

Quem vem de uma versão anterior com os limites de fábrica passa a usar os novos. Um
limite que você escolheu continua valendo.

## No terminal

Em **Configurações → MCP**, ligue **Usar o comando datapyn no terminal** e abra um
novo terminal. No Windows, a opção acrescenta ao `PATH` do seu usuário uma pasta que
só tem esse comando. No Linux e no macOS, ela cria `~/.local/bin/datapyn`.

```powershell
datapyn connections
datapyn tables Vendas --search pedido
datapyn describe Vendas dbo.Pedidos
datapyn query Vendas "SELECT status, count(*) AS total FROM Pedidos GROUP BY status"
datapyn query Vendas --file consulta.sql --json
datapyn execute Vendas "UPDATE Pedidos SET status = 'pago' WHERE id = 7"
datapyn execute Vendas --file script.sql
datapyn export Vendas pedidos.xlsx "SELECT * FROM Pedidos"
```

No terminal, a saída é uma tabela. Para outro programa ou arquivo, ela vira CSV.
Use `--json` para manter os tipos. As linhas saem conforme chegam do banco, então um
resultado com milhões delas não precisa caber na memória.

As linhas afetadas, os avisos e os erros saem separados dos dados. O código de saída é
`0` quando deu certo, `1` quando um comando falhou, `2` quando o comando `datapyn` está
errado e `130` quando você interrompe com `Ctrl+C`. Um script pode ter até 64 MB.

`datapyn --help` mostra todas as opções. `datapyn status` diz se o acesso está ligado.

## Atividade recente

**Configurações → MCP → Atividade recente** mostra o que foi pedido, por quem, em qual
conexão, quantas linhas voltaram ou mudaram e o que foi recusado. O registro guarda os
últimos 500 pedidos e fica só no computador. **Limpar** apaga tudo.

As escolhas ficam em `agent_access.json` e o registro em `agent_activity.sqlite3`,
na pasta do perfil. Cada perfil tem os seus, e o comando usa o perfil que está aberto
no aplicativo. O registro guarda o começo do texto dos comandos, mas não os resultados.
As senhas escritas em comandos como `CREATE USER` são trocadas por `***`.

## Se algo não funcionar

- **O agente não acha o servidor:** copie de novo a configuração na tela. O caminho
  muda se você mover o DataPyn portátil para outra pasta.
- **O agente não mostra o `execute`:** reinicie o agente depois de atualizar o DataPyn.
  O servidor que já estava aberto continua na versão anterior.
- **O agente diz que o servidor demorou para responder:** no Linux e no macOS, o
  comando prepara os arquivos do runtime a cada início e leva alguns segundos. No
  Codex, aumente `startup_timeout_sec` do servidor em `~/.codex/config.toml`.
- **`datapyn` não é reconhecido:** abra um terminal novo. No Linux e no macOS,
  `~/.local/bin` precisa estar no `PATH`.
- **A conexão pede login no navegador:** o agente usa o login que você já fez no
  DataPyn. Quando ele vence, a janela abre no seu computador, e o agente espera até
  dois minutos.

Os testes automáticos usam bancos SQLite temporários e servidores falsos. O resultado em
um servidor real depende das permissões de cada ambiente.
