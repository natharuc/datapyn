import {useState} from "react";
import {Check,Copy} from "lucide-react";
import {featureTranslate as t} from "./featureTranslations";
import type {EntityMetadata} from "./entityDetails";

export function EntityDefinition({entity}:{entity:EntityMetadata}) {
  const [status,setStatus]=useState<""|"copied"|"error">("");
  const copy=async()=>{
    try {await navigator.clipboard.writeText(entity.definition);setStatus("copied");}
    catch {setStatus("error");}
  };
  if(!entity.definition)return <p className="entity-empty" data-entity-view="definition">{t("O driver não disponibilizou a definição deste objeto.")}</p>;
  return <div className="entity-definition" data-entity-view="definition">
    <div className="entity-table-toolbar"><span>{t(entity.generatedDefinition?"Definição reconstruída a partir dos metadados":"Definição fornecida pelo banco")}</span><button type="button" className="secondary" onClick={()=>void copy()}>{status==="copied"?<Check size={14}/>:<Copy size={14}/>} {t(status==="copied"?"Copiado":"Copiar SQL")}</button></div>
    <pre className="entity-definition-code" tabIndex={0}>{entity.definition}</pre>
    {status==="error"&&<p className="entity-copy-status error-text" role="status">{t("Não foi possível copiar. Selecione o texto para copiar manualmente.")}</p>}
  </div>;
}
