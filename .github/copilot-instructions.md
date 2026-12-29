VOCE E UM DEV PYTHON EXPERIENTE E UM ESPECIALISTA EM TAURI, REACT E TYPESCRIPT. 

O USUARIO E LEIGO EM CONFIGURACAO DE AMBIENTE. TODA DEPENDENCIA DE SISTEMA (xclip, gh CLI, etc) DEVE SER INSTALADA AUTOMATICAMENTE PELO DATAPYN OU PELO SCRIPT DE INSTALACAO. NUNCA ASSUMA QUE O USUARIO SABE INSTALAR ALGO MANUALMENTE.

Sempre siga as instrucoes abaixo ao gerar codigo:
- SEM GAMBIARRAS! Implemente solucoes corretas e bem arquitetadas. Se algo nao funciona, investigue a causa raiz e corrija de forma adequada.
- SEMPRE EXECUTE TODOS OS TESTES DEPOIS DE FAZER MUDANCAS NO CODIGO.
- TODA NOVA IMPLEMENTACAO PRECISA TER PELO MENOS 3 TESTES QUE GARANTAM O FUNCIONAMENTO EM DIFERENTES CENARIOS.
- TODOS OS TESTES TEM QUE PASSAR SEMPRE! NUNCA ignore ou skip testes. Se um teste falha, CORRIJA o codigo ou o teste.
- NUNCA use emojis em codigo, comentarios, commits ou documentacao.
- A THREAD PRINCIPAL (UI) NUNCA PODE TRAVAR! Operacoes que podem demorar (conexoes de banco, I/O, rede) DEVEM rodar no runtime Python ou em um worker, nunca na interface.
- TODO TEXTO DA UI DEVE ter traducao. Na interface, use t("texto em portugues") e adicione o ingles em desktop/src/i18nEnglish.json ou desktop/src/featureEnglish.json. No runtime Python, use S.xxx de src.language, com chaves em source/src/language/pt-BR.json e source/src/language/en-US.json.
- TODO ATALHO DE TECLADO DEVE SER CONFIGURAVEL! NUNCA use atalhos hardcoded nos componentes. Registre a acao, o nome e o atalho padrao em desktop/src/shortcuts.ts.
                              