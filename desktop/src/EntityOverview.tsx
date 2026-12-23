import {featureTranslate as t} from "./featureTranslations";
import {translateCount,useLocale} from "./i18n";
import {formatEntityCount,formatEntitySize,type EntityMetadata,type EntityTypeFamily} from "./entityDetails";

const families: Array<{key:EntityTypeFamily;label:string}> = [
  {key:"text",label:"Texto"},{key:"number",label:"Números"},{key:"date",label:"Datas e horários"},
  {key:"boolean",label:"Booleanos"},{key:"binary",label:"Binários"},{key:"other",label:"Outros"},
];

export function EntityOverview({entity}:{entity:EntityMetadata}) {
  const locale=useLocale(),primary=entity.keys.filter(key=>key.kind==="primary"),foreign=entity.keys.filter(key=>key.kind==="foreign");
  const counts=families.map(family=>({...family,count:entity.columns.filter(column=>column.family===family.key).length})).filter(family=>family.count);
  const required=entity.columns.filter(column=>column.nullable===false).length,optional=entity.columns.filter(column=>column.nullable===true).length;
  const metrics=[
    {id:"rows",label:"Linhas",value:formatEntityCount(entity.rowCount,locale),note:entity.rowCount===null?"Não informado":entity.estimated===true?"Estimativa do banco":entity.estimated===false?"Informado pelo banco":"Metadados do banco",source:entity.rowSource},
    {id:"size",label:"Tamanho",value:entity.sizeBytes!==null?formatEntitySize(entity.sizeBytes,locale):entity.sizePretty??"—",note:entity.sizeBytes===null&&!entity.sizePretty?"Não informado":entity.sizeScope==="table_data"?"Dados da tabela":entity.sizeScope==="table_and_indexes"?"Tabela e índices":"Informado pelo banco",source:entity.sizeSource},
    {id:"columns",label:entity.partial?"Campos retornados":"Colunas",value:formatEntityCount(entity.columnsKnown?entity.columns.length:null,locale),note:entity.partial?"Metadados parciais":entity.columnsKnown?"Estrutura da entidade":"Não informado"},
    {id:"indexes",label:"Índices",value:entity.indexesKnown?formatEntityCount(entity.indexes.length,locale):"—",note:entity.indexesKnown?"Definições do banco":"Indisponível"},
    {id:"primary",label:"Chave primária",value:entity.primaryKnown?formatEntityCount(primary.length,locale):"—",note:primary.length?translateCount(primary[0].columns.length,"{count} coluna","{count} colunas"):entity.primaryKnown?"Não definida":"Indisponível"},
    {id:"foreign",label:"Chaves estrangeiras",value:entity.foreignKnown?formatEntityCount(foreign.length,locale):"—",note:entity.foreignKnown?"Relacionamentos de saída":"Indisponível"},
  ];
  return <div className="entity-overview" data-entity-view="overview">
    <div className="entity-metrics">{metrics.map(metric=><section key={metric.id} className="entity-metric" data-entity-metric={metric.id} title={metric.source??undefined}>
      <h4>{t(metric.label)}</h4><strong>{metric.value}</strong><span>{t(metric.note)}</span>
    </section>)}</div>
    <div className="entity-overview-sections">
      <section className="entity-summary-section"><h4>{t("Tipos de dados")}</h4>
        {counts.length?<div className="entity-type-distribution">{counts.map(family=><div className="entity-type-row" key={family.key}>
          <span>{t(family.label)}</span><div className="entity-type-track" aria-hidden="true"><span data-family={family.key} style={{width:`${family.count/entity.columns.length*100}%`}}/></div>
          <strong>{formatEntityCount(family.count,locale)}</strong>
        </div>)}</div>:<p className="entity-empty">{t("Não há metadados de colunas disponíveis para este objeto.")}</p>}
      </section>
      <section className="entity-summary-section"><h4>{t("Estrutura")}</h4><dl className="entity-structure-list">
        <div><dt>{t("Obrigatórias")}</dt><dd>{formatEntityCount(entity.columnsKnown?required:null,locale)}</dd></div>
        <div><dt>{t("Aceitam nulo")}</dt><dd>{formatEntityCount(entity.columnsKnown?optional:null,locale)}</dd></div>
        <div><dt>{t("Nulabilidade não informada")}</dt><dd>{formatEntityCount(entity.columnsKnown?entity.columns.length-required-optional:null,locale)}</dd></div>
        <div><dt>{t("Identidades informadas")}</dt><dd>{formatEntityCount(entity.columnsKnown?entity.columns.filter(column=>column.identity).length:null,locale)}</dd></div>
      </dl></section>
    </div>
    {(primary.length>0||foreign.length>0)&&<section className="entity-summary-section entity-key-summary"><h4>{t("Relacionamentos")}</h4>
      {primary.map((key,index)=><div key={`primary-${index}`}><span className="entity-key-badge">PK</span><strong>{key.name||t("Chave primária")}</strong><span className="entity-code">{key.columns.join(", ")}</span></div>)}
      {foreign.map((key,index)=><div key={`foreign-${index}`}><span className="entity-key-badge">FK</span><strong>{key.name||t("Chave estrangeira")}</strong><span className="entity-code">{key.columns.join(", ")}<span className="entity-reference-arrow" aria-hidden="true">→</span>{key.target}{key.targetColumns.length?` (${key.targetColumns.join(", ")})`:""}</span></div>)}
    </section>}
    {entity.comment&&<section className="entity-summary-section"><h4>{t("Comentário")}</h4><p className="entity-comment">{entity.comment}</p></section>}
  </div>;
}
