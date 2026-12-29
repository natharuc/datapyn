import assert from "node:assert/strict";
import {dirname,resolve} from "node:path";
import {fileURLToPath} from "node:url";
import {createServer} from "vite";
import {chromium} from "playwright";

const root=resolve(dirname(fileURLToPath(import.meta.url)),".."),route="/__title_bar_test";
const server=await createServer({root,cacheDir:"node_modules/.vite-title-bar-tests",plugins:[{name:"title-bar-fixture",configureServer(server){server.middlewares.use(route,async(_request,response)=>{
  response.setHeader("Content-Type","text/html");response.end(await server.transformIndexHtml(route,'<!doctype html><html><body><div id="root"></div><script type="module" src="/tests/closed-tabs.fixture.tsx"></script></body></html>'));
});}}],server:{host:"127.0.0.1",port:0,watch:null,hmr:false}});
let browser;
await server.listen();
try{
  // Only Windows has this title bar. WebView2 runs the engine of Edge, where app-region is inherited; in the Chromium of Playwright it is not yet.
  browser=await chromium.launch({headless:true,channel:process.platform==="win32"?"msedge":undefined});
  const page=await browser.newPage({viewport:{width:1440,height:940}}),errors=[];
  page.setDefaultTimeout(8000);page.on("pageerror",error=>errors.push(error.message));
  await page.addInitScript(()=>{window.__DATAPYN_TITLE_BAR__=true;});
  await page.goto(`http://127.0.0.1:${server.httpServer.address().port}${route}`);
  await page.waitForFunction(()=>window.__CLOSED_TABS_TEST__?.snapshot().runtimeStatus==="ready");
  await page.locator(".new-session:not([disabled])").waitFor();await page.locator(".monaco-editor .view-lines").first().waitFor();
  await page.evaluate(()=>{document.documentElement.dataset.titleBar="own";});
  // Every box that WebView2 joins into the draggable area, in the order in which it does so.
  const boxes=()=>page.evaluate(()=>[...document.querySelectorAll("body,body *")].flatMap(element=>[null,"::before","::after"].flatMap(part=>{
    const style=getComputedStyle(element,part),region=style.getPropertyValue("app-region"),{left,top,width,height}=element.getBoundingClientRect();
    if(region==="none"||!element.getClientRects().length||part&&(style.content==="none"||style.position!=="absolute"))return [];
    const [x,y,w,h]=part?[left+parseFloat(style.left),top+parseFloat(style.top),parseFloat(style.width),parseFloat(style.height)]:[left,top,width,height];
    return [{name:`${element.getAttribute("class")??element.tagName}${part??""}`,region,box:[x,y,x+w,y+h].map(Math.round)}];
  })));
  const drags=async(x,y)=>(await boxes()).reduce((result,{region,box:[left,top,right,bottom]})=>x>=left&&x<right&&y>=top&&y<bottom?region==="drag":result,false);
  const still=async(label,move)=>{const before=await boxes();await move();await frames(2);assert.deepEqual(await boxes(),before,`${label}: the draggable area must stay as it was`);};
  const frames=count=>page.evaluate(count=>new Promise(done=>{const next=()=>count--?requestAnimationFrame(next):done();next();}),count);
  const middle=async selector=>{const {x,y,width,height}=await page.locator(selector).first().boundingBox();return [x+width/2,y+height/2];};

  // The icon spins in the tab for as long as a query runs.
  await page.evaluate(()=>window.__CLOSED_TABS_TEST__.busy(true));
  const icon=page.locator(".session-tab .spin"),angle=()=>icon.evaluate(icon=>getComputedStyle(icon).transform);await icon.waitFor();
  await still("running query",async()=>{const first=await angle();await frames(12);assert.notEqual(await angle(),first,"the icon must be spinning");});
  await page.evaluate(()=>window.__CLOSED_TABS_TEST__.busy(false));

  // Only the empty parts of the header drag the window.
  const {width}=page.viewportSize(),[,top]=await middle(".app-menu"),[,row]=await middle(".session-tab"),plus=await page.locator(".new-session").boundingBox();
  for(const [x,y] of [await middle(".brand"),[700,top],[plus.x+plus.width+30,row],[width-40,row]])assert.equal(await drags(x,y),true,`${x},${y} must drag the window`);
  for(const target of [".app-menu button",".app-notifications",".session-tab > button[role=tab]",".session-tab > .icon-button",".new-session"])assert.equal(await drags(...await middle(target)),false,`${target} must take the click`);

  // The logo of the header is taller than it and ends over the buttons of the panels.
  const logo=await page.locator(".window-top").evaluate(header=>{const {left,top,width,height}=getComputedStyle(header,"::before");return {x:parseFloat(left)+parseFloat(width)/2,below:header.getBoundingClientRect().bottom,end:parseFloat(top)+parseFloat(height)};});
  assert.ok(logo.end>logo.below+10,"the logo must end below the header");
  assert.equal(await drags(logo.x,logo.below+5),false,"the buttons below the header must take the click");

  // A list scrolls inside a dialog, and the tabs scroll when they no longer fit.
  await page.locator(".app-menu button").nth(3).click();const dialog=page.locator(".modal").first();await dialog.waitFor();
  await still("dialog",async()=>assert.ok(await dialog.evaluate(dialog=>[dialog,...dialog.querySelectorAll("*")].some(list=>{list.scrollTop+=60;return list.scrollTop>0;})),"the dialog must scroll"));
  await page.keyboard.press("Escape");await dialog.waitFor({state:"detached"});
  for(let tab=0;tab<14;tab++)await page.locator(".new-session").click();
  await page.waitForFunction(()=>document.querySelectorAll(".session-tab").length===15);
  const tabs=page.locator(".session-bar");await tabs.evaluate(tabs=>{tabs.scrollLeft=0;});await frames(2);
  await still("tabs",async()=>assert.ok(await tabs.evaluate(tabs=>{tabs.scrollLeft=120;return tabs.scrollLeft>0;}),"the tabs must scroll"));
  assert.equal(await drags(width-40,row),false,"a row full of tabs must take the click");assert.equal(await drags(700,top),true,"the header must still drag the window");
  assert.deepEqual(errors,[]);
  console.log("PASS title bar: the draggable area stays still while a query runs and while a dialog and the tabs scroll, and only the empty parts of the header drag the window");
}finally{await browser?.close();await server.close();}
