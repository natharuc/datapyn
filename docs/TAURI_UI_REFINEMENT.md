# Revisão da interface Tauri

Correções de 04/10/2026 na branch `codex/tauri-migration`:

- Splash e interface com superfícies planas, cores discretas e labels funcionais. Removidos slogans, textos decorativos, status duplicados e instruções permanentes em estados vazios.
- Cabeçalho dos blocos com linguagem, nome, conexão SQL, banco/schema e execução. Banco/schema usam seletores pesquisáveis no próprio cabeçalho; ações secundárias ficam no menu. Estados de fila, execução, erro e cancelamento permanecem visíveis.
- Diagnósticos válidos não adicionam uma barra a cada bloco. Erros, avisos e limitações continuam no editor e no painel de diagnóstico.
- Menus de conexões e blocos usam portal na janela de origem, posição limitada ao viewport, navegação por teclado e fechamento por Escape/clique externo. Não acionam atalhos do aplicativo nem propagam cliques para o cabeçalho do bloco.
- Modais compartilham foco e portal, com espaçamento, campos e botões adaptáveis. Ajuda técnica fica recolhida; campos desabilitados por fieldset saem da navegação por Tab.
- Blocos e toolbar se adaptam à largura disponível. Menus do Monaco continuam fora do recorte dos docks. Removidos estilos antigos de gráficos que conflitavam com o componente atual.

O autocomplete e os avisos por aba estão documentados em [TAURI_AUTOCOMPLETE.md](TAURI_AUTOCOMPLETE.md) e [TAURI_NOTIFICATIONS.md](TAURI_NOTIFICATIONS.md).

## Abertura de conexão e topo dos blocos — 05/10/2026

A aba em abertura mostra um spinner durante a preparação da sessão e a autenticação do banco. O painel da análise informa `Preparando sessão…` ou `Conectando e autenticando…`, com o nome da conexão. Uma falha substitui o mesmo aviso pelo erro e pela ação de nova tentativa; a indicação permanece na aba de origem ao trocar de análise. Não depende da barra de status global. A autenticação fica pendente até a resposta do driver, inclusive no login OAuth.

Execuções e buscas de metadados aguardam o término da abertura. Repetir a abertura da mesma conexão reutiliza a solicitação pendente; outra conexão na mesma aba é recusada enquanto isso. Fechar a aba ou trocar de workspace invalida a resposta tardia. O erro de conexão SQL não impede executar Python na sessão já criada.

Executar agora fica à esquerda do cabeçalho, junto ao arraste, recolhimento e linguagem, conforme o fluxo PyQt6. Nome, conexão, banco/schema e ações ficam no grupo seguinte. Em painéis estreitos, esse grupo quebra para uma segunda linha sem esconder os controles principais. O botão continua executando somente a seleção quando ela existe.

A fixture de estilos cobre também preparação, autenticação, erro longo e estado pronto: 48 verificações de estado nos 12 cenários de tema/tamanho/fonte, com nova tentativa por teclado, contraste e ausência de overflow. Testes do controller usam autenticação adiada para verificar isolamento, erros, retry e respostas tardias, sem usar bancos do usuário.

Aceite final de 05/10: 773 testes frontend, 777 runtime, 36 Rust, 65 cenários Monaco headless e 12 cenários de tema passaram. TypeScript, Ruff, build Tauri de produção e os três smokes do runtime congelado passaram; a ponte nativa também foi testada em release com esse sidecar. O pacote atualizado está em `build/tauri-preview-current/`, com frontend e runtime recompilados. Os testes usaram dados sintéticos e SQLite temporário, sem operar o desktop ou conectar a servidores privados.

## Espaçamento, tamanhos e menus — 23/12/2026

- Tudo que acompanha texto usa `rem`: fontes, alturas de barra, larguras de diálogo e de menu. `App.tsx` aplica o tamanho da interface (9 a 24) na raiz do documento, e as medidas crescem juntas. `:root` em `styles.css` deve continuar com `font-size: 12px`, a base da conversão. Traços, raios e ícones continuam em `px`.
- Botões que abrem um menu usam `MenuButton`. Ele mostra o `ContextMenu` em portal e fecha com Esc, clique externo ou outro clique no botão. Um `<details>` não serve como menu: não fecha sozinho e é cortado em painéis baixos.
- `.results-panel` é o contêiner `datapyn-panel`, declarado em `styles.css`. A declaração não pode ficar em `chartPanel.css`, que só carrega quando um gráfico é aberto. A grade usa o contêiner para manter a barra em uma linha na largura mínima da janela.
- Dados e gráficos ficam na mesma faixa de abas. As variáveis que o runtime cria para a conexão (`db_engine`, `db_host` e outras) ficam recolhidas em "Dados da conexão".
- Com conexões salvas, o botão da barra abre a mesma lista do bloco (`ConnectionPicker`), e um clique escolhe. "Conectar sem salvar" leva ao formulário, que abre direto quando não há nenhuma salva. A barra e o bloco mostram o nome da conexão em todos os caminhos (escolha, aba nova, reabertura) e já enquanto ela abre.
- Cada editor Monaco é montado em um elemento criado pelo documento atual. O React reaproveita o elemento externo quando o painel muda de janela, e o Monaco recusa elementos criados por uma janela já fechada.

Conferido com dados fictícios nos dois temas, em português e inglês, com a interface em 12, 16 e 24 e janelas de 960×640 e 1440×900. Os diálogos principais foram medidos em cinco combinações, sem corte nem rolagem horizontal.

## Aparência própria — 23/12/2026

