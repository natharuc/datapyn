import {useState} from "react";
import {Search} from "lucide-react";
import {featureTranslate as t} from "./featureTranslations";
import {translateCount} from "./i18n";
import type {EntityColumn,EntityKey,EntityMetadata} from "./entityDetails";

const size=(count:number,one:string,many:string)=>translateCount(count,one,many,{count});

export function EntityColumnLimit({column}:{column:EntityColumn}) {
  if(column.length!==null)return <>{column.length<0?"MAX":column.lengthUnit==="bytes"?size(column.length,"{count} byte","{count} bytes"):size(column.length,"{count} caractere","{count} caracteres")}</>;
  if(column.precision!==null&&column.precisionRadix===2)return <>{size(column.precision,"{count} bit","{count} bits")}</>;
  if(column.precision!==null&&(column.precisionRadix===10||/^(?:decimal|numeric|number|smallint|tinyint|bigint|int|integer)\b/i.test(column.type)))return <><span>{size(column.precision,"{count} dígito","{count} dígitos")}</span>{column.scale!==null&&<small>{size(column.scale,"{count} decimal","{count} decimais")}</small>}</>;
  if(column.datetimePrecision!==null)return <>{size(column.datetimePrecision,"{count} dígito de fração de segundo","{count} dígitos de fração de segundo")}</>;
  return <span className="entity-unknown" title={t("Não informado")}>—</span>;
}
function Empty({text="Nenhum item retornado pelo banco."}:{text?:string}) {return <p className="entity-empty">{t(text)}</p>;}
function Availability({known}:{known:boolean}) {return known?null:<p className="entity-note">{t("O driver não informou estes metadados.")}</p>;}

export function EntityColumns({entity}:{entity:EntityMetadata}) {
  const [filter,setFilter]=useState("");
  const normalized=filter.trim().toLocaleLowerCase(),columns=entity.columns.filter(column=>`${column.name} ${column.type} ${column.comment??""}`.toLocaleLowerCase().includes(normalized));
  return <div className="entity-table-section" data-entity-view="columns">
    <div className="entity-table-toolbar"><label className="entity-search"><Search size={14} aria-hidden="true"/><input type="search" value={filter} onChange={event=>setFilter(event.target.value)} aria-label={t("Filtrar colunas…")} placeholder={t("Filtrar colunas…")}/></label><span>{entity.columnsKnown?translateCount(entity.columns.length,"{visible} de {count} coluna","{visible} de {count} colunas",{visible:columns.length}):t("Não informado")}</span></div>
    <div className="entity-table-scroll">{columns.length?<table className="entity-metadata-table entity-columns-table"><thead><tr><th className="entity-position">#</th><th>{t("Coluna")}</th><th>{t("Tipo")}</th><th>{t("Limite")}</th><th>{t("Aceita nulo")}</th><th>{t("Valor padrão")}</th></tr></thead><tbody>{columns.map((column,index)=><tr key={`${column.name}-${index}`}>
      <td className="entity-position">{column.position}</td><td><div className="entity-column-name"><strong className="entity-code">{column.name}</strong>{column.primary&&<span className="entity-key-badge" title={t("Chave primária")}>PK</span>}{column.foreign&&<span className="entity-key-badge" title={t("Chave estrangeira")}>FK</span>}</div>{column.comment&&<small className="entity-column-comment">{column.comment}</small>}{(column.identity||column.computed||column.inferred)&&<small>{[column.identity?t("Identidade"):"",column.computed?t("Calculada"):"",column.inferred?t("Inferida"):""].filter(Boolean).join(" · ")}</small>}</td>
      <td className="entity-code">{column.type||<span className="entity-unknown">{t("Não informado")}</span>}</td><td className="entity-column-limit"><EntityColumnLimit column={column}/></td><td>{column.nullable===null?<span className="entity-unknown">{t("Não informado")}</span>:t(column.nullable?"Sim":"Não")}</td><td className="entity-code entity-column-default">{column.defaultValue??<span className="entity-unknown">—</span>}</td>
    </tr>)}</tbody></table>:<Empty text={filter?"Nenhuma coluna corresponde à busca.":"Não há metadados de colunas disponíveis para este objeto."}/>}</div>
  </div>;
}

