import React, {useState} from "react";
import {createRoot} from "react-dom/client";
import {EntityInfoDialog} from "./EntityInfoDialog";
import {runtime} from "./runtime";
import {setLocale} from "./i18n";
import {featureTranslate} from "./featureTranslations";
import type {ExplorerDetails,ExplorerScope} from "./explorer";
import "./styles.css";

const query=new URLSearchParams(location.search);
setLocale(query.get("locale")==="en-US"?"en-US":"pt-BR");
document.documentElement.dataset.theme=query.get("theme")==="light"?"light":"dark";

const columns:Array<Record<string,unknown>>=[
  {name:"tenant_id",data_type:"int",display_type:"int",nullable:false,ordinal_position:1},
  {name:"id",data_type:"bigint",display_type:"bigint",nullable:"NO",identity:{start:1,increment:1},ordinal_position:2},
  {name:"customer_code",data_type:"nvarchar",display_type:"nvarchar(50)",character_maximum_length:50,nullable:"YES",comment:"Customer account identifier",ordinal_position:3},
  {name:"amount",data_type:"numeric",display_type:"numeric(16,2)",numeric_precision:16,numeric_scale:2,nullable:false,default:"((0))",ordinal_position:4},
  {name:"notes",data_type:"varchar",display_type:"varchar(max)",character_maximum_length:-1,nullable:null,ordinal_position:5},
  {name:"created_at",data_type:"datetime2",display_type:"datetime2(7)",datetime_precision:7,nullable:"NO",ordinal_position:6},
  ...Array.from({length:18},(_,index)=>({name:`detail_${String(index+1).padStart(2,"0")}`,data_type:"varchar",display_type:"varchar(120)",character_maximum_length:120,nullable:index%3===0?"NO":"YES",ordinal_position:index+7})),
];
const definition="CREATE TABLE [dbo].[Orders] (\n    [tenant_id] int NOT NULL,\n    [id] bigint IDENTITY(1,1) NOT NULL,\n    [customer_code] nvarchar(50) NULL,\n    [amount] numeric(16,2) NOT NULL,\n    PRIMARY KEY ([tenant_id], [id])\n);";
const base:ExplorerDetails={
  name:"Orders",entity_name:"Orders",schema:"dbo",database:"Analysis",qualified_name:"[Analysis].[dbo].[Orders]",kind:"table",entity_type:"TABLE",db_type:"sqlserver",
  columns,row_count:12340500,row_count_estimated:true,row_count_source:"sys.partitions",size_bytes:1258291200,size_pretty:"1.17 GB",size_source:"sys.allocation_units",
  indexes:[{name:"PK_Orders",columns:["tenant_id","id"],primary:true,unique:true,type:"CLUSTERED"},{name:"IX_Orders_Customer",columns:"tenant_id, customer_code",included_columns:["amount","created_at"],unique:false,type:"NONCLUSTERED"}],
  primary_key:{name:"PK_Orders",constrained_columns:["tenant_id","id"]},
  foreign_keys:[{name:"FK_Orders_Customers",constrained_columns:["tenant_id","customer_code"],referred_schema:"crm",referred_table:"Customers",referred_columns:["tenant_id","code"],options:{ondelete:"NO ACTION",onupdate:"CASCADE"}}],
  unique_constraints:[{name:"UQ_Orders_Reference",column_names:["tenant_id","customer_code","created_at"]}],
  check_constraints:[{name:"CK_Orders_Amount",sqltext:"[amount] >= (0)"}],indexes_supported:true,primary_key_supported:true,foreign_keys_supported:true,unique_constraints_supported:true,check_constraints_supported:true,
  definition,definition_is_generated:true,
};
const cases:Record<string,ExplorerDetails>={
  sqlserver:base,
  postgresql:{...base,db_type:"postgresql",database:"analytics",schema:"reporting",qualified_name:'"analytics"."reporting"."Orders"',columns:[{name:"id",data_type:"integer",nullable:false},{name:"label",data_type:"character varying",display_type:"varchar(32)",character_maximum_length:32,nullable:true},{name:"rate",display_type:"numeric(12,0)",numeric_precision:12,numeric_scale:0,nullable:false}],row_count:0,size_bytes:0,size_pretty:"0 B",row_count_estimated:true},
  sqlite:{...base,db_type:"sqlite",database:"fixture.sqlite",schema:"main",qualified_name:'"main"."Orders"',row_count:null,row_count_estimated:undefined,size_bytes:null,size_pretty:"",columns:[{name:"id",data_type:"INTEGER",nullable:false},{name:"title",display_type:"VARCHAR(255)",nullable:true},{name:"freeform",data_type:"TEXT",nullable:undefined}],indexes:[],foreign_keys:[],primary_key:{constrained_columns:["id"]}},
  mongodb:{name:"events",kind:"table",db_type:"mongodb",database:"events_test",schema:"",columns:[{name:"_id",dtype:"ObjectId",nullable:true,inferred:true,partial:true},{name:"customer.email",dtype:"str",nullable:undefined,inferred:true,partial:true}],indexes:[],definition:"",metadata_partial:true},
  procedure:{name:"SummarizeOrders",kind:"procedure",entity_type:"PROCEDURE",section_type:"parameters",db_type:"sqlserver",database:"Analysis",schema:"dbo",qualified_name:"[dbo].[SummarizeOrders]",columns:[],parameters:[{name:"@tenant_id",display_type:"int",direction:"IN",ordinal_position:1},{name:"@from_date",display_type:"date",direction:"IN",default:"NULL",ordinal_position:2},{name:"@total",display_type:"numeric(16,2)",numeric_precision:16,numeric_scale:2,direction:"OUT",ordinal_position:3}],indexes_supported:false,definition:"CREATE PROCEDURE [dbo].[SummarizeOrders] @tenant_id int AS SELECT 1;"},
  restricted:{name:"Restricted",schema:"private",kind:"table",db_type:"postgresql",columns:[{name:"id",data_type:"bigint",nullable:false}],indexes:[],primary_key:{},foreign_keys:[],indexes_supported:false,primary_key_supported:false,foreign_keys_supported:false,row_count:null,size_bytes:null,metadata_warnings:["Index metadata requires additional permissions."]},
  empty:{name:"Empty",kind:"view",entity_type:"VIEW",db_type:"postgresql",schema:"public",columns:[],indexes_supported:false,definition:""},
  huge:{...base,row_count:"9223372036854775807",size_bytes:"9223372036854775807",size_pretty:"8 EB",qualified_name:"[AnalysisWithAnIntentionallyLongCatalogName].[ReportingSchemaWithAnIntentionallyLongName].[EntityWithAnIntentionallyLongNameThatMustWrapWithoutMovingTheCloseButton]"},
  escaped:{...base,columns:[{name:"<img src=x onerror=alert(1)>",display_type:"varchar(60)",nullable:false,comment:"<script>unsafe()</script>"}],definition:"-- <script>unsafe()</script>\nSELECT 1;"},
};
cases["procedure-empty"]={...cases.procedure,name:"NoArguments",entity_name:"NoArguments",qualified_name:"[dbo].[NoArguments]",parameters:[]};

