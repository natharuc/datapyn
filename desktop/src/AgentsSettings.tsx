import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { Check, Copy, RefreshCw, Trash2 } from "lucide-react";
import { AGENT_CLIENTS, type CommandLine } from "./agentClients";
import { AgentIcon } from "./AgentIcon";
import { connections, effectiveConnectionColor, groupHierarchy, type ConnectionsController, type SavedConnection } from "./connections";
import { DatabaseIcon } from "./DatabaseIcon";
import { localizedSearch, translateCount, useTranslation } from "./i18n";
import { preferenceNumber } from "./preferences";
import { errorText, runtime } from "./runtime";
import "./agentsSettings.css";

type LimitName = "max_rows" | "timeout_seconds";
interface Range { min: number; max: number }
interface AgentAccess extends Record<LimitName, number> { enabled: boolean; connections: string[]; limits: Record<LimitName, Range>; command: CommandLine | null }
interface AgentActivity {
  id: number; at: string; channel: string; client: string; action: string; connection: string; sql: string;
  row_count: number | null; truncated: boolean; duration_ms: number | null; error: string | null;
}

const ALLOW = "Permitir que agentes de IA usem suas conexões", CONNECTIONS = "Conexões liberadas", CONNECT = "Conectar um agente",
  TERMINAL = "Usar o comando datapyn no terminal", LIMITS = "Limites por comando", ROWS = "Máximo de linhas", TIME = "Tempo máximo (segundos)", RECENT = "Atividade recente";
const LABELS = ["MCP", ALLOW, CONNECTIONS, CONNECT, TERMINAL, LIMITS, ROWS, TIME, RECENT];
const ACTIONS: Record<string, string> = { databases: "Listou os bancos", tables: "Listou as tabelas", describe: "Leu a estrutura", query: "Consultou", execute: "Executou", export: "Exportou" };