export function EntityIndexes({entity}:{entity:EntityMetadata}) {
  return <div className="entity-table-section" data-entity-view="indexes"><Availability known={entity.indexesKnown}/><div className="entity-table-scroll">{entity.indexes.length?<table className="entity-metadata-table"><thead><tr><th>{t("Índice")}</th><th>{t("Tipo")}</th><th>{t("Colunas")}</th><th>{t("Único")}</th><th>{t("Filtro")}</th></tr></thead><tbody>{entity.indexes.map((index,position)=><tr key={`${index.name}-${position}`}>
    <td className="entity-code">{index.name||"—"}{index.primary&&<span className="entity-key-badge" title={t("Chave primária")}>PK</span>}</td><td>{index.type||"—"}</td><td className="entity-code">{index.columns.join(", ")||"—"}{index.included.length>0&&<small>{t("Incluídas")}: {index.included.join(", ")}</small>}</td><td>{index.unique===null?t("Não informado"):t(index.unique?"Sim":"Não")}</td><td className="entity-code">{index.predicate||"—"}</td>
    </tr>)}</tbody></table>:entity.indexesKnown?<Empty text="Nenhum índice definido."/>:null}</div></div>;
}

const keyLabels:Record<EntityKey["kind"],string>={primary:"Chave primária",foreign:"Chave estrangeira",unique:"Unicidade",check:"Validação"};
export function EntityKeys({entity}:{entity:EntityMetadata}) {
  const complete=entity.primaryKnown&&entity.foreignKnown&&entity.uniqueKnown&&entity.checksKnown;
  return <div className="entity-table-section" data-entity-view="keys">{!complete&&<p className="entity-note">{t("Alguns tipos de chave não estão disponíveis neste driver.")}</p>}<div className="entity-table-scroll">{entity.keys.length?<table className="entity-metadata-table"><thead><tr><th>{t("Chave / restrição")}</th><th>{t("Tipo")}</th><th>{t("Colunas")}</th><th>{t("Referência / regra")}</th></tr></thead><tbody>{entity.keys.map((key,index)=><tr key={`${key.kind}-${key.name}-${index}`}>
    <td className="entity-code">{key.name||t(keyLabels[key.kind])}</td><td><span className={`entity-constraint-kind entity-constraint-${key.kind}`}>{t(keyLabels[key.kind])}</span></td><td className="entity-code">{key.columns.join(", ")||"—"}</td><td className="entity-code">{key.kind==="foreign"?<>{key.target||"—"}{key.targetColumns.length>0&&<small>({key.targetColumns.join(", ")})</small>}{(key.onDelete||key.onUpdate)&&<small>{[key.onDelete?`${t("Ao excluir")}: ${key.onDelete}`:"",key.onUpdate?`${t("Ao atualizar")}: ${key.onUpdate}`:""].filter(Boolean).join(" · ")}</small>}</>:key.expression||"—"}</td>
    </tr>)}</tbody></table>:<Empty text={complete?"Nenhuma chave ou restrição definida.":"O driver não informou chaves ou restrições."}/>}</div></div>;
}

export function EntityParameters({entity}:{entity:EntityMetadata}) {
  return <div className="entity-table-section" data-entity-view="parameters"><div className="entity-table-scroll">{entity.parameters.length?<table className="entity-metadata-table"><thead><tr><th>{t("Parâmetro")}</th><th>{t("Tipo")}</th><th>{t("Limite")}</th><th>{t("Direção")}</th><th>{t("Valor padrão")}</th></tr></thead><tbody>{entity.parameters.map((parameter,index)=><tr key={`${parameter.name}-${index}`}><td className="entity-code">{parameter.name}</td><td className="entity-code">{parameter.type||"—"}</td><td className="entity-column-limit"><EntityColumnLimit column={parameter}/></td><td>{String(entity.rawParameters[index]?.direction??entity.rawParameters[index]?.mode??"—")}</td><td className="entity-code">{parameter.defaultValue??"—"}</td></tr>)}</tbody></table>:<Empty text="Nenhum parâmetro informado."/>}</div></div>;
}
