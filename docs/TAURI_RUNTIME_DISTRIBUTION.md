# Integrações do runtime distribuído

O DataPyn Tauri embute seu interpretador Python, bibliotecas e ferramentas `uv`
e `ruff` no sidecar. Não requer uma instalação do DataPyn PyQt6, Python ou Node
para executar consultas, blocos Python, exportações ou gráficos. Instalação,
configurações, credenciais, sessões e atualizações do Tauri têm identidade própria.
A importação explícita de configurações do PyQt6 continua disponível.

## Plataformas e arquitetura

A referência de compatibilidade é a distribuição publicada por
`.github/workflows/release.yml` do PyQt6:

| Plataforma | Arquitetura publicada pelo PyQt6 | Formatos publicados pelo PyQt6 |
| --- | --- | --- |
| Windows | x64 | Setup `.exe`, ZIP portátil |
| Linux | x64, build Ubuntu 22.04 | `.deb`, `.tar.gz` portátil |
| macOS | Apple Silicon arm64, macOS 14+ | `.dmg` |

O runtime precisa ser compilado nativamente para cada arquitetura; PyInstaller
não permite gerar o sidecar macOS/Linux em uma máquina Windows. `build_runtime.py`
recusa um target Rust diferente do host. No Linux, construir o Python e o binário
Rust em Ubuntu 22.04 preserva a base glibc do artefato anterior; compilar em 24.04
e simplesmente nomear o arquivo como compatível com 22.04 não preserva essa base.

## Formato instalado

No Linux e no macOS, o runtime é um único arquivo, que o Tauri recebe como
`externalBin` e que se extrai a cada início. No Windows ele é uma pasta, porque essa
extração levava cerca de dez segundos:

| Caminho na instalação | Conteúdo |
| --- | --- |
| `datapyn-desktop.exe` | Aplicativo |
| `bin/datapyn.exe` | Comando para o [terminal e para agentes de IA](MCP_AND_CLI.md). A pasta não tem mais nada, pois pode entrar no `PATH` |
| `datapyn-runtime/<versão>/` | Runtime Python dessa versão |

Cada versão do runtime tem a própria pasta. Um agente pode manter o servidor MCP
aberto durante uma atualização, e os arquivos que ele usa continuam inteiros. A
atualização apaga as versões que ninguém está usando; a que estiver em uso sai na
atualização seguinte. `desktop/src-tauri/windows/runtime.nsh` faz esse trabalho no
instalador, e o ZIP usa as mesmas pastas.

## Bancos e autenticação

Os bancos relacionais reutilizam `source/src/database/database_connector.py`,
o conector de produção preservado do PyQt6. Os bancos documentais usam
adaptadores próprios no runtime Tauri, com capacidades explícitas e SDKs/HTTP;
eles não simulam uma Engine SQLAlchemy.

| Plataforma de dados | Driver distribuído | Autenticação/recursos preservados | Requisito externo |
| --- | --- | --- | --- |
| SQL Server, Azure SQL, Synapse/Fabric com endpoint SQL | SQLAlchemy + `pyodbc`; TDS/SPNEGO para modos de rede | SQL, Windows integrada (Windows), NTLM, Kerberos, Microsoft Entra com MFA, parâmetros, múltiplos resultados | ODBC para SQL/Windows/Entra; configuração de domínio/Kerberos nos modos de rede; permissões, rede e certificados |
| SQL Server LocalDB | SQLAlchemy + `pyodbc` | Instância local/named pipe, autenticação integrada | Windows, instância LocalDB já instalada e ODBC |
| MySQL | SQLAlchemy + PyMySQL | Usuário/senha, Unicode, parâmetros | Rede e permissões do servidor |
| MariaDB | SQLAlchemy + PyMySQL | Mesmo fluxo MySQL, sem dependência do conector C MariaDB | Rede e permissões do servidor |
| PostgreSQL | SQLAlchemy + `psycopg2-binary` | Usuário/senha, banco e schema, search path, cancelamento | Rede, permissões e política de autenticação do servidor |
| Databricks SQL Warehouse | `databricks-sql-connector` + `databricks-sqlalchemy` | PAT e OAuth no navegador, catálogo/schema, persistência de token, parâmetros | Warehouse/endereço/http path, navegador e acesso à conta/workspace |
| SQLite | SQLite nativo + SQLAlchemy | Arquivo local ou memória | Permissão no arquivo |
| Elasticsearch | REST SQL + `requests` | Usuário/senha ou API key; índices/aliases, mappings, cursor SQL | Endpoint com SQL disponível, rede, permissões e certificados |
| Azure Cosmos DB for NoSQL | `azure-cosmos` | Chave de conta ou Microsoft Entra; database/container, consultas SQL nativas | Conta da API correta, permissões, rede, certificados e capacidade/RUs |
| MongoDB Atlas/Community | `pymongo` + `dnspython` | URI comum/SRV, usuário/senha, authSource e TLS; SELECT básico compilado para pipeline no servidor | Servidor compatível, rede, permissões e certificados |
| Azure Cosmos DB for MongoDB | `pymongo` + `dnspython` | Perfil Mongo explícito, database/collection, SELECT básico | Conta com API Mongo e operadores compatíveis; capacidade/RUs |

