import {describe,expect,it} from "vitest";
import {entityMetadata,entityTypeFamily,formatEntityCount,formatEntitySize,metadataBoolean} from "./entityDetails";

describe("entity metadata normalization",()=>{
  it("uses formatted native types, character limits and precise decimal dimensions",()=>{
    const result=entityMetadata({columns:[
      {name:"label",type:"wrong",data_type:"nvarchar",display_type:"nvarchar(50)",character_maximum_length:50,max_length_unit:"characters"},
      {name:"amount",data_type:"numeric",numeric_precision:16,numeric_scale:0,default:0},
      {name:"payload",display_type:"varbinary(max)",nullable:"NO"},
      {name:"enabled",data_type:"boolean",default:false},
    ]},"items");
    expect(result.columns[0]).toMatchObject({type:"nvarchar(50)",length:50,lengthUnit:"characters",family:"text"});
    expect(result.columns[1]).toMatchObject({type:"numeric(16,0)",precision:16,scale:0,defaultValue:"0"});
    expect(result.columns[2]).toMatchObject({length:-1,lengthUnit:"bytes",nullable:false,family:"binary"});
    expect(result.columns[3].defaultValue).toBe("false");
  });
  it("preserves unknown nullability and recognizes native driver boolean aliases",()=>{
    expect([true,false,"YES","NO"," yes ","false",1,0,null,undefined,"unknown"].map(metadataBoolean)).toEqual([true,false,true,false,true,false,true,false,null,null,null]);
    const result=entityMetadata({columns:[{name:"unknown",nullable:null},{name:"required",is_nullable:"NO"},{name:"optional",nullable:"YES"}]},"items");
    expect(result.columns.map(value=>value.nullable)).toEqual([null,false,true]);
  });
  it("preserves compound key order, reference targets and included index columns",()=>{
    const result=entityMetadata({columns:[{name:"tenant"},{name:"order,id"},{name:"customer"}],
      primary_key:{name:"pk_orders",constrained_columns:["tenant","order,id"]},
      foreign_keys:[{name:"fk_customer",constrained_columns:["tenant","customer"],referred_schema:"crm",referred_table:"customers",referred_columns:["tenant","id"],options:{ondelete:"CASCADE",onupdate:"NO ACTION"}}],
      indexes:[{name:"pk_orders",columns:"tenant, order,id",column_names:["tenant","order,id"],include_columns:["customer"],unique:true,primary:true,type:"CLUSTERED"}],
      unique_constraints:[{name:"uq_customer",column_names:["tenant","customer"]}],check_constraints:[{name:"valid_id",sqltext:"id > 0"}],
    },"orders");
    expect(result.keys).toHaveLength(4);
    expect(result.keys[0].columns).toEqual(["tenant","order,id"]);
    expect(result.keys[1]).toMatchObject({columns:["tenant","customer"],target:"crm.customers",targetColumns:["tenant","id"],onDelete:"CASCADE",onUpdate:"NO ACTION"});
    expect(result.indexes[0]).toMatchObject({columns:["tenant","order,id"],included:["customer"],unique:true});
    expect(result.columns.map(value=>[value.primary,value.foreign])).toEqual([[true,true],[true,false],[false,true]]);
  });
  it("distinguishes unavailable metadata from known empty definitions and zero statistics",()=>{
    const absent=entityMetadata({},"items"),empty=entityMetadata({columns:[],indexes:[],primary_key:{},foreign_keys:[],row_count:0,size_bytes:0},"items");
    expect(absent).toMatchObject({columnsKnown:false,indexesKnown:false,primaryKnown:false,rowCount:null,sizeBytes:null});
    expect(empty).toMatchObject({columnsKnown:true,indexesKnown:true,primaryKnown:true,foreignKnown:true,rowCount:"0",sizeBytes:0});
    expect(entityMetadata({indexes:[],indexes_supported:false},"items").indexesKnown).toBe(false);
    expect(entityMetadata({metadata_partial:true,columns:[{name:"id",inferred:true}],indexes:[]},"items")).toMatchObject({partial:true,indexesKnown:false});
  });
  it("retains large integer counts and locale formatting without numeric precision loss",()=>{
    const value="9223372036854775807",result=entityMetadata({row_count:value,row_count_estimated:true,row_count_source:"pg_class",size_bytes:"1048576"},"items");
    expect(result.rowCount).toBe(value);
    expect(formatEntityCount(value,"en-US")).toBe("9,223,372,036,854,775,807");
    expect(formatEntityCount(value,"pt-BR")).toBe("9.223.372.036.854.775.807");
    expect(formatEntityCount(null,"pt-BR")).toBe("—");
    expect(formatEntitySize(result.sizeBytes,"en-US")).toBe("1 MB");
    expect(formatEntitySize(0,"pt-BR")).toBe("0 B");
    expect(entityMetadata({row_count:-1,size_bytes:-1},"items")).toMatchObject({rowCount:null,sizeBytes:null});
  });
  it("retains reflected defaults, identity, computed expressions and procedure parameters",()=>{
    const result=entityMetadata({entity_type:"PROCEDURE",columns:[{column_name:"id",dtype:"INTEGER",identity:{start:1},computed:{sqltext:"1+1"},default:{sqltext:"nextval('seq')"}}],parameters:[{name:"@total",display_type:"decimal(16,2)",direction:"OUT"}],definition:"SELECT 1"},"proc");
    expect(result.columns[0]).toMatchObject({type:"INTEGER",identity:true,computed:true,defaultValue:"nextval('seq')"});
    expect(result.parameters[0]).toMatchObject({name:"@total",precision:16,scale:2});
    expect(result.rawParameters[0].direction).toBe("OUT");
  });
  it("groups native type families without inventing a schema for document fields",()=>{
    expect(["varchar(50)","numeric(16,2)","timestamp with time zone","BOOLEAN","BYTEA","STRUCT<a: INT>"].map(entityTypeFamily)).toEqual(["text","number","date","boolean","binary","other"]);
    const result=entityMetadata({db_type:"mongodb",metadata_partial:true,columns:[{name:"value",dtype:"ObjectId",inferred:true}]},"events");
    expect(result.columns[0]).toMatchObject({type:"ObjectId",length:null,nullable:null,inferred:true});
  });
  it("retains precision radix, datetime dimensions and the measured size scope",()=>{
    const result=entityMetadata({size_bytes:8192,size_scope:"table_data",columns:[{name:"measurement",data_type:"float",numeric_precision:53,numeric_precision_radix:2},{name:"occurred_at",display_type:"datetime2(7)",datetime_precision:7}]},"events");
    expect(result.columns[0]).toMatchObject({precision:53,precisionRadix:2});
    expect(result.columns[1].datetimePrecision).toBe(7);
    expect(result.sizeScope).toBe("table_data");
  });
});
