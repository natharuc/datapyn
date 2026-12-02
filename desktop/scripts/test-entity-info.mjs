import assert from "node:assert/strict";
import {mkdir} from "node:fs/promises";
import {dirname,resolve} from "node:path";
import {fileURLToPath} from "node:url";
import {createServer} from "vite";
import {chromium} from "playwright";

// Isolated browser fixture; never uses a native window, database or user profile.
const root=resolve(dirname(fileURLToPath(import.meta.url)),"..");
const output=process.env.DATAPYN_ENTITY_QA_OUTPUT?resolve(process.env.DATAPYN_ENTITY_QA_OUTPUT):undefined;
const server=await createServer({root,cacheDir:"node_modules/.vite-entity-info-tests",server:{host:"127.0.0.1",port:0,strictPort:false,watch:null,hmr:false}});
let browser,passed=0;
const errors=[];
const tab=(page,name)=>page.locator(`[role="tab"][data-entity-tab="${name}"]`);
const panel=page=>page.getByRole("tabpanel");
const turn=page=>page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
const fixture=(page,action,...args)=>page.evaluate(({action,args})=>window.__ENTITY_INFO_TEST__[action](...args),{action,args});
const translate=(page,text,variables={})=>fixture(page,"translate",text,variables);
const digits=value=>String(value).replace(/[^0-9]/g,"");

async function open(page,locale="pt-BR",theme="dark",scenario="sqlserver",width=1280,height=900){
  await page.setViewportSize({width,height});
  await page.goto(`http://127.0.0.1:${server.httpServer.address().port}/entity-info-test.html?locale=${locale}&theme=${theme}&scenario=${scenario}`);
  await page.waitForFunction(()=>Boolean(window.__ENTITY_INFO_TEST__));
  await page.locator("#open-entity").click();
  await tab(page,"overview").waitFor();
  await page.evaluate(()=>document.fonts.ready);
}

async function screenshot(page,name){if(output)await page.screenshot({path:resolve(output,`${name}.png`),fullPage:true});}

async function bounds(page,name){
  const value=await page.getByRole("dialog").evaluate(element=>{
    const box=element.getBoundingClientRect(),close=element.querySelector(".modal-header .icon-button")?.getBoundingClientRect();
    return {left:box.left,right:box.right,top:box.top,bottom:box.bottom,width:innerWidth,height:innerHeight,
      documentWidth:document.documentElement.scrollWidth,outerOverflow:element.scrollHeight-element.clientHeight,closeLeft:close?.left,closeRight:close?.right};
  });
  assert(value.left>=0&&value.top>=0&&value.right<=value.width+1&&value.bottom<=value.height+1,`${name}: dialog exceeds viewport`);
  assert(value.documentWidth<=value.width+1,`${name}: page overflows horizontally`);
  assert(value.outerOverflow<=2,`${name}: modal itself scrolls instead of its content`);
  assert(value.closeLeft!==undefined&&value.closeRight!==undefined&&value.closeLeft>=value.left&&value.closeRight<=value.right+1,`${name}: close button is displaced by the entity name`);
}

