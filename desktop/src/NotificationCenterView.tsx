import { Bell, CheckCircle2, CircleSlash, Settings2, X, XCircle } from "lucide-react";
import { translate as t, useLocale } from "./i18n";
import { Modal } from "./PanelControls";
import type { NotificationCenter, NotificationEntry } from "./executionNotifications";
import type {ReactNode} from "react";
import "./notificationCenter.css";

function StatusIcon({ entry }: { entry: NotificationEntry }) {
  const Icon = entry.status === "cancelled" ? CircleSlash : entry.success ? CheckCircle2 : XCircle;
  return <Icon size={20} style={{ color: entry.color }}/>;
}
function NotificationText({ entry }: { entry: NotificationEntry }) {
  return <><strong>{entry.title || t("DataPyn")}</strong><p>{entry.message}</p>{entry.target && <small>{t("Ir para o bloco")}</small>}</>;
}
export function NotificationToasts({ center, entries, onActivate, leading }: { center: NotificationCenter; entries: readonly NotificationEntry[]; onActivate: (entry: NotificationEntry) => void; leading?:ReactNode }) {
  useLocale();
  return <div className="notification-toasts" aria-live="polite" aria-relevant="additions">
    {leading}
    {entries.map(entry => <article key={entry.id} className={`notification-toast notification-card ${entry.success ? "success" : "failure"} ${entry.status === "cancelled" ? "cancelled" : ""}`}
      onMouseEnter={() => center.pause(entry.id)} onMouseLeave={() => center.resume(entry.id)} onFocus={() => center.pause(entry.id)} onBlur={() => center.resume(entry.id)}>
      {entry.target ? <button className="notification-open" onClick={() => onActivate(entry)}><StatusIcon entry={entry}/><div><NotificationText entry={entry}/></div></button> : <div className="notification-open"><StatusIcon entry={entry}/><div><NotificationText entry={entry}/></div></div>}
      <button className="notification-close" aria-label={t("Fechar notificação")} onClick={() => center.dismiss(entry.id)}><X size={15}/></button>
    </article>)}
  </div>;
}
export function NotificationHistory({ center, entries, onActivate, onSettings, onClose }: { center: NotificationCenter; entries: readonly NotificationEntry[]; onActivate: (entry: NotificationEntry) => void; onSettings: () => void; onClose: () => void }) {
  useLocale();
  return <Modal title={t("Notificações")} className="notification-history" onClose={onClose}>
    <div className="notification-history-toolbar"><span>{t("Execuções recentes")}</span><button onClick={onSettings}><Settings2 size={14}/>{t("Configurar notificações")}</button></div>
    <div className="notification-history-list">
      {entries.length ? entries.map(entry => <article key={entry.id} className={`notification-history-entry ${entry.success ? "success" : "failure"} ${entry.status === "cancelled" ? "cancelled" : ""} ${entry.read ? "read" : "unread"}`}>
        <button className="notification-history-open" disabled={!entry.target} onClick={() => onActivate(entry)}><StatusIcon entry={entry}/><div><NotificationText entry={entry}/><time>{new Date(entry.createdAt).toLocaleTimeString()}</time>{entry.deliveryError && <span className="notification-delivery-error">{t(entry.deliveryError)}</span>}</div></button>
      </article>) : <div className="notification-history-empty"><Bell size={30}/><strong>{t("Nenhuma execução recente")}</strong></div>}
    </div>
    {entries.length > 0 && <div className="notification-history-footer"><button onClick={() => center.markRead()}>{t("Marcar todas como lidas")}</button><button onClick={() => center.clear()}>{t("Limpar histórico")}</button></div>}
  </Modal>;
}
