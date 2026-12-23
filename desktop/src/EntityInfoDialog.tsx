import {LoaderCircle,RefreshCw} from "lucide-react";
import {Modal} from "./PanelControls";
import {featureTranslate as t} from "./featureTranslations";
import {useLocale} from "./i18n";
import type {ExplorerScope} from "./explorer";
import {EntityDetailsPanel} from "./EntityDetailsPanel";
import {useEntityDetails} from "./useEntityDetails";

export function EntityInfoDialog({identifier,scope,onClose}:{identifier:string;scope:ExplorerScope;onClose:()=>void}) {
  useLocale();
  const {details,error,retry}=useEntityDetails(identifier,scope);
  const panelKey=JSON.stringify([identifier,scope.connection_id,scope.database,scope.schema,scope.container]);
  return <Modal title={t("Informações da entidade")} onClose={onClose} className="entity-info entity-details-dialog">
    {error?<div className="entity-info-state"><p role="alert" className="error-text">{t(error)}</p><button className="secondary" type="button" onClick={retry}><RefreshCw size={14}/>{t("Tentar novamente")}</button></div>
      :!details?<div className="entity-info-state" role="status" aria-live="polite"><LoaderCircle className="spin" size={22}/><span>{t("Carregando metadados…")}</span><small className="entity-code">{identifier}</small></div>
      :<EntityDetailsPanel key={panelKey} details={details} identifier={identifier}/>}
  </Modal>;
}
