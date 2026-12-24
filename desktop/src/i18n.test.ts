import {readFileSync} from "node:fs";
import {afterEach,describe,expect,it,vi} from "vitest";
import {getLocale,localizedSearch,setLocale,subscribeLocale,translate,translateCount} from "./i18n";
afterEach(()=>{setLocale("pt-BR");vi.unstubAllGlobals();});
describe("Live interface locale",()=>{
  it("reuses legacy keys, new visible labels and keeps unknown text intact",()=>{
    expect(translate("menu.save",{},"en-US")).toBe("Save");
    expect(translate("Nova conexão",{},"en-US")).toBe("New connection");
    expect(translate("Preferências de cópia",{},"en-US")).toBe("Copy preferences");
    expect(translate("Enter the connection name.",{},"pt-BR")).toBe("Informe o nome da conexão.");
    expect(translate("server-side custom error",{},"en-US")).toBe("server-side custom error");
  });
  it("leaves a text without letters as it is",()=>{
    for(const locale of ["pt-BR","en-US"] as const)expect([""," ",".","…","..."].map(text=>translate(text,{},locale))).toEqual([""," ",".","…","..."]);
  });
  it("interpolates user-provided names once without interpreting braces inside them",()=>{
    expect(translate("Excluir “{name}” do catálogo?",{name:"{admin} ☃"},"en-US")).toBe("Delete “{admin} ☃” from the catalog?");
  });
  it("notifies React stores on locale changes and permits unsubscribing",()=>{
    vi.stubGlobal("document",{documentElement:{lang:""}});const listener=vi.fn(),unsubscribe=subscribeLocale(listener);
    setLocale("en-US");expect(listener).toHaveBeenCalledOnce();expect(document.documentElement.lang).toBe("en-US");expect(getLocale()).toBe("en-US");
    setLocale("en-US");expect(listener).toHaveBeenCalledOnce();unsubscribe();setLocale("pt-BR");expect(listener).toHaveBeenCalledOnce();
  });
  it("finds settings in either language and without accents",()=>{
    expect(localizedSearch("password","Senha")).toBe(true);expect(localizedSearch("autenticacao","Autenticação")).toBe(true);expect(localizedSearch("unknown","Autenticação")).toBe(false);
  });
  it("starts in the saved language, before React applies the preferences",async()=>{
    vi.resetModules();vi.stubGlobal("document",{documentElement:{lang:""}});vi.stubGlobal("localStorage",{getItem:()=>JSON.stringify({locale:"en-US"})});
    const fresh=await import("./i18n");
    expect(fresh.getLocale()).toBe("en-US");expect(document.documentElement.lang).toBe("en-US");expect(fresh.translate("Análise {number}",{number:1})).toBe("Analysis 1");
  });
  it("tells apart Portuguese words with more than one meaning",()=>{
    expect(translate("Linhas|tipo de gráfico",{},"en-US")).toBe("Line");expect(translate("Linhas|traço do gráfico",{},"en-US")).toBe("Lines");expect(translate("Linhas",{},"en-US")).toBe("Rows");
    for(const source of ["Linhas|tipo de gráfico","Linhas|traço do gráfico","Linhas"])expect(translate(source,{},"pt-BR")).toBe("Linhas");
    expect(translate("Repetir",{},"en-US")).toBe("Repeat");expect(translate("Tentar novamente",{},"en-US")).toBe("Try again");
  });
  it("keeps the accents and the exact text of a known Portuguese source",()=>{
    for(const source of ["Saída Pynia","Área","{count} séries","Autocomplete","Catálogo","Erro"])expect(translate(source,{},"pt-BR")).toBe(source);
    expect(translate("Pynia Output",{},"pt-BR")).toBe("Saída Pynia");
    expect(["Saída Pynia","Erro","Executando…","Catálogo","grupo"].map(source=>translate(source,{},"en-US"))).toEqual(["Pynia Output","Error","Running…","Catalog","group"]);
    // English that arrives from the runtime becomes the label, not a file name or a chart option.
    expect(["Text","Chart","Lines"].map(source=>translate(source,{},"pt-BR"))).toEqual(["Texto","Gráfico","Linhas"]);
    const folders=["Tables","Views","Procedures","Functions"];
    expect(folders.map(source=>translate(source,{},"pt-BR"))).toEqual(["Tabelas","Views","Procedures","Funções"]);expect(folders.map(source=>translate(source,{},"en-US"))).toEqual(folders);
  });
  it("uses the singular only for one and formats the count in the interface language",()=>{
    const columns=(count:number)=>translateCount(count,"{count} coluna","{count} colunas");
    expect([0,1,2,1234].map(columns)).toEqual(["0 colunas","1 coluna","2 colunas","1.234 colunas"]);
    setLocale("en-US");expect([0,1,2,1234].map(columns)).toEqual(["0 columns","1 column","2 columns","1,234 columns"]);
    expect(translateCount(1,"{count} linha exportada para {path}","{count} linhas exportadas para {path}",{path:"C:/{count}.csv"})).toBe("1 row exported to C:/{count}.csv");
  });
});