O app inteiro segue a linguagem da tela de abertura: azul da marca em áreas chapadas, o símbolo recortado em um tom mais escuro, títulos em negrito e âmbar no botão Executar. Nenhum controle mudou de lugar nem de função. Os atalhos de Abrir e Salvar, antes escritos no cabeçalho, agora aparecem na dica do botão.

Regras para telas novas:

- As cores vêm de `theme.css`. Azul marca seleção, foco e a ação principal dos diálogos. Âmbar fica para Executar e para o que precisa aparecer sobre o azul.
- O canvas, o editor e a janela não leem essas variáveis. `gridColors.ts`, `chartModel.ts`, `MonacoBlock.tsx`, `splash.css`, `index.html`, `splash.html`, `tauri.conf.json` e `window_frame.rs` repetem alguns valores. `gridColors.test.ts` confere só a grade e o gráfico; o resto precisa ser trocado junto.
- Painéis são blocos separados por um vão de 6 px na cor da janela, sem linhas entre eles. Os cantos têm 4 px em botões e campos e 6 px em blocos, diálogos e menus.
- Não use faixa colorida na lateral, bolinha de status, contorno tracejado nem título em maiúsculas. O estado normal não precisa de aviso: a barra inferior só mostra o runtime quando ele está fora do ar.
- Fonte monoespaçada só em código e dados.
- O rodapé dos diálogos fica sempre visível, e o conteúdo rola atrás dele.
- Painéis flutuantes ficam fora de `.datapyn-dock`. As regras do Dockview em `docking.css` precisam valer também para `.dv-shell`.

### Barra de título no Windows

No Windows, o cabeçalho do app é a barra de título da janela principal. `lib.rs` tira a barra nativa e `window_frame.rs` avisa a página, que desenha os botões em `WindowControls.tsx`. No Linux e no macOS a barra do sistema continua.

- Arrastar, maximizar com clique duplo e abrir o menu da janela vêm de `app-region: drag`, em `windowControls.css`. Os botões do cabeçalho e a fileira de abas já são exceção. Outro tipo de controle ali, ou uma camada que passe por cima do cabeçalho, precisa entrar na lista de `no-drag`; sem isso, o clique arrasta a janela.
- Só entram nessa lista caixas que ficam paradas. A cada movimento de uma caixa com `app-region`, o WebView2 refaz a área de arrastar inteira na thread da janela. No WebView2 159 o valor é herdado (no Chromium 151 ainda não era), e até a 1.4.3 o ícone que gira na aba durante uma consulta repetia isso a cada quadro: a janela parava de responder. Por isso a primeira regra do arquivo tira tudo da área com `initial`, já que `none` vale como `no-drag`. `npm --prefix desktop run test:title-bar` confere no Edge que a área fica parada.
- Uma janela filha invisível cobre os três botões e responde ao Windows por eles. É ela que abre os layouts de encaixe do Windows 11, e continua respondendo com a página ocupada. Se ela não puder ser criada, os botões funcionam pela página, sem os layouts.
- Painéis em janela separada mantêm a barra nativa, pintada de azul no Windows 11.

Conferido no app compilado, com dados fictícios: maximizar, restaurar, minimizar, fechar, menu da janela, bordas de redimensionar, janela separada e tamanho e posição iguais depois de reabrir, inclusive maximizada. Os layouts de encaixe, as escalas de 125% e 150% e o Windows 10 ainda dependem de conferência manual.

## Tema e buscas

As superfícies, textos, foco, bordas e estados agora vêm de `desktop/src/theme.css`. Abas ativas, a faixa de resultados, botões de novos blocos, Explorer, menus, modais e Pynia deixam de depender de cores escuras fixas. O tema claro conserva o contraste dos textos e botões de execução.

Os campos compostos de pesquisa têm uma única borda e superfície no contêiner. Seus inputs internos são transparentes, sem padding ou borda duplicados; `:focus-within` destaca o campo inteiro. A correção cobre conexões, objetos, variáveis, arquivos de variáveis, resultados e banco/schema.

Pynia usa símbolos locais de Claude, Cursor, GitHub Copilot e Codex, com variantes para cada tema e proporções preservadas. Codex usa sua marca atual com flor e terminal. As fontes dos arquivos estão em [agents/README.md](../desktop/src/assets/agents/README.md); somente integrações desconhecidas usam um ícone genérico.

`npm --prefix desktop run test:theme` exercita os estilos de produção em uma fixture isolada, sem abrir janelas do aplicativo. Os 12 cenários cobrem claro/escuro, larguras de 320/720/1280 pixels e fontes Ubuntu 12/Consolas 16. Verificam contraste mínimo de 4,5 para textos e placeholders, ausência de overflow nos painéis, foco das buscas e carregamento/seleção das variantes dos logos. Isso não substitui uma conferência de todas as telas com dados e tamanhos reais do usuário.

Na revisão de 04/10, as suítes passaram por 624 testes frontend e 737 testes runtime; TypeScript, Ruff, build Tauri de produção e os três smokes do runtime congelado passaram. O pacote incluiu o tratamento de strings PostgreSQL. O teste visual foi interrompido a pedido do usuário após observar a janela principal. Nenhum dado de perfil real foi usado nos testes.

No benchmark final do sidecar distribuído, com 10 amostras e catálogo SQLite privado, o RPC SQL aquecido teve mediana de 0,387 ms e p95 de 0,568 ms; Python teve mediana de 0,277 ms e p95 de 0,728 ms. O primeiro carregamento do catálogo levou 38,336 ms. São medidas do runtime local, não uma garantia de latência da interface ou de servidores externos.
