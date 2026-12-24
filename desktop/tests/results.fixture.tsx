import React,{useState} from "react";
import {createRoot} from "react-dom/client";
import {ResultGrid} from "../src/ResultGrid";
import {SummaryPanel} from "../src/SummaryPanel";
import type {DataView} from "../src/dataTypes";
import {runtime,type ResultRef} from "../src/runtime";
import {setLocale} from "../src/i18n";
import "../src/styles.css";

// The real grid and summary with made-up rows. No Tauri window, backend process or database is used.
const parameters=new URLSearchParams(location.search),locale=parameters.get("locale")==="en-US"?"en-US":"pt-BR";
setLocale(locale);
document.documentElement.dataset.theme=parameters.get("theme")??"dark";
document.documentElement.style.fontSize=`${parameters.get("size")??12}px`;
const calls:Array<{method:string;params:Record<string,unknown>}>=[];
const result:ResultRef={result_id:"demo",variable_name:parameters.get("name")??"df_pedidos",row_count:40,columns:[
  {name:"pedido",dtype:"int64"},{name:"cidade",dtype:"object"},{name:"situacao",dtype:"object"},{name:"total",dtype:"float64"}]};
const rows=Array.from({length:result.row_count},(_,index)=>[1000+index,["Recife","Curitiba","Belém"][index%3],["pago","enviado"][index%2],(index*37%100)*1.5]);
runtime.request=async<T,>(method:string,params:Record<string,unknown>={}):Promise<T>=>{
  calls.push({method,params});
  if(method==="result.page"){const offset=Number(params.offset),limit=Number(params.limit);return {columns:[],rows:rows.slice(offset,offset+limit),total_rows:rows.length,offset,column_offset:0,total_columns:4} as T;}
  if(method==="result.column_values")return {values:[],kind:"text",sampled:false,scanned_rows:rows.length,total_rows:rows.length} as T;
  if(method==="result.summary")return {row_count:rows.length,column_count:1,cell_count:rows.length,columns_truncated:false,aggregates:{count_numeric:40,sum:2955,mean:73.875,min:0,max:148.5,median:75,std:43.4},
    columns:[{name:"total",dtype:"float64",count:40,null_count:0,distinct:40,min:0,max:148.5,sum:2955,mean:73.875,median:75,std:43.4}]} as T;
  throw new Error(`Unexpected fixture RPC: ${method}`);
};
function Results(){
  const [view,setView]=useState<DataView>();
  return <><div style={{display:"flex",height:300}}><ResultGrid sessionId="demo" result={result} transport={runtime} onMessage={()=>{}} copySignal={0} onViewChange={setView} theme="dark"/></div>
    <div id="summary" style={{width:Number(parameters.get("width")??720),height:320,background:"var(--panel)"}}><SummaryPanel sessionId="demo" result={result} view={view} active onMessage={()=>{}}/></div></>;
}
(window as unknown as {__RESULTS_TEST__:unknown}).__RESULTS_TEST__={calls};
createRoot(document.getElementById("root")!).render(<Results/>);