describe("Messages that arrive ready-made",()=>{
  const english=(message:string)=>translate(message,{},"en-US");
  it("translates the sentence and keeps names, paths and counts",()=>{
    expect(english("Aberto: Linhas")).toBe("Opened: Linhas");
    expect(english("Salvo: C:/Área/Análise 1.dpw")).toBe("Saved: C:/Área/Análise 1.dpw");
    expect(english("Download: 1 linha · 0.1 MiB")).toBe("Download: 1 row · 0.1 MiB");
    expect(english("Download concluído: 1.234 linhas · C:/dados/vendas.csv")).toBe("Download complete: 1.234 rows · C:/dados/vendas.csv");
    expect(translate("Aberto: Rows",{},"pt-BR")).toBe("Aberto: Rows");
    const startup=(error:string)=>english(`Não foi possível iniciar o ambiente Python. ${error}`);
    expect(["","O runtime Python foi encerrado."].map(startup)).toEqual(["The Python environment could not be started.","The Python environment could not be started. The Python runtime has stopped."]);
  });
  it("translates every startup step that the desktop host may report",()=>{
    const read=(path:string)=>readFileSync(new URL(path,import.meta.url),"utf8");
    const message=read("../src-tauri/src/runtime.rs").match(/format!\("([^"]*\{description\}[^"]*)"\)/)![1];
    const reported=[...read("../src-tauri/src/runtime_startup_progress.rs").matchAll(/=> \("\w+", "([^"]+)"\)/g)].map(([,step])=>message.replace("{description}",step));
    expect(reported).toHaveLength(5);expect(reported.filter(text=>english(text) === text)).toEqual([]);
  });
  it("translates the title and the reason of a runtime error",()=>{
    expect(english("Dados inválidos: SQL MongoDB: filtro Like não suportado. Use SELECT, campos, WHERE, ORDER BY e LIMIT/OFFSET."))
      .toBe("Invalid data: MongoDB SQL: unsupported filter Like. Use SELECT, fields, WHERE, ORDER BY and LIMIT/OFFSET.");
    expect(english("Não foi possível reconectar: Acesso negado: login failed for 'loja'")).toBe("Could not reconnect: Access denied: login failed for 'loja'");
    const offline="O servidor db.exemplo não atendeu na porta 1433. Confira se o serviço está no ar e verifique o endereço, a porta e a rede.";
    const answer="The server db.exemplo did not answer on port 1433. Check that the service is running, and check the address, the port and the network.";
    expect(english(`Não foi possível conectar: ${offline}`)).toBe(`Could not connect: ${answer}`);
    expect(english(`Conexão interrompida: Não foi possível reconectar: ${offline}`)).toBe(`Connection interrupted: Could not reconnect: ${answer}`);
    expect(english("O servidor https://busca.exemplo:9200 não atendeu. Confira se o serviço está no ar e verifique o endereço e a rede."))
      .toBe("The server https://busca.exemplo:9200 did not answer. Check that the service is running, and check the address and the network.");
    expect(english("Objeto não encontrado: main.clientes")).toBe("Object not found: main.clientes");
    expect(english("Erro no Python: NameError: name 'x' is not defined (linha 3)")).toBe("Python error: NameError: name 'x' is not defined (line 3)");
  });
  it("shows the English errors of the runtime in Portuguese",()=>{
    const shown={
      "Connect this session to a database first":"Conecte esta sessão a um banco de dados primeiro.",
      "Connection established":"Conexão estabelecida.",
      "Authentication is verified when opening the ACP conversation":"A autenticação é conferida ao abrir a conversa com o agente.",
      "Unknown variable: Rows":"Variável não encontrada: Rows",
      "Variable vendas already exists; choose another name or enable replacement":"A variável vendas já existe; escolha outro nome ou permita a substituição.",
      "Dados inválidos: No columns to parse from file":"Dados inválidos: Nenhuma coluna encontrada no arquivo.",
      "ValueError: Invalid package version":"ValueError: A versão do pacote é inválida.",
      "Unable to start Python runtime: Python runtime stopped. Run the desktop development setup.":"Não foi possível iniciar o runtime Python: O runtime Python parou. Execute a preparação do ambiente de desenvolvimento.",
    };
    for(const [message,portuguese] of Object.entries(shown))expect(translate(message,{},"pt-BR")).toBe(portuguese);
    expect(Object.keys(shown).map(english)).toEqual(["Connect this session to a database first","Connection established","Authentication is verified when opening the ACP conversation","Unknown variable: Rows","Variable vendas already exists; choose another name or enable replacement",
      "Invalid data: No columns to parse from file","ValueError: Invalid package version","Unable to start Python runtime: Python runtime stopped. Run the desktop development setup."]);
  });
  it("leaves unknown messages alone",()=>{
    for(const message of ["constructor","toString","Mensagem do banco: tabela ausente","ORA-00942: table or view does not exist","Pesquisar algo"])expect(english(message)).toBe(message);
  });
  it("survives an error that repeats a known title thousands of times",()=>{
    const repeated="Erro: ".repeat(20000);
    expect(english(`${repeated}fim`)).toMatch(/^Error: Error: .*Erro: fim$/);
  });
});
