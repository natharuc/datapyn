# MCP e linha de comando

Agentes de IA, como Claude, Codex, Cursor, Copilot e Gemini, podem consultar os
bancos que você já salvou no DataPyn. Eles usam o servidor MCP do aplicativo. No
terminal, você e os seus scripts têm o mesmo acesso com o comando `datapyn`.

Os dois só leem e só alcançam as conexões que você liberar. O acesso começa
desligado. O DataPyn não precisa ficar aberto.

## Ligar

1. Abra **Configurações → MCP** e ligue **Permitir que agentes de IA consultem
   suas conexões**.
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
| `query` | Executa uma consulta e devolve as primeiras linhas |
| `export_query` | Salva todas as linhas em um arquivo `.csv`, `.parquet` ou `.xlsx` novo |

O DataPyn não passa ao agente a senha, o usuário nem o endereço do servidor, e tira
esses dados das mensagens de erro. Uma consulta ainda pode perguntar ao próprio banco
o nome do servidor e o usuário conectado.

O que o agente lê vai para o serviço de IA que você usa com ele. Libere só as
conexões cujos dados podem sair do computador.

## Como a leitura é garantida

Cada consulta passa por uma checagem antes de ir ao banco. Ela aceita um único
comando de leitura e recusa comandos que alteram dados, consultas que bloqueiam
linhas e funções que agem fora da consulta ou rodam um texto como outra consulta.
Textos que dois servidores poderiam interpretar de formas diferentes também são
recusados. O servidor recebe exatamente o texto checado, sem os comentários.

| Banco | Segunda barreira |
| --- | --- |
| PostgreSQL, MySQL, MariaDB | A consulta roda em uma transação somente leitura, desfeita no fim |
| SQLite | O arquivo fica em modo somente leitura durante a consulta |
| Elasticsearch, MongoDB, Cosmos DB | O conector só sabe ler |
| SQL Server | A consulta roda em uma transação desfeita no fim. O servidor não tem um modo somente leitura, e isso não desfaz tudo, então a checagem é a barreira principal |
| Databricks | Não há. A checagem é a única barreira |

A checagem não conhece o que as funções criadas no seu banco fazem. Para ter a
garantia também no servidor, use na conexão um usuário com permissão só de leitura.
Isso vale principalmente para SQL Server e Databricks.

O agente vê tudo o que o usuário da conexão pode ver. A permissão é por conexão,
não por tabela.

## Limites

| Limite | Padrão | Onde muda |
| --- | --- | --- |
| Linhas por consulta | 1.000 | **Limites por consulta**, até 10.000 |
| Tempo por consulta | 60 segundos | **Limites por consulta**, até 1 hora |
| Linhas que o agente recebe sem pedir mais | 100 | O próprio agente pede mais, até o limite |
| Tamanho de uma resposta do MCP | 40.000 caracteres | Fixo |

Quando há mais linhas, a resposta diz que está incompleta. A exportação para arquivo
não tem limite de linhas e tem no mínimo 10 minutos para terminar. Ela nunca substitui
um arquivo existente.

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
datapyn export Vendas pedidos.xlsx "SELECT * FROM Pedidos"
```

No terminal, a saída é uma tabela. Para outro programa ou arquivo, ela vira CSV.
Use `--json` para manter os tipos. Avisos e erros saem separados dos dados, e o
código de saída é `0` quando deu certo, `1` quando a consulta falhou, `2` quando o
comando está errado e `130` quando você interrompe com `Ctrl+C`.

`datapyn --help` mostra todas as opções. `datapyn status` diz se o acesso está ligado.

## Consultas recentes

**Configurações → MCP → Consultas recentes** mostra o que foi pedido, por quem, em
qual conexão, quantas linhas voltaram e o que foi recusado. O registro guarda as
últimas 500 consultas e fica só no computador. **Limpar** apaga tudo.

As escolhas ficam em `agent_access.json` e o registro em `agent_activity.sqlite3`,
na pasta do perfil. Cada perfil tem os seus, e o comando usa o perfil que está aberto
no aplicativo. O registro guarda o texto das consultas, mas não os resultados.

## Se algo não funcionar

- **O agente não acha o servidor:** copie de novo a configuração na tela. O caminho
  muda se você mover o DataPyn portátil para outra pasta.
- **O agente diz que o servidor demorou para responder:** no Linux e no macOS, o
  comando prepara os arquivos do runtime a cada início e leva alguns segundos. No
  Codex, aumente `startup_timeout_sec` do servidor em `~/.codex/config.toml`.
- **`datapyn` não é reconhecido:** abra um terminal novo. No Linux e no macOS,
  `~/.local/bin` precisa estar no `PATH`.
- **A conexão pede login no navegador:** a janela abre no seu computador. O agente
  espera até dois minutos.

Os testes usam bancos SQLite temporários e servidores falsos. A leitura em servidores
reais depende das permissões de cada ambiente.