interface Pending {params:Record<string,unknown>;resolve:(value:ExplorerDetails)=>void}
const copied:string[]=[],calls:Array<{method:string;params:Record<string,unknown>}> = [],pending:Pending[]=[];
let scenario=query.get("scenario")??"sqlserver",mode="normal",copyFailure=false,errorCount=0;
Object.defineProperty(navigator,"clipboard",{configurable:true,value:{writeText:async(text:string)=>{if(copyFailure)throw new Error("Synthetic clipboard rejection");copied.push(text);}}});
runtime.request=async<T,>(method:string,params:Record<string,unknown>={}):Promise<T>=>{
  calls.push({method,params});
  if(method!=="explorer.details")throw new Error(`Unexpected entity fixture call: ${method}`);
  if(mode==="deferred")return new Promise<ExplorerDetails>(resolve=>pending.push({params,resolve})) as Promise<T>;
  if(mode==="error-once"&&errorCount++===0)throw new Error("Synthetic metadata permission denied");
  return structuredClone(cases[scenario]??cases.sqlserver) as T;
};

function Fixture(){
  const [open,setOpen]=useState(false),[revision,setRevision]=useState(0),[scope,setScope]=useState<ExplorerScope>({session_id:"entity-fixture",block_id:"sql-1",scope_inherited:false,connection_id:"local-synthetic",database:"Analysis",schema:"dbo",automatic_transactions:false}),[identifier,setIdentifier]=useState(String(cases[scenario]?.name??"Orders"));
  Object.assign(window,{__ENTITY_INFO_TEST__:{
    calls,copied,pending,definition,translate:featureTranslate,
    open:()=>setOpen(true),close:()=>setOpen(false),clipboardFailure:(value:boolean)=>{copyFailure=value;},
    scenario:(value:string)=>{scenario=value;setIdentifier(String(cases[value]?.name??value));setRevision(value=>value+1);setOpen(true);},
    mode:(value:string)=>{mode=value;errorCount=0;},
    scope:(database:string)=>setScope(value=>({...value,database})),
    resolve:(index:number,value:string)=>pending[index]?.resolve(structuredClone(cases[value]??cases.sqlserver)),
  }});
  return <main style={{padding:20}}><button id="open-entity" className="secondary-button" onClick={()=>setOpen(true)}>Open entity information</button>
    {open&&<EntityInfoDialog key={revision} identifier={identifier} scope={scope} onClose={()=>setOpen(false)}/>}
  </main>;
}
createRoot(document.getElementById("root")!).render(<Fixture/>);