async function mainScenarios(page){
  for(const locale of ["pt-BR","en-US"])for(const theme of ["dark","light"]){
    const name=`${theme}-${locale}`;
    await open(page,locale,theme);
    const dialog=page.getByRole("dialog");
    assert.equal(await dialog.locator("[data-entity-metric=columns]").innerText().then(digits),"24");
    assert.equal(await dialog.locator("[data-entity-metric=rows]").innerText().then(digits),"12340500");
    assert.equal(await dialog.locator("[data-entity-metric=indexes]").innerText().then(digits),"2");
    assert.ok((await dialog.innerText()).includes("Orders"));
    await bounds(page,name);await screenshot(page,`overview-${name}`);
    const initialCalls=await page.evaluate(()=>window.__ENTITY_INFO_TEST__.calls.length);
    await tab(page,"overview").focus();await page.keyboard.press("ArrowRight");
    assert.equal(await tab(page,"columns").getAttribute("aria-selected"),"true",`${name}: ArrowRight does not activate next tab`);
    assert.equal(await tab(page,"columns").evaluate(element=>element===document.activeElement),true);
    const search=page.getByPlaceholder(await translate(page,"Filtrar colunas…"));
    await search.fill("customer_code");
    assert.equal(await panel(page).getByRole("row").count(),2,`${name}: column filter is not scoped`);
    const customer=panel(page).getByRole("row").nth(1);
    assert.ok((await customer.innerText()).includes("nvarchar(50)"),`${name}: display_type was ignored`);
    assert.ok((await customer.innerText()).includes(await translate(page,"{count} caracteres",{count:50})),`${name}: maximum length is missing`);
    await search.fill("amount");
    const amount=await panel(page).getByRole("row").nth(1).innerText();
    assert.ok(amount.includes("numeric(16,2)")&&amount.includes("16")&&amount.includes("2"),`${name}: numeric precision/scale missing`);
    await search.fill("notes");
    assert.ok((await panel(page).getByRole("row").nth(1).innerText()).includes(await translate(page,"Não informado")),`${name}: unknown nullability is invented`);
    await search.fill("id");
    const idRow=panel(page).getByRole("row").filter({has:page.getByText("id",{exact:true})});
    assert.ok((await idRow.innerText()).includes(await translate(page,"Não")),`${name}: nullable NO was displayed as Yes`);
    await search.fill("");
    const before=await dialog.locator(".modal-header").boundingBox(),tabBefore=await tab(page,"columns").boundingBox();
    const scrolled=await panel(page).evaluate(element=>{
      const candidates=[element,...element.querySelectorAll("*")].filter(node=>node instanceof HTMLElement&&node.scrollHeight>node.clientHeight+24&&["auto","scroll"].includes(getComputedStyle(node).overflowY));
      const target=candidates[0];if(!target)return false;target.scrollTop=target.scrollHeight;return target.scrollTop>0;
    });
    assert(scrolled,`${name}: column content has no bounded scrolling viewport`);await turn(page);
    assert.equal((await dialog.locator(".modal-header").boundingBox()).y,before.y,`${name}: header moved while content scrolled`);
    assert.equal((await tab(page,"columns").boundingBox()).y,tabBefore.y,`${name}: tabs moved while content scrolled`);
    await tab(page,"indexes").click();
    assert.ok((await panel(page).innerText()).includes("IX_Orders_Customer"));
    assert.ok((await panel(page).innerText()).includes("customer_code"));
    assert.ok((await panel(page).innerText()).includes("created_at"),`${name}: included index columns are missing`);
    await tab(page,"keys").click();
    const keys=await panel(page).innerText();
    assert.ok(keys.includes("FK_Orders_Customers")&&keys.includes("Customers")&&keys.includes("customer_code"),`${name}: foreign key relation is missing`);
    assert.ok(keys.includes("tenant_id")&&keys.includes("PK_Orders"),`${name}: composite primary key is missing`);
    assert.ok(keys.includes("UQ_Orders_Reference")&&keys.includes("CK_Orders_Amount"),`${name}: unique/check constraints are missing`);
    await screenshot(page,`keys-${name}`);
    await tab(page,"definition").click();
    assert.equal(await dialog.locator("details").count(),0,`${name}: technical metadata JSON is exposed as raw disclosure panels`);
    await screenshot(page,`definition-${name}`);
    await panel(page).getByRole("button",{name:await translate(page,"Copiar SQL"),exact:true}).click();
    await page.waitForFunction(()=>window.__ENTITY_INFO_TEST__.copied.length===1);
    assert.equal(await page.evaluate(()=>window.__ENTITY_INFO_TEST__.copied[0]),await page.evaluate(()=>window.__ENTITY_INFO_TEST__.definition));
    await fixture(page,"clipboardFailure",true);
    await panel(page).getByRole("button",{name:/Copiar SQL|Copy SQL|Copiado|Copied/}).click();
    await page.getByText(await translate(page,"Não foi possível copiar. Selecione o texto para copiar manualmente."),{exact:true}).waitFor();
    await fixture(page,"clipboardFailure",false);
    assert.equal(await page.evaluate(()=>window.__ENTITY_INFO_TEST__.calls.length),initialCalls,`${name}: tabs/filter/copy trigger extra database requests`);
    await tab(page,"definition").focus();await page.keyboard.press("Home");
    assert.equal(await tab(page,"overview").getAttribute("aria-selected"),"true");
    await page.keyboard.press("End");assert.equal(await tab(page,"definition").getAttribute("aria-selected"),"true");
    await page.keyboard.press("Tab");assert.equal(await page.evaluate(()=>Boolean(document.activeElement?.closest('[role="dialog"]'))),true);
    await page.keyboard.press("Escape");await dialog.waitFor({state:"detached"});
    assert.equal(await page.evaluate(()=>document.activeElement?.id),"open-entity",`${name}: dialog does not restore focus`);
    console.log(`PASS ${name}: metadata, tabs/keyboard, limits, filter, fixed chrome, copy and focus`);passed++;
  }
}

