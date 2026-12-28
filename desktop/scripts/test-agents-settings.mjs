import assert from "node:assert/strict";
import {dirname,resolve} from "node:path";
import {fileURLToPath} from "node:url";
import {createServer} from "vite";
import {chromium} from "playwright";

const root=resolve(dirname(fileURLToPath(import.meta.url)),".."),route="/__agents_settings_test",shots=process.env.DATAPYN_TEST_SHOTS;
const server=await createServer({root,cacheDir:"node_modules/.vite-agents-settings-tests",plugins:[{name:"agents-settings-fixture",configureServer(server){server.middlewares.use(route,async(_request,response)=>{
  response.setHeader("Content-Type","text/html");response.end(await server.transformIndexHtml(route,'<!doctype html><html><body><div id="root"></div><script type="module" src="/tests/agents-settings.fixture.tsx"></script></body></html>'));
});}}],server:{host:"127.0.0.1",port:0,watch:null,hmr:false}});
const TEXTS={
  "pt-BR":{allow:"Permitir que agentes de IA usem suas conexões",every:"Todas as conexões",connect:"Conectar um agente",copy:"Copiar",copied:"Copiado",terminal:"Usar o comando datapyn no terminal",rows:"Máximo de linhas",time:"Tempo máximo (segundos)",
    clear:"Limpar",quiet:"O que os agentes fizerem aparece aqui e fica só neste computador.",highest:"Até 5.000.000 linhas por resultado e 86.400 segundos por comando.",missing:"O comando datapyn não está disponível nesta instalação.",search:"Pesquisar configurações",path:"O PATH do Windows tem um formato inesperado e não foi alterado.",
    first:/Consultou · Claude Code · 23\/12\/2026.* · 100 linhas · resultado parcial · 0,41 s/,changed:/Executou · Claude Code · .* · 3 linhas · 0,02 s/,last:/Listou as tabelas · Terminal · .* · 1 linha · 0,04 s/},
  "en-US":{allow:"Let AI agents use your connections",every:"All connections",connect:"Connect an agent",copy:"Copy",copied:"Copied",terminal:"Use the datapyn command in the terminal",rows:"Maximum rows",time:"Maximum time (seconds)",
    clear:"Clear",quiet:"What agents do appears here and stays only on this computer.",highest:"Up to 5,000,000 rows per result and 86,400 seconds per statement.",missing:"The datapyn command is not available in this installation.",search:"Search settings",path:"The Windows PATH has an unexpected format and was not changed.",
    first:/Queried · Claude Code · 12\/23\/26.* · 100 rows · partial result · 0\.41 s/,changed:/Ran · Claude Code · .* · 3 rows · 0\.02 s/,last:/Listed the tables · Terminal · .* · 1 row · 0\.04 s/},
};
let browser;
await server.listen();
try{
  browser=await chromium.launch({headless:true});
  const context=await browser.newContext({viewport:{width:1200,height:900},timezoneId:"America/Sao_Paulo"}),page=await context.newPage(),errors=[];
  await context.grantPermissions(["clipboard-read","clipboard-write"]);
  page.setDefaultTimeout(8000);page.on("pageerror",error=>errors.push(error.message));
  const address=`http://127.0.0.1:${server.httpServer.address().port}${route}`;
  const writes=()=>page.evaluate(()=>window.__AGENTS_TEST__.calls.filter(call=>call.method==="agents.settings.set").map(call=>call.params));
  const access=()=>page.evaluate(()=>window.__AGENTS_TEST__.access());
  const clipboard=()=>page.evaluate(()=>navigator.clipboard.readText());
  for(const [locale,text] of Object.entries(TEXTS)){
    const box=name=>page.getByRole("checkbox",{name,exact:true}),button=name=>page.getByRole("button",{name,exact:true});
    await page.goto(`${address}?locale=${locale}`);
    // Access starts off and each choice is saved at once, with the language that agents get.
    await box(text.allow).waitFor();assert.equal(await box(text.allow).isChecked(),false);
    await box(text.allow).check();await box("Vendas").check();
    assert.equal(await box("Loja").evaluate(element=>element.indeterminate),true);
    await box("Loja").check();await box("Loja / Filial").check();
    assert.equal(await box(text.every).evaluate(element=>element.indeterminate),true);
    await box(text.every).check();await box("Loja").uncheck();
    await page.waitForFunction(()=>window.__AGENTS_TEST__.calls.filter(call=>call.method==="agents.settings.set").length===6);
    assert.deepEqual(await writes(),[{enabled:true},{connections:["c1"]},{connections:["c1","c2"]},{connections:["c1","c2","c3"]},{connections:["c1","c2","c3","c4"]},{connections:["c3","c4"]}].map(change=>({...change,locale})));
    // Limits are saved when the field is left, inside the range.
    await page.getByText(text.highest,{exact:true}).waitFor();
    await page.getByLabel(text.rows,{exact:true}).fill("20000");await page.getByLabel(text.time,{exact:true}).fill("");await page.getByLabel(text.time,{exact:true}).press("Enter");
    await page.waitForFunction(()=>window.__AGENTS_TEST__.access().max_rows===20000);
    await page.getByLabel(text.rows,{exact:true}).fill("99999999");await page.getByLabel(text.rows,{exact:true}).press("Enter");
    await page.waitForFunction(()=>window.__AGENTS_TEST__.access().max_rows===5_000_000);
    assert.equal(await page.getByLabel(text.time,{exact:true}).inputValue(),"600");assert.equal((await writes()).length,8);
    // Every agent gets a text that keeps the path with spaces in one piece.
    const program="C:\\Users\\demo\\AppData\\Local\\DataPyn Tauri\\bin\\datapyn.exe";
    for(const [name,expected] of [["Claude Code",`claude mcp add --transport stdio --scope user datapyn -- "${program}" mcp`],["Codex",`codex mcp add datapyn -- "${program}" mcp`],["Gemini CLI",`gemini mcp add -s user datapyn "${program}" mcp`]]){
      await button(name).click();await button(text.copy).click();await button(text.copied).waitFor();assert.equal(await clipboard(),expected);
    }
    for(const [name,entry] of [["Cursor","mcpServers"],["VS Code","servers"],["Copilot CLI","mcpServers"],["Claude Desktop","mcpServers"]]){
      await button(name).click();await button(text.copy).click();await button(text.copied).waitFor();
      const {command,args}=JSON.parse(await clipboard())[entry].datapyn;assert.deepEqual([command,args],[program,["mcp"]]);
    }
    await box(text.terminal).check();await page.waitForFunction(()=>window.__AGENTS_TEST__.access().command.in_terminal);
    await box(text.terminal).uncheck();await page.waitForFunction(()=>!window.__AGENTS_TEST__.access().command.in_terminal);
    const entries=page.locator(".agents-activity li");
    assert.match(await entries.first().innerText(),text.first);assert.match(await entries.nth(1).innerText(),text.changed);assert.match(await entries.last().innerText(),text.last);
    await button(text.clear).click();await page.getByText(text.quiet,{exact:true}).waitFor();
    // The search of the settings finds a connection and nothing else.
    await page.getByLabel(text.search,{exact:true}).fill("caixa");await box("Caixa").waitFor();
    assert.equal(await box("Vendas").count()+await box(text.allow).count(),0);
    // A failure shows what is really saved.
    await page.goto(`${address}?locale=${locale}&fail=save`);await box(text.allow).click();await page.getByRole("alert").filter({hasText:"Agent settings not saved"}).waitFor();
    assert.equal(await box(text.allow).isChecked(),false);assert.equal((await access()).enabled,false);
    await page.goto(`${address}?locale=${locale}&fail=command`);await box(text.terminal).click();await page.getByRole("alert").filter({hasText:text.path}).waitFor();
    assert.equal(await box(text.terminal).isChecked(),false);
    await page.goto(`${address}?locale=${locale}&fail=load`);await page.getByRole("alert").filter({hasText:"Agent settings unavailable"}).waitFor();assert.equal(await box(text.allow).count(),0);
    await page.goto(`${address}?locale=${locale}&no-command&quiet`);await page.getByText(text.missing,{exact:true}).waitFor();assert.equal(await box(text.terminal).count(),0);
    console.log(`PASS ${locale}: off by default, choices saved one by one, limits, setup of each agent, terminal, activity, search and failures`);
  }
  // Fast clicks are saved in order and end in the last choice.
  await page.goto(`${address}?delay=60`);const every=page.getByRole("checkbox",{name:TEXTS["pt-BR"].every,exact:true});await every.waitFor();
  for(let turn=0;turn<5;turn++)await every.click();
  assert.equal(await every.isChecked(),true);await page.waitForFunction(()=>window.__AGENTS_TEST__.calls.filter(call=>call.method==="agents.settings.set").length===5);await page.waitForTimeout(120);
  assert.equal(await every.isChecked(),true);assert.deepEqual((await access()).connections,["c1","c2","c3","c4"]);
  // Nothing is cut in both themes, also in the smallest window with the largest letters.
  for(const [theme,width,size] of [["dark",1200,12],["light",1200,12],["light",960,16],["dark",960,24]]){
    await page.setViewportSize({width,height:900});await page.goto(`${address}?theme=${theme}&size=${size}`);await page.locator(".agents-activity").waitFor();
    const wide=await page.evaluate(()=>[document.documentElement,...document.querySelectorAll(".settings-content,.agents-settings,.agents-settings *")].filter(element=>element.scrollWidth>element.clientWidth+1&&getComputedStyle(element).display!=="inline"&&!["LEGEND"].includes(element.tagName)).map(element=>`${element.tagName}.${element.className}`));
    assert.deepEqual(wide,[],`${theme} ${width} ${size}`);
    if(shots)for(const place of [".agents-settings",".agents-clients",".agents-activity"]){await page.locator(place).evaluate(element=>element.scrollIntoView());await page.screenshot({path:`${shots}/mcp-${theme}-${width}-${size}${place}.png`});}
  }
  assert.deepEqual(errors,[]);
}finally{await browser?.close();await server.close();}