Os novos adaptadores são de consulta. Não oferecem escrita, transação manual,
tabela temporária, DDL ou túnel SSH. Um DataFrame originado neles pode ser
exportado para arquivo ou enviado a um destino relacional compatível.
Consulte [Bancos documentais](DOCUMENT_DATABASES.md) para o escopo SQL e a
distinção entre Cosmos NoSQL e Cosmos Mongo. Não é necessário instalar um
proxy SQL, driver ODBC/JDBC adicional ou MongoDB SQL Interface para o SELECT
básico do DataPyn.

`pymssql` e `mysql.connector` também são distribuídos para compatibilidade com
blocos Python que importavam esses módulos. Login SQL, Windows integrada e Entra usam `pyodbc`; `pymssql` não substitui
silenciosamente ODBC ou o fluxo MFA. NTLM/Kerberos usam `python-tds`,
`sqlalchemy-pytds`, `pyspnego` e `pyOpenSSL`, com credenciais explícitas por
conexão. Consulte [Autenticação SQL Server](SQL_SERVER_AUTHENTICATION.md).

PostgreSQL, MySQL, MariaDB e SQL Server TCP também podem usar um túnel SSH
interno. Paramiko, bcrypt e PyNaCl acompanham o runtime; não é necessário
instalar um cliente SSH. Túneis são cadastrados em Configurações e selecionados
por referência nas conexões. O cadastro mantém os endpoints SSH e do banco
separados, confirma a fingerprint antes de autenticar e preserva a validação
TLS do banco. Consulte [Conexões por túnel SSH](SSH_TUNNELS.md) para configurar,
testar e usar ambientes em containers na mesma VPS.

Autenticação integrada exige a identidade e a configuração de domínio do SO.
NTLM/Kerberos exigem os parâmetros e as políticas de rede descritos no guia de
autenticação. Não há troca silenciosa para login SQL.
O instalador não provisiona servidores, instâncias LocalDB, contas de domínio,
certificados privados ou permissões nos bancos.

## Dependências nativas

### Windows x64

Microsoft ODBC Driver 18 é o requisito para novas instalações de SQL Server.
O instalador NSIS Tauri inclui o MSI oficial 18.7.1.1 x64, baixado no build e
validado por SHA256 fixado e assinatura Microsoft. Um driver 17/18 x64 existente
é preservado. Se estiver ausente, a instalação inicial pede consentimento para
instalar o driver e aceitar seus termos; somente o processo Microsoft solicita
elevação. O aplicativo continua instalado apenas para o usuário. O MSI está
embutido, assim como o instalador offline WebView2: não há download de pré-requisito
no computador do usuário durante a instalação.

Atualizações/passivo não exibem perguntas quando o driver já existe. Uma instalação
desassistida em máquina sem driver é interrompida: provisione ODBC 18 antes dela ou
use o instalador interativo. Cancelar ou falhar na instalação do driver interrompe
o setup com erro claro. O desinstalador Tauri não remove o ODBC compartilhado e
nunca chama o instalador/desinstalador PyQt6.