async function edgeScenarios(page){
  for(const width of [960,780]){
    await open(page,"pt-BR","light","sqlserver",width,640);
    await tab(page,"columns").click();await bounds(page,`compact-${width}`);await screenshot(page,`columns-light-${width}`);
    await fixture(page,"scenario","huge");await tab(page,"overview").waitFor();
    await page.waitForFunction(()=>document.querySelector("[data-entity-metric=rows]")?.textContent?.replace(/[^0-9]/g,"")==="9223372036854775807");
    await bounds(page,`long-name-${width}`);
    const count=await page.locator("[data-entity-metric=rows]").innerText();
    assert.equal(digits(count),"9223372036854775807",`compact-${width}: large integer lost precision`);
    passed++;
  }
  for(const scenario of ["postgresql","sqlite","mongodb","procedure","procedure-empty","restricted","empty","escaped"]){
    await open(page,"en-US","dark",scenario);
    if(scenario==="postgresql"){
      assert.equal(digits(await page.locator("[data-entity-metric=rows]").innerText()),"0");
      await tab(page,"columns").click();assert.ok((await panel(page).innerText()).includes("numeric(12,0)"));
    }
    if(scenario==="sqlite"||scenario==="mongodb"||scenario==="restricted"){
      assert.equal(digits(await page.locator("[data-entity-metric=rows]").innerText()),"",`${scenario}: unavailable count became a number`);
      await tab(page,"columns").click();assert.ok((await panel(page).innerText()).length>0);
    }
    if(scenario==="procedure"){
      await tab(page,"parameters").click();assert.ok((await panel(page).innerText()).includes("@from_date"));assert.ok((await panel(page).innerText()).includes("numeric(16,2)"));
      await screenshot(page,"parameters-dark-en-US");
    }
    if(scenario==="procedure-empty"){
      await tab(page,"parameters").click();assert.equal(await panel(page).getByRole("row").count(),0);
      assert.ok((await panel(page).innerText()).includes(await translate(page,"Nenhum parâmetro informado.")),"empty routine parameters have no clear state");
    }
    if(scenario==="escaped"){
      await tab(page,"columns").click();assert.equal(await panel(page).locator("img,script").count(),0);assert.ok((await panel(page).innerText()).includes("<img src=x onerror=alert(1)>"));
    }
    await bounds(page,scenario);passed++;
  }
  await open(page);await page.keyboard.press("Escape");await fixture(page,"mode","error-once");await page.locator("#open-entity").click();
  await page.getByRole("alert").filter({hasText:"Synthetic metadata permission denied"}).waitFor();
  await screenshot(page,"error-dark-pt-BR");
  await page.getByRole("button",{name:await translate(page,"Tentar novamente"),exact:true}).click();await tab(page,"overview").waitFor();
  assert.equal(await page.evaluate(()=>window.__ENTITY_INFO_TEST__.calls.length),3);passed++;
  await open(page);await page.keyboard.press("Escape");await fixture(page,"mode","deferred");await page.locator("#open-entity").click();
  await page.waitForFunction(()=>window.__ENTITY_INFO_TEST__.pending.length===1);
  await page.locator(".entity-info-state").waitFor();
  assert.equal(await tab(page,"overview").count(),0,"loading leaves stale metadata visible");
  await screenshot(page,"loading-dark-pt-BR");
  await fixture(page,"scope","OtherDatabase");await page.waitForFunction(()=>window.__ENTITY_INFO_TEST__.pending.length===2);
  await fixture(page,"resolve",1,"postgresql");await tab(page,"overview").waitFor();
  await fixture(page,"resolve",0,"sqlserver");await turn(page);
  assert.equal(digits(await page.locator("[data-entity-metric=rows]").innerText()),"0","stale metadata replaced the new scope");
  assert.equal(await page.evaluate(()=>window.__ENTITY_INFO_TEST__.calls.at(-1).params.database),"OtherDatabase");passed++;
  console.log("PASS compact/partial/routine/large values/escaped metadata/error retry/stale-scope scenarios");
}

try{
  await server.listen();
  if(output)await mkdir(output,{recursive:true});
  browser=await chromium.launch({headless:true});
  const page=await browser.newPage({reducedMotion:"reduce"});page.on("pageerror",error=>errors.push(error.message));
  await mainScenarios(page);await edgeScenarios(page);assert.deepEqual(errors,[],"browser errors");
  console.log(`${passed} entity dashboard scenarios passed${output?`; screenshots: ${output}`:""}.`);
}finally{await browser?.close();await server.close();}
