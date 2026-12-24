import assert from "node:assert/strict";
import {dirname,resolve} from "node:path";
import {fileURLToPath} from "node:url";
import {createServer} from "vite";
import {chromium} from "playwright";

const root=resolve(dirname(fileURLToPath(import.meta.url)),".."),route="/__results_test",shots=process.env.DATAPYN_TEST_SHOTS;
const server=await createServer({root,cacheDir:"node_modules/.vite-results-tests",plugins:[{name:"results-fixture",configureServer(server){server.middlewares.use(route,async(_request,response)=>{
  response.setHeader("Content-Type","text/html");response.end(await server.transformIndexHtml(route,'<!doctype html><html><body><div id="root"></div><script type="module" src="/tests/results.fixture.tsx"></script></body></html>'));
});}}],server:{host:"127.0.0.1",port:0,watch:null,hmr:false}});
let browser;
await server.listen();
try{
  browser=await chromium.launch({headless:true});
  const context=await browser.newContext({viewport:{width:1100,height:700}}),errors=[];
  const address=`http://127.0.0.1:${server.httpServer.address().port}${route}`;
  const open=async(query="")=>{
    const page=await context.newPage();page.setDefaultTimeout(8000);page.on("pageerror",error=>errors.push(error.message));
    await page.goto(`${address}?${query}`);await page.waitForFunction(()=>window.__RESULTS_TEST__?.calls.some(call=>call.method==="result.page"));
    await page.locator(".result-grid-panel canvas").first().waitFor();return page;
  };
  await (await open()).close();

  // The pointer turns into a resize arrow over the edge of a column, which is how the test finds it.
  const header=async page=>{const box=await page.locator(".result-grid-panel canvas").first().boundingBox();return {left:box.x,y:box.y+16};};
  const edge=async(page,from)=>{
    const {left,y}=await header(page),found=[];
    for(let x=left+from;x<left+from+560;x+=2){
      await page.mouse.move(x,y);
      if(await page.evaluate(()=>[...document.querySelectorAll(".result-grid-panel canvas,.result-grid-panel div")].some(element=>element.style.cursor==="col-resize")))found.push(x);
      else if(found.length)break;
    }
    assert.ok(found.length,"column edge");return Math.round((found[0]+found.at(-1))/2);
  };
  const menu=page=>page.locator(".column-header-popup"),sorts=page=>page.evaluate(()=>window.__RESULTS_TEST__.calls.filter(call=>call.method==="result.page"&&call.params.sort).length);
  const gestures={"narrow slowly":[-3,-6,-9,-12,-15],"narrow fast":[-60],"narrow past the minimum":[-60,-120,-160],"narrow and come back":[-60,-20],"widen fast":[60],"widen past the maximum":[200,420]};
  const start=40;
  await Promise.all(Object.entries(gestures).map(async([name,moves])=>{
    const page=await open(),{left,y}=await header(page),before=await edge(page,start);
    await page.mouse.move(before-1,y);await page.mouse.move(before,y);await page.mouse.down();
    for(const move of moves)await page.mouse.move(before+move,y);
    await page.mouse.up();await page.waitForTimeout(150);
    assert.equal(await menu(page).count(),0,`${name}: the column menu must stay closed`);
    assert.equal(await sorts(page),0,`${name}: the rows must keep their order`);
    await page.mouse.move(left+10,y+80);const after=await edge(page,start);
    assert.ok(Math.sign(after-before)===Math.sign(moves.at(-1)),`${name}: the column must change its width`);
    // The next real click on the menu of the same column opens it.
    await page.mouse.move(after-16,y);await page.mouse.click(after-16,y);await menu(page).waitFor();
    await page.keyboard.press("Escape");await menu(page).waitFor({state:"detached"});
    // The sort target next to the menu only exists in a wide enough column.
    if(after-before>-90){await page.mouse.click(after-42,y);await page.waitForFunction(()=>window.__RESULTS_TEST__.calls.some(call=>call.method==="result.page"&&call.params.sort));}
    await page.close();
  }));
  console.log(`PASS grid: ${Object.keys(gestures).length} ways to resize a column keep the menu closed, and the menu and the sort still answer a click`);

  const sizes=[["pt-BR",720,12],["pt-BR",420,12],["pt-BR",300,12],["pt-BR",240,12],["pt-BR",420,24],["en-US",720,12],["en-US",360,12],["en-US",240,12],["en-US",360,18]];
  await Promise.all(sizes.map(async([locale,width,size])=>{
    const page=await open(`locale=${locale}&width=${width}&size=${size}`),label=`${locale} ${width}px, letters ${size}`;
    await page.locator("#summary input[type=checkbox]").check();await page.locator(".summary-source").waitFor();
    const measure=await page.evaluate(()=>{
      const box=element=>element.getBoundingClientRect(),header=document.querySelector(".summary-panel>header"),panel=box(document.querySelector("#summary"));
      const parts=[header.querySelector("span"),...header.querySelectorAll("label,select,button")].map(box),name=box(document.querySelector(".summary-source strong"));
      return {space:name.top-Math.max(...parts.map(part=>part.bottom)),outside:parts.some(part=>part.right>panel.right+.5||part.left<panel.left),
        overlap:parts.some((one,index)=>parts.slice(index+1).some(other=>one.left<other.right-.5&&other.left<one.right-.5&&one.top<other.bottom-.5&&other.top<one.bottom-.5))};
    });
    if(shots)await page.locator("#summary").screenshot({path:`${shots}/summary-${locale}-${width}-${size}.png`});
    assert.ok(measure.space>=14,`${label}: the result name needs space from the controls above it, found ${measure.space.toFixed(1)}px`);
    assert.deepEqual([measure.outside,measure.overlap],[false,false],`${label}: the controls must stay inside the panel and apart`);
    await page.close();
  }));
  console.log(`PASS summary: the result name keeps its space from the controls in ${sizes.length} sizes`);
  assert.deepEqual(errors,[]);
}finally{await browser?.close();await server.close();}
