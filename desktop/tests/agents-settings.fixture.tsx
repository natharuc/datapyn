import React from "react";
import {createRoot} from "react-dom/client";
import {SettingsDialog} from "../src/SettingsDialog";
import {DEFAULT_PREFERENCES} from "../src/preferences";
import {DEFAULT_SHORTCUTS} from "../src/shortcuts";
import {runtime} from "../src/runtime";
import {setLocale} from "../src/i18n";
import "../src/styles.css";

const parameters=new URLSearchParams(location.search),locale=parameters.get("locale")==="en-US"?"en-US":"pt-BR",fail=parameters.get("fail");
setLocale(locale);
document.documentElement.dataset.theme=parameters.get("theme")??"dark";
document.documentElement.style.fontSize=`${parameters.get("size")??12}px`;
const connection=(id:string,name:string,db_type:string,group_id:string|null=null)=>({id,name,group_id,color:"",favorite:false,order:0,has_password:true,config:{db_type,host:"db.example.com",port:0,database:"demo",username:"demo"}});
const catalog={version:1,groups:[{id:"g1",name:"Loja",parent_id:null,color:"",order:0},{id:"g2",name:"Filial",parent_id:"g1",color:"",order:0}],
  connections:[connection("c1","Vendas","postgresql","g1"),connection("c2","Estoque","sqlserver","g1"),connection("c3","Caixa","mysql","g2"),connection("c4","Rascunho","sqlite")]};
const calls:Array<{method:string;params:Record<string,unknown>}>=[];
let access={enabled:false,connections:[] as string[],max_rows:5_000_000,timeout_seconds:600,limits:{max_rows:{min:1,max:5_000_000},timeout_seconds:{min:1,max:86_400}},
  command:parameters.has("no-command")?null:{program:"C:\\Users\\demo\\AppData\\Local\\DataPyn Tauri\\bin\\datapyn.exe",arguments:[] as string[],in_terminal:false,folder:""}};
let entries=parameters.has("quiet")?[]:[
  {id:4,at:"2026-12-23T18:42:10+00:00",channel:"mcp",client:"Claude Code",action:"query",connection:"Vendas",sql:"SELECT cidade, sum(total) AS total\nFROM pedidos\nGROUP BY cidade\nORDER BY total DESC",row_count:100,truncated:true,duration_ms:412,error:null},
  {id:3,at:"2026-12-23T18:41:02+00:00",channel:"mcp",client:"Claude Code",action:"execute",connection:"Vendas",sql:"DELETE FROM pedidos WHERE total = 0",row_count:3,truncated:false,duration_ms:18,error:null},
  {id:2,at:"2026-12-23T18:40:55+00:00",channel:"mcp",client:"Claude Code",action:"query",connection:"Vendas",sql:"DELETE FROM pedidos",row_count:null,truncated:false,duration_ms:0,error:"Only reading is allowed"},
  {id:1,at:"2026-12-23T18:40:00+00:00",channel:"cli",client:"",action:"tables",connection:"Loja/Filial/Caixa",sql:"",row_count:1,truncated:false,duration_ms:35,error:null}];
runtime.request=async<T,>(method:string,params:Record<string,unknown>={}):Promise<T>=>{
  calls.push({method,params});
  await new Promise(resolve=>setTimeout(resolve,Number(parameters.get("delay")??0)));
  const answer=(value:unknown)=>structuredClone(value) as T;
  switch(method){
    case "connections.list":return answer(catalog);
    case "agents.settings.get":if(fail==="load")throw new Error("Agent settings unavailable");return answer(access);
    case "agents.settings.set":{
      if(fail==="save")throw new Error("Agent settings not saved");
      const {locale:_,...changes}=params;access={...access,...changes};return answer(access);
    }
    case "agents.command.install":case "agents.command.remove":
      if(fail==="command")throw new Error("O PATH do Windows tem um formato inesperado e não foi alterado.");
      access={...access,command:{...access.command!,in_terminal:method.endsWith("install")}};return answer({command:access.command});
    case "agents.activity.clear":entries=[];return answer({entries});
    case "agents.activity.list":return answer({entries});
  }
  throw new Error(`Unexpected fixture RPC: ${method}`);
};
(window as unknown as {__AGENTS_TEST__:unknown}).__AGENTS_TEST__={calls,access:()=>access};
createRoot(document.getElementById("root")!).render(<SettingsDialog initialTab="mcp" preferences={DEFAULT_PREFERENCES} shortcuts={DEFAULT_SHORTCUTS} onSave={()=>{throw new Error("Unrelated preferences must not be saved");}} onClose={()=>{}}/>);