/** What agents may reach through the MCP server and the command line. Each choice applies at once. */
export function AgentsSettings({ controller = connections, query = "" }: { controller?: ConnectionsController; query?: string }) {
  const { t, locale } = useTranslation();
  const snapshot = useSyncExternalStore(controller.subscribe, controller.getSnapshot), { catalog } = snapshot;
  const [access, setAccess] = useState<AgentAccess>(), [activity, setActivity] = useState<AgentActivity[]>();
  const [agent, setAgent] = useState(AGENT_CLIENTS[0]), [copied, setCopied] = useState(false), [error, setError] = useState("");
  const latest = useRef<AgentAccess>(), saving = useRef(Promise.resolve()), turns = useRef(0);
  const show = (value: AgentAccess) => { latest.current = value; setAccess(value); };
  const failed = (failure: unknown) => setError(errorText(failure));
  const readActivity = (method = "agents.activity.list") => runtime.request<{ entries: AgentActivity[] }>(method).then(value => setActivity(value.entries), failed);
  useEffect(() => {
    void controller.ensureLoaded();
    void runtime.request<AgentAccess>("agents.settings.get").then(show, failed);
    void readActivity();
  }, [controller]);

  /** Show the choice now and save in order. If that fails, go back to what is saved. */
  function change(changes: Partial<AgentAccess>) {
    const turn = ++turns.current;
    show({ ...latest.current!, ...changes }); setError("");
    saving.current = saving.current.then(async () => {
      const saved = await runtime.request<AgentAccess>("agents.settings.set", { ...changes, locale }).catch(failure => {
        failed(failure);
        return runtime.request<AgentAccess>("agents.settings.get").catch(() => undefined);
      });
      if (saved && turn === turns.current) show(saved);
    });
  }
  async function toggleTerminal(wanted: boolean) {
    const before = latest.current!.command!, showCommand = (command: CommandLine | null) => show({ ...latest.current!, command });
    showCommand({ ...before, in_terminal: wanted }); setError("");
    try { showCommand((await runtime.request<Pick<AgentAccess, "command">>(wanted ? "agents.command.install" : "agents.command.remove")).command); }
    catch (failure) { failed(failure); showCommand(before); }
  }
  function release(ids: string[], allowed: boolean) {
    const chosen = new Set(latest.current!.connections);
    ids.forEach(id => allowed ? chosen.add(id) : chosen.delete(id));
    change({ connections: catalog.connections.map(item => item.id).filter(id => chosen.has(id)) });
  }

  const wanted = (...labels: string[]) => localizedSearch(query, "MCP", ...labels);
  const groups = [...groupHierarchy(catalog.groups).map(({ group, label }) => ({ id: group.id as string | undefined, label })), { id: undefined, label: t("Sem grupo") }]
    .map(group => ({ ...group, items: catalog.connections.filter(item => catalog.groups.some(known => known.id === item.group_id) ? item.group_id === group.id : !group.id)
      .filter(item => wanted(CONNECTIONS, item.name, group.label)).sort((a, b) => a.order - b.order || a.name.localeCompare(b.name)) }))
    .filter(group => group.items.length);
  if (query && !groups.length && !wanted(...LABELS)) return null;
  const every = groups.flatMap(group => group.items), released = new Set(access?.connections), setup = access?.command && agent.setup(access.command);
  const choice = (key: string, items: SavedConnection[], className: string, children: ReactNode) => {
    const count = items.filter(item => released.has(item.id)).length;
    return <label key={key} className={className}><input type="checkbox" checked={count === items.length} ref={element => { if (element) element.indeterminate = count > 0 && count < items.length; }}
      onChange={event => release(items.map(item => item.id), event.target.checked)}/>{children}</label>;
  };

  return <section className="agents-settings" aria-label="MCP" aria-busy={!access}>
    {error && <p role="alert" className="form-error">{t(error)}</p>}
    {access && wanted(ALLOW) && <div className="settings-fields">
      <label className="checkbox-label"><input type="checkbox" checked={access.enabled} onChange={event => change({ enabled: event.target.checked })}/>{t(ALLOW)}</label>
      <p className="form-hint">{t("Nas conexões que você liberar, eles podem tudo o que o usuário da conexão pode: ler, gravar, apagar e mudar tabelas. O DataPyn não mostra a eles senhas nem endereços de servidor. O que for lido vai para o serviço de IA que você usa.")}</p>
    </div>}
    {access && (every.length > 0 || wanted(CONNECTIONS)) && <div className="agents-block">
      <h3>{t(CONNECTIONS)}</h3>
      <p className="form-hint">{t("Para um agente só ler um banco, libere uma conexão cujo usuário só tenha permissão de leitura.")}</p>
      {snapshot.error && <p role="alert" className="form-error">{t(snapshot.error)}</p>}
      {every.length ? <fieldset className="agents-connections"><legend>{t(CONNECTIONS)}</legend>
        {!query && choice("all", every, "agents-every", t("Todas as conexões"))}
        {groups.map(group => <div key={group.id ?? ""}>
          {(groups.length > 1 || group.id) && choice("group", group.items, "agents-group", group.label)}
          {group.items.map(item => choice(item.id, [item], "agents-connection", <><DatabaseIcon dbType={item.config.db_type} color={effectiveConnectionColor(item, catalog)}/><span>{item.name}</span></>))}
        </div>)}
      </fieldset> : snapshot.loaded && <p className="form-hint">{t("Nenhuma conexão salva.")}</p>}
    </div>}
    {access && wanted(CONNECT) && <div className="agents-block">
      <h3>{t(CONNECT)}</h3>
      {setup ? <>
        <div className="agents-clients" role="group" aria-label={t(CONNECT)}>{AGENT_CLIENTS.map(item => <button key={item.id} type="button" className={item === agent ? "active" : ""} aria-pressed={item === agent}
          onClick={() => { setAgent(item); setCopied(false); }}><AgentIcon agentId={item.icon} size={16}/>{t(item.name)}</button>)}</div>
        <p className="form-hint">{t(agent.where)}</p>
        <div className="agents-setup"><pre tabIndex={0}>{setup}</pre><button type="button" className="secondary-button" onClick={async event => {
          const clipboard = event.currentTarget.ownerDocument.defaultView?.navigator.clipboard;
          try {
            if (!clipboard) throw new Error("Área de transferência indisponível nesta janela.");
            await clipboard.writeText(setup); setCopied(true);
          } catch (failure) { failed(failure); }
        }}>{copied ? <Check size={14}/> : <Copy size={14}/>}{t(copied ? "Copiado" : "Copiar")}</button></div>
      </> : <p className="form-hint">{t("O comando datapyn não está disponível nesta instalação.")}</p>}
    </div>}
    {access?.command && wanted(TERMINAL) && <div className="agents-block settings-fields">
      <label className="checkbox-label"><input type="checkbox" checked={access.command.in_terminal} onChange={event => void toggleTerminal(event.target.checked)}/>{t(TERMINAL)}</label>
      <p className="form-hint">{access.command.folder ? t("O comando fica em {folder}, que precisa estar no PATH.", { folder: access.command.folder }) : t("Acrescenta o comando ao PATH do seu usuário no Windows.")} {t("Depois, abra um novo terminal e digite")} <code>datapyn --help</code>.</p>
    </div>}
    {access && wanted(LIMITS, ROWS, TIME) && <div className="agents-block settings-fields">
      <h3>{t(LIMITS)}</h3>
      {([["max_rows", ROWS], ["timeout_seconds", TIME]] as const).map(([name, label]) =>
        <Limit key={name} label={t(label)} value={access[name]} range={access.limits[name]} onSave={value => change({ [name]: value })}/>)}
      <p className="form-hint">{t("Até {rows} linhas por resultado e {seconds} segundos por comando.", { rows: access.limits.max_rows.max.toLocaleString(locale), seconds: access.limits.timeout_seconds.max.toLocaleString(locale) })}</p>
    </div>}
    {activity && wanted(RECENT) && <div className="agents-block">
      <div className="agents-title"><h3>{t(RECENT)}</h3>
        <button type="button" className="icon-button" title={t("Atualizar")} aria-label={t("Atualizar")} onClick={() => void readActivity()}><RefreshCw size={14}/></button>
        <button type="button" className="icon-button" title={t("Limpar")} aria-label={t("Limpar")} disabled={!activity.length} onClick={() => void readActivity("agents.activity.clear")}><Trash2 size={14}/></button></div>
      {activity.length ? <ul className="agents-activity">{activity.map(entry => <li key={entry.id}>
        <strong>{entry.connection}</strong>
        <small>{[t(ACTIONS[entry.action] ?? entry.action), entry.client || (entry.channel === "cli" ? t("Terminal") : "MCP"), new Date(entry.at).toLocaleString(locale, { dateStyle: "short", timeStyle: "medium" }),
          entry.row_count !== null && translateCount(entry.row_count, "{count} linha", "{count} linhas"), entry.truncated && t("resultado parcial"),
          entry.duration_ms !== null && `${(entry.duration_ms / 1000).toLocaleString(locale, { maximumFractionDigits: 2 })} s`].filter(Boolean).join(" · ")}</small>
        {entry.sql && <pre tabIndex={0}>{entry.sql}</pre>}
        {entry.error && <p>{t(entry.error === "cancelled" ? "Cancelado" : entry.error)}</p>}
      </li>)}</ul> : <p className="form-hint">{t("O que os agentes fizerem aparece aqui e fica só neste computador.")}</p>}
    </div>}
  </section>;
}

function Limit({ label, value, range, onSave }: { label: string; value: number; range: Range; onSave: (value: number) => void }) {
  const [draft, setDraft] = useState<string>();
  const save = () => {
    const typed = preferenceNumber(draft);
    setDraft(undefined);
    const next = typed === undefined ? value : Math.round(Math.min(range.max, Math.max(range.min, typed)));
    if (next !== value) onSave(next);
  };
  return <label>{label}<input type="number" min={range.min} max={range.max} value={draft ?? value} onChange={event => setDraft(event.target.value)} onBlur={save} onKeyDown={event => { if (event.key === "Enter") save(); }}/></label>;
}
