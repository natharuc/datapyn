import {useEffect,useState} from "react";
import {identifierParts,type ExplorerDetails,type ExplorerScope} from "./explorer";
import {runtime,errorText} from "./runtime";

interface DetailsState {key:string;details?:ExplorerDetails;error?:string}

export function useEntityDetails(identifier:string,scope:ExplorerScope) {
  const [attempt,setAttempt]=useState(0),[state,setState]=useState<DetailsState>({key:""});
  const key=JSON.stringify([identifier,scope.session_id,scope.block_id,scope.scope_inherited,scope.automatic_transactions,scope.connection_id,scope.database,scope.schema,scope.container,attempt]);
  useEffect(()=>{
    let current=true;
    setState({key});
    const parts=identifierParts(identifier);
    void runtime.request<ExplorerDetails>("explorer.details",{...scope,name:parts.at(-1),schema:parts.length>1?parts.at(-2):scope.schema,database:parts.length>2?parts.at(-3):scope.database,refresh:attempt>0})
      .then(details=>{if(current)setState({key,details});},error=>{if(current)setState({key,error:errorText(error)});});
    return()=>{current=false;};
  },[key]);
  return {details:state.key===key?state.details:undefined,error:state.key===key?state.error:undefined,retry:()=>setAttempt(value=>value+1)};
}
