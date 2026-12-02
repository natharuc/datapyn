import {useId,useMemo,useRef,useState,type KeyboardEvent} from "react";
import {DatabaseIcon} from "./DatabaseIcon";
import type {ExplorerDetails} from "./explorer";
import {entityMetadata} from "./entityDetails";
import {featureTranslate as t} from "./featureTranslations";
import {useLocale} from "./i18n";
import {EntityOverview} from "./EntityOverview";
import {EntityColumns,EntityIndexes,EntityKeys,EntityParameters} from "./EntityMetadataTables";
import {EntityDefinition} from "./EntityDefinition";
import "./EntityDetailsPanel.css";

const kindLabels:Record<string,string>={table:"Tabela",base_table:"Tabela",view:"Visualização",procedure:"Procedimento",function:"Função",trigger:"Gatilho",collection:"Coleção",container:"Contêiner",index:"Índice"};
type Tab="overview"|"columns"|"indexes"|"keys"|"definition"|"parameters";

export function EntityDetailsPanel({details,identifier}:{details:ExplorerDetails;identifier:string}) {
  useLocale();
  const entity=useMemo(()=>entityMetadata(details,identifier),[details,identifier]);
  const [active,setActive]=useState<Tab>("overview"),prefix=useId(),refs=useRef<Array<HTMLButtonElement|null>>([]);
  const tabs:Array<{id:Tab;label:string;count?:number}>=[{id:"overview",label:"Visão geral"},{id:"columns",label:"Colunas",count:entity.columnsKnown?entity.columns.length:undefined},{id:"indexes",label:"Índices",count:entity.indexesKnown?entity.indexes.length:undefined},{id:"keys",label:"Chaves"}];
  if(entity.parameters.length||/procedure|function|trigger/i.test(entity.kind))tabs.push({id:"parameters",label:"Parâmetros"});
  tabs.push({id:"definition",label:"Definição"});
  const visible=tabs.some(tab=>tab.id===active)?active:"overview";
  const selectByKey=(event:KeyboardEvent<HTMLButtonElement>,index:number)=>{
    const next=event.key==="ArrowRight"?(index+1)%tabs.length:event.key==="ArrowLeft"?(index-1+tabs.length)%tabs.length:event.key==="Home"?0:event.key==="End"?tabs.length-1:-1;
    if(next<0)return;
    event.preventDefault();event.stopPropagation();setActive(tabs[next].id);refs.current[next]?.focus();
  };
  const context=[entity.catalog||entity.database,entity.schema].filter(Boolean).join(" / ");
  return <div className="entity-dashboard">
    <header className="entity-identity"><DatabaseIcon dbType={entity.dbType} size={24}/><div className="entity-identity-name"><h3 title={entity.qualifiedName}>{entity.name}</h3><code>{context||entity.qualifiedName}</code></div><div className="entity-identity-badges"><span>{t(kindLabels[entity.kind.toLowerCase().replaceAll(" ","_")]??entity.kind)}</span>{entity.partial&&<span>{t("Metadados parciais")}</span>}</div></header>
    <div className="entity-tabs" role="tablist" aria-label={t("Informações da entidade")}>{tabs.map((tab,index)=><button type="button" role="tab" key={tab.id} ref={element=>{refs.current[index]=element;}} id={`${prefix}-${tab.id}`} data-entity-tab={tab.id} aria-selected={visible===tab.id} aria-controls={`${prefix}-panel`} tabIndex={visible===tab.id?0:-1} onClick={()=>setActive(tab.id)} onKeyDown={event=>selectByKey(event,index)}>{t(tab.label)}{tab.count!==undefined&&<span>{tab.count}</span>}</button>)}</div>
    <div className="entity-tab-panel" id={`${prefix}-panel`} role="tabpanel" aria-labelledby={`${prefix}-${visible}`} tabIndex={0}>
      {visible==="overview"&&<EntityOverview entity={entity}/>}{visible==="columns"&&<EntityColumns entity={entity}/>}{visible==="indexes"&&<EntityIndexes entity={entity}/>}{visible==="keys"&&<EntityKeys entity={entity}/>}{visible==="parameters"&&<EntityParameters entity={entity}/>}{visible==="definition"&&<EntityDefinition entity={entity}/>}
    </div>
  </div>;
}