A documentação Microsoft consultada em 05/10/2026 informa que o ODBC 18.7.1.1
não exige instalar previamente o Visual C++ Redistributable. Versões 18.6 e
anteriores exigem esse componente. Uma instalação existente com driver antigo
pode continuar a funcionar, mas um artefato novo deve usar o redistribuível
oficial da arquitetura correta.
[Download e requisitos oficiais](https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server).

### Linux x64

O gerenciador unixODBC (`libodbc2`/`unixodbc`) permite carregar `pyodbc` e deve
estar incluído nos requisitos do pacote. Para SQL Server, instale também
`msodbcsql18` pelo repositório Microsoft correspondente à distribuição; unixODBC
sozinho não é o driver de SQL Server. Para Kerberos, o DEB também requer
`libgssapi-krb5-2` e `libkrb5-3`; no AppImage portátil, disponibilize essas
bibliotecas e a configuração de realm/KDC no sistema. Os requisitos de WebKitGTK/GTK do Tauri
são independentes dos antigos requisitos de Qt.
[Instalação oficial no Linux](https://learn.microsoft.com/en-us/sql/connect/odbc/linux-mac/installing-the-microsoft-odbc-driver-for-sql-server).

Para salvar senhas no cofre do SO, a sessão desktop precisa de um provedor
Secret Service (por exemplo `gnome-keyring`) e D-Bus do usuário. As bibliotecas
Python SecretStorage e jeepney são distribuídas; importar o backend não exige
acesso a um cofre real durante a CI. Sem serviço de cofre ativo, o usuário pode
conectar informando a senha, mas o runtime deve recusar persistência insegura.

### macOS arm64

O build Tauri usa um runner macOS 15, mantendo o mínimo macOS 14 do aplicativo.
`MACOSX_DEPLOYMENT_TARGET=14.0` controla o código compilado, mas não altera o
mínimo de bibliotecas prontas: a CI instala bottles Sonoma arm64 de unixODBC
e libtool com SHA256 fixado. Os wheels Kerberos usam GSS/Heimdal do macOS,
sem carregar o Kerberos de uma bottle mais recente. Antes da publicação,
`scripts/tauri/macos_compatibility.py` verifica o mínimo real dos binários
Mach-O do aplicativo e das bibliotecas dentro do runtime PyInstaller; qualquer
dependência arm64 que exija macOS posterior a 14 interrompe o build.
Essa verificação de artefato não substitui testes de execução em macOS 14.
Consulte [bottles Homebrew](https://docs.brew.sh/Bottles) e a
[retirada do runner macOS 14](https://github.blog/changelog/2026-10-01-github-actions-macos-14-runner-image-retirement/).

Para SQL Server, instale o ODBC arm64 e unixODBC pelo Homebrew nativo. Evite
misturar um terminal Intel/Rosetta e um aplicativo arm64. O driver Microsoft
suporta Apple Silicon desde 17.8 e usa unixODBC, não iODBC.

```bash
brew tap microsoft/mssql-release https://github.com/Microsoft/homebrew-mssql-release
brew trust microsoft/mssql-release # necessário no Homebrew 6.0+
brew update
HOMEBREW_ACCEPT_EULA=Y brew install msodbcsql18
```

O comando `brew trust` não existe em versões antigas; nesses casos, omita-o.
[Instalação e diagnóstico oficiais no macOS](https://learn.microsoft.com/en-us/sql/connect/odbc/linux-mac/install-microsoft-odbc-driver-sql-server-macos).

## Pynia e ferramentas opcionais

Os módulos ACP, ferramentas de dados e MCP interno fazem parte do runtime.
Executáveis dos agentes Claude, Cursor, Copilot e Codex, suas contas e login
continuam sendo instalações externas do usuário, como no PyQt6. O gerenciador de
agentes oferece instalação/login; a distribuição não embute essas contas ou CLIs.
Os pacotes adicionais instalados para blocos Python ficam no perfil do Tauri,
sem modificar o Python ou a instalação PyQt6.

## Verificação do artefato

`source/datapyn_runtime/distribution.py` define um contrato único de módulos,
metadados, dialetos, clientes SDK e ferramentas. A especificação PyInstaller copia os metadados
das distribuições e dependências, além de seus módulos: isso preserva os entry
points usados pelo SQLAlchemy/Databricks e as consultas de versão feitas por
bibliotecas de autenticação. Qt permanece excluído.

Antes de empacotar, `build_runtime.py` verifica os drivers, os DBAPIs e a criação
de engines/pools relacionais sem abrir conexão. Para os SDKs documentais,
verifica interfaces públicas de consulta Cosmos, inicialização Mongo com
`connect=False`, BSON (ObjectId, Decimal128, datas e bytes), parser DNS e sessão
HTTP. O teste não instancia `CosmosClient`, pois o construtor acessa a conta,
e não usa URI SRV na inicialização offline, pois a descoberta exige DNS.
Não são criados dialects/DBAPIs fictícios para esses SDKs.
`--smoke` verifica o executável congelado,
sem `PYTHONPATH`, Python externo ou módulos do checkout, através de:

- `smoke_runtime.py`: SQL/Python, cancelamento e recuperação.
- `smoke_parity.py`: autocomplete, filtros, exportações, gráficos e integrações.
- `smoke_persistence.py`: sessões, documentos e restauração.
- `smoke_distribution.py`: todos os drivers, metadados, entry points, DBAPIs e
  executáveis `uv`/`ruff` realmente embutidos, além do arquivo CA usado em TLS/OAuth.
- `smoke_command.py`: o comando `datapyn` em um terminal e como servidor MCP, com o
  tempo até a primeira resposta.

```powershell
# Source, sem conectar a serviços externos
.\.venv\Scripts\python.exe scripts/tauri/smoke_distribution.py

# Artefato congelado já produzido
.\.venv\Scripts\python.exe scripts/tauri/smoke_distribution.py --executable build/tauri-runtime/x86_64-pc-windows-msvc/dist/datapyn-runtime/datapyn-runtime.exe
```

A falta de módulo, metadado, dialect ou ferramenta embutida reprova o build.
A presença do ODBC nativo é informada separadamente: o smoke da CI pode não ter
SQL Server instalado, enquanto o requisito deve ser provido no computador do
usuário. A verificação offline valida empacotamento e caminhos de inicialização;
autenticação e execução contra servidores reais exigem credenciais e aceite em
cada ambiente. Nenhum teste offline afirma ter autenticado em servidores reais.

## Aceite do instalador Windows na CI

`smoke_windows_installation.ps1` executa somente em runners Windows x64 hospedados
pelo GitHub Actions. Recusa execução local ou em runner próprio, exige `RUNNER_TEMP`
absoluto e usa uma pasta única com espaços para verificar a semântica de `/D` NSIS.
O workflow verifica a assinatura criptográfica Tauri antes de executar esse aceite.

O teste instala ODBC quiet no runner efêmero somente quando ausente, usando o MSI
Microsoft verificado e aceitando seus termos como dependência de teste. Instala o
NSIS com `/S` para o usuário do runner, verifica a identidade HKCU e executa os
quatro smokes contra o sidecar instalado e o do comando `datapyn`. Atualiza com um
servidor MCP aberto e confirma que ele continua respondendo e que o runtime de versões
anteriores sai. Todo estado Python usa pastas temporárias
explícitas. Nenhuma janela do DataPyn é aberta. Depois, desinstala silenciosamente e
confirma a remoção dos executáveis/registro Tauri, a volta do `PATH` do usuário, a
preservação do driver ODBC (incluindo hash da DLL) e do registro de instalação do PyQt6.

```powershell
# Exclusivamente no step Windows hospedado do GitHub Actions, após verificar .sig
./scripts/tauri/smoke_windows_installation.ps1 -InstallerPath $env:DATAPYN_NSIS_INSTALLER
```

Os testes locais desse script analisam a sintaxe e exercitam somente a validação
do ambiente/argumentos, sem executar MSI, setup, uninstaller ou GUI. A interação
inicial de consentimento/UAC continua sendo validada em aceite manual de VM limpa.
