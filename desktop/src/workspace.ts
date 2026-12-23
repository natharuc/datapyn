import { publicMongoUri } from "./documentConnectionStrings";
import { errorText, isConnectionRecoveryOutcome, isConnectionRecoveryState, isRuntimeEvent, RuntimeRequestError, type ConnectionRecoveryState, type ExecutionContextChange, type ExecutionFinished, type Language, type ResultRef, type RuntimeEvent, type RuntimeInfo, type RuntimeTransport, type Variable,type RichOutput, type SqlCommandResult, type TransactionState, type RuntimeErrorInfo } from "./runtime";
import {errorInfoFor} from "./errorPresentation";
import { getLocale, translate } from "./i18n";
import {activeConnectionRecovery,applyConnectionRecovery,recoveryMatches} from "./connectionRecovery";
import type { NativeDocumentRecord, NativeWorkspaceState } from "./nativeDrafts";
import { disposeModel, flushEditorViewStates,restoreEditorViewState, selectedCode, subscribeEditorViewStates } from "./editorRegistry";
import type { QueueCompletion } from "./executionNotifications";
import type { NotificationContext } from "./NotificationsDialog";
import { completionConnectionScope, inheritsSessionScope } from "./sessionCompletion";
import { dataImportPending, type DataImportOptions, type DataImportState } from "./dataImport";
import { importedDataCode } from "./importCode";
import { confirmSqlExecution, sqlSafetyReview, waitForSqlReview, type SqlExecutionReview } from "./sqlSafety";

export type BlockStatus = "idle" | "queued" | "running" | "cancelling" | "succeeded" | "failed" | "cancelled";
export interface Block {
  id: string; block_name: string; language: Language; code: string; is_active: boolean;
  status: BlockStatus; duration_ms?: number; executionStartedAt?: number; error?: string; errorInfo?: RuntimeErrorInfo; height?: number;
  connection_id?: string; database_name?: string; schema?: string; container?: string; collapsed?: boolean;
  sql_parameters?: Record<string, unknown>[]; sql_parameters_enabled?: boolean;
  disable_automatic_transactions?: boolean;
  transactionState?: TransactionState;
  connectionRecovery?: ConnectionRecoveryState;
  cell_type?: "code" | "markdown" | "raw";
  results?: ResultRef[];
  [key: string]: unknown;
}
export interface ConnectionConfig {
  db_type: "sqlserver" | "postgresql" | "mysql" | "mariadb" | "sqlite" | "databricks" | "elasticsearch" | "cosmosdb" | "mongodb";
  name?: string; host: string; port: number; database: string; username: string; password?: string;
  schema?: string; http_path?: string; sqlserver_auth_mode?: string;
  use_windows_auth?: boolean; trust_server_certificate?: boolean;
  databricks_auth_mode?:"oauth"|"token";
  endpoint?: string; auth_mode?: "basic" | "api_key" | "key" | "entra"; tenant_id?:string;
  api_key?: string; account_key?: string; client_secret?: string;
  cosmos_api?: "nosql" | "mongodb"; mongodb_uri?: string;
  container?: string; partition_key?: string;
  ssh?: SshConnectionOptions;
  ssh_tunnel_id?: string | null;
  sslmode?: "disable" | "allow" | "prefer" | "require" | "verify-ca" | "verify-full";
  sslrootcert?: string; sslcert?: string; sslkey?: string;
  ssl_ca?: string;
}
export interface SshConnectionOptions {
  enabled: boolean; host: string; port: number; username: string;
  auth_method: "password" | "private_key";
  password?: string; private_key_path?: string; passphrase?: string;
}

/** Live credentials belong to transient connection state, never session metadata. */
export function connectionMetadata(config: ConnectionConfig): ConnectionConfig {
  const { password: _password, api_key: _apiKey, account_key: _accountKey, client_secret: _clientSecret, ...metadata } = config;
  if(metadata.mongodb_uri)metadata.mongodb_uri=publicMongoUri(metadata.mongodb_uri);
  if (!metadata.ssh) return metadata;
  const { password: _sshPassword, passphrase: _passphrase, ...ssh } = metadata.ssh;
  return { ...metadata, ssh };
}
export interface LogLine { id: string; time: string; stream: string; text: string; blockName: string; executionId?: string; errorInfo?: RuntimeErrorInfo }
export interface SessionConnectionState {
  phase: "preparing" | "connecting" | "ready" | "error";
  name?: string; connectionId?: string; error?: string; errorInfo?: RuntimeErrorInfo;
  scope?: {database?:string;schema?:string;container?:string};
}
interface ConnectionResponse { connection?: ConnectionConfig; config?: ConnectionConfig; database?: string; schema?: string; container?: string }
export interface CommandExecution {
  executionId: string; blockId?: string; blockName: string;
  commands: SqlCommandResult[]; status: ExecutionFinished["status"];
  durationMs: number; error?: string; errorInfo?: RuntimeErrorInfo; hasResults: boolean;
}
export interface ExecutionOutput { executionId: string; kind: "commands" | "results" | "rich"; resultId?: string }
export interface SessionDocument {
  id: string; title: string; blocks: Block[]; focusedBlockId: string;
  results: ResultRef[]; variables: Variable[]; images: Array<{ data: string; mime: string }>;
  richOutputs?:RichOutput[];
  commandExecutions?: CommandExecution[];
  executionOutput?: ExecutionOutput;
  logs: LogLine[]; busy: boolean; currentExecutionId?: string; currentBlockId?: string; resultRevision: number;
  connection?: ConnectionConfig; filePath?: string; modified: boolean;
  savedConnectionId?: string; database?: string; schema?: string; container?: string; maximizedBlockId?: string;
  periodicSeconds?: number; executionStartedAt?: number; lastDurationMs?: number;
  notice?: string; runtimeError?: string; extras: Record<string, unknown>;
  connectionState?: SessionConnectionState;
  connectionRecovery?: ConnectionRecoveryState;
  dataImport?: DataImportState;
}
export interface ImportedData { result: ResultRef; variables: Variable[]; options?: DataImportOptions; code?: string }
export interface ImportDataSettings { options?: DataImportOptions; variableName?: string; overwrite?: boolean; addBlock?: boolean }
export interface WorkspaceState {
  sessions: SessionDocument[]; activeId: string; runtimeStatus: "connecting" | "ready" | "unavailable";
  runtimeInfo?: RuntimeInfo; message: string;
  documentRevision?: number;
  closedSessionCount: number;
}

// Text/settings only. Keeping closed kernels or result pages would retain large
// DataFrames and physical transactions. Never include this history in drafts.
interface ClosedSession { snapshot: string; index: number; reconnectRequired: boolean }
const CLOSED_SESSION_LIMIT = 50;
const CLOSED_SESSION_BYTES = 32 * 1024 * 1024;

export const newId = () => globalThis.crypto.randomUUID();
export const newBlock = (language: Language = "sql", code = ""): Block => ({
  id: newId(), block_name: "", language, code, is_active: true, status: "idle", disable_automatic_transactions: false,
});
export const newSession = (title = translate("Análise {number}",{number:1})): SessionDocument => {
  const block = newBlock();
  return { id: newId(), title, blocks: [block], focusedBlockId: block.id,
    results: [], variables: [], images: [], commandExecutions: [], logs: [], busy: false, resultRevision: 0, modified: false, extras: {} };
};

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Documento DataPyn inválido.");
  return value as Record<string, unknown>;
}

function optionalObject(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : undefined;
}
type PortableChart = {id: string; config: Record<string, unknown>; title: string; variable_name: string};
const rowCount = (count: number) => `${count.toLocaleString(getLocale())} ${count === 1 ? "linha" : "linhas"}`;
const chartTitle = (index: number) => translate("Gráfico {number}", {number: index + 1});

function legacyChartIndex(value: unknown, count: number): number | undefined {
  // Qt stores the chart's index, independently of its position among data tabs.
  const index = typeof value === "string" && /^\d+$/.test(value.trim()) ? Number(value) : value;
  return typeof index === "number" && Number.isInteger(index) && index >= 0 && index < count ? index : undefined;
}

function restoreCharts(extras: Record<string, unknown>): Record<string, unknown> {
  const state = optionalObject(extras.result_view_state), legacy = optionalObject(state?.charts);
  const legacyConfigs = Array.isArray(legacy?.configs) ? legacy.configs.filter(config => optionalObject(config)) as Record<string, unknown>[] : undefined;
  const charts = Array.isArray(extras.charts) ? extras.charts as PortableChart[] : legacyConfigs?.map((config, index) => ({
    id: newId(), title: String(config.title || chartTitle(index)), variable_name: String(config.source_label || "df"), config: {...config},
  }));
  if (!charts) return extras;
  const hasModernSelection = Object.prototype.hasOwnProperty.call(extras, "desktop_chart_id");
  const selected = hasModernSelection
    ? charts.find(chart => optionalObject(chart)?.id === extras.desktop_chart_id)
    : charts[legacyChartIndex(legacy?.active_index ?? 0, charts.length) ?? -1];
  return {...extras, charts, desktop_chart_id: selected?.id ?? null};
}

function encodeCharts(extras: Record<string, unknown>): Record<string, unknown> {
  if (!Array.isArray(extras.charts)) return extras;
  const charts = extras.charts as PortableChart[], state = optionalObject(extras.result_view_state), legacy = optionalObject(state?.charts);
  const selected = charts.findIndex(chart => optionalObject(chart)?.id === extras.desktop_chart_id);
  const previousIndex = legacyChartIndex(legacy?.active_index, charts.length);
  const activeIndex = selected >= 0 ? selected : previousIndex;
  const configs = charts.map((chart, index) => ({...chart.config,
    ...(chart.title !== String(chart.config.title || chartTitle(index)) ? {title: chart.title} : {}),
    ...(chart.variable_name !== String(chart.config.source_label || "df") ? {source_label: chart.variable_name} : {}),
    ...(chart.config.stacking === "grouped" ? {stacking: "none"} : {}),
  }));
  return {...extras, desktop_chart_id: selected >= 0 ? charts[selected].id : null,
    result_view_state: {...state, charts: {...legacy, configs,
      ...(activeIndex !== undefined ? {active_index: activeIndex} : legacy && "active_index" in legacy ? {active_index: 0} : {}),
    }},
  };
}

/** Reads the actual single-tab .dpw format. Unknown settings survive a round trip. */
export function decodeDocument(input: unknown, title = translate("Análise importada"), restoreId = false): SessionDocument {
  const outer = object(input);
  const document = "document" in outer ? object(outer.document) : outer;
  if (!Array.isArray(document.blocks)) throw new Error("Este arquivo não contém uma aba DataPyn com blocos. Abra um arquivo .dpw de uma análise.");
  const session = newSession(typeof document.title === "string" ? document.title : title);
  session.blocks = document.blocks.map((raw) => {
    const block = object(raw);
    if (block.language !== "sql" && block.language !== "python") throw new Error(`Linguagem de bloco não suportada: ${String(block.language)}`);
    if (typeof block.code !== "string") throw new Error("Código de bloco inválido.");
    return { ...block, id: newId(), block_name: String(block.block_name ?? ""), language: block.language,
      code: block.code, is_active: block.is_active !== false, disable_automatic_transactions: block.disable_automatic_transactions === true, transactionState: undefined, connectionRecovery: undefined, error:undefined, errorInfo:undefined, status: "idle", executionStartedAt: undefined } as Block;
  });
  if (session.blocks.length === 0) session.blocks = [newBlock()];
  session.focusedBlockId = session.blocks[0].id;
  const { blocks: _blocks, version: _version, title: _title, ...extras } = document;
  session.extras = restoreCharts(extras);
  const desktop = document.desktop as Record<string, unknown> | undefined;
  if (restoreId && typeof desktop?.session_id === "string" && /^[A-Za-z0-9_-]{1,128}$/.test(desktop.session_id)) session.id = desktop.session_id;
  session.savedConnectionId = typeof desktop?.connection_id === "string" ? desktop.connection_id : undefined;
  session.database = typeof document.database_context === "string" ? document.database_context : undefined;
  session.schema = typeof desktop?.schema === "string" ? desktop.schema : undefined;
  session.container = typeof desktop?.container === "string" ? desktop.container : undefined;
  session.focusedBlockId = session.blocks.find(b => b.block_key === desktop?.focused_block_key)?.id ?? session.blocks[0].id;
  return session;
}

export function encodeDocument(session: SessionDocument): Record<string, unknown> {
  return { ...encodeCharts(session.extras), version: "1.0", database_context: session.database ?? session.extras.database_context,
    desktop: { ...(session.extras.desktop as object ?? {}), session_id:session.id, connection_id: session.savedConnectionId, schema: session.schema, container:session.container,
      focused_block_key: session.blocks.find(b => b.id === session.focusedBlockId)?.block_key ?? session.focusedBlockId },
    blocks: session.blocks.map(({ id, status, duration_ms, executionStartedAt, transactionState, connectionRecovery, error, errorInfo, results, ...block }) => ({ ...block, block_key: block.block_key ?? id })) };
}

export function eventBelongsToSession(session: SessionDocument, event: RuntimeEvent): boolean {
  if (event.event === "backend.exited" || event.event === "language.context_updated" || event.event === "result.export_progress" || event.event === "data.import_progress" || event.event === "notifications.delivery_finished") return false;
  if (event.payload.session_id !== session.id) return false;
  if (event.event === "connection.recovery") return true;
  return event.event === "session.reset" || event.event === "session.error" || event.event === "session.ready" || event.event === "namespace.changed" || event.payload.execution_id === session.currentExecutionId;
}

function appendLog(session: SessionDocument, stream: string, text: string, blockName = "", executionId?:string, errorInfo?:RuntimeErrorInfo): LogLine[] {
  if(errorInfo&&executionId){
    const index=session.logs.findIndex(line=>line.executionId===executionId&&line.errorInfo!==undefined);
    if(index>=0)return session.logs.map((line,position)=>position===index?{...line,stream,text:text.slice(-200_000),blockName,errorInfo}:line);
  }
  const last = session.logs.at(-1);
  if (last?.stream === stream && last.blockName === blockName && last.executionId===executionId && !last.errorInfo && !errorInfo && stream !== "system") {
    return [...session.logs.slice(-499, -1), { ...last, text: (last.text + text).slice(-200_000) }];
  }
  return [...session.logs.slice(-499), { id: newId(), time: new Date().toLocaleTimeString("pt-BR"), stream, text: text.slice(-200_000), blockName, executionId,errorInfo }];
}

/** A SQL context command changes the running block's scope, preserving pinned peers. */
export function applyExecutionContextChange(session: SessionDocument, blockId: string | undefined, change: ExecutionContextChange | undefined): SessionDocument {
  const block = session.blocks.find(item => item.id === blockId);
  if (!block || block.language !== "sql" || !change?.current || !change.previous || !change.requested_scope) return session;
  const { previous, current, requested_scope: requested } = change;
  if (previous.database === current.database && previous.schema === current.schema && previous.container === current.container) return session;
  const active = completionConnectionScope(session, block);
  // Focus and selection can move while a request is running. Its captured scope
  // must still own this block before a terminal event may change the document.
  if ((requested.connection_id ?? undefined) !== active.connectionId
    || (requested.database ?? undefined) !== active.database
    || (requested.schema ?? undefined) !== active.schema || (requested.container ?? undefined) !== active.container) return session;
  const context = { database: current.database ?? undefined, schema: current.schema ?? undefined, container:current.container ?? undefined };
  const inherits = inheritsSessionScope(block);
  if (!inherits) return { ...session, modified: true, blocks: session.blocks.map(item => item.id === block.id ? { ...item, database_name: context.database, schema: context.schema, container:context.container } : item) };
  const next = { ...session, ...context, modified: true,
    connectionState: session.connectionState ? { ...session.connectionState, scope: context } : undefined };
  next.blocks = session.blocks.map(item => {
    if (inheritsSessionScope(item)) return item;
    const before = completionConnectionScope(session, item), after = completionConnectionScope(next, item);
    return before.database !== after.database || before.schema !== after.schema || before.container !== after.container
      ? { ...item, database_name: before.database ?? previous.database ?? undefined, schema: before.schema, container:before.container } : item;
  });
  return next;
}

export function applyRuntimeEvent(session: SessionDocument, event: RuntimeEvent, automaticTransactions=true): SessionDocument {
  if (!isRuntimeEvent(event)) return session;
  if (event.event === "backend.exited" || event.event === "language.context_updated" || event.event === "result.export_progress" || event.event === "data.import_progress" || event.event === "notifications.delivery_finished") return session;
  if (!eventBelongsToSession(session, event)) return session;
  if (event.event === "connection.recovery") return applyConnectionRecovery(session,event.payload,automaticTransactions);
  if (event.event === "session.ready") return session;
  if (event.event === "namespace.changed") return {...session,variables:event.payload.variables,results:event.payload.results,resultRevision:session.resultRevision+1};
  if (event.event === "session.error") {
    const info=errorInfoFor(event.payload.error,"Runtime indisponível");
    return { ...session, busy: false, currentExecutionId: undefined, currentBlockId: undefined,
      results: [], variables: [], images: [], richOutputs:[], commandExecutions:[], executionOutput:undefined, connection: undefined, connectionRecovery:undefined, connectionState:{...session.connectionState,phase:"error",error:info.message,errorInfo:info},runtimeError: info.message,
      notice: `Runtime desta sessão indisponível: ${info.message}. Salve a análise, feche esta aba e reabra para criar uma nova sessão.`,
      blocks: session.blocks.map((block) => ["running", "queued", "cancelling"].includes(block.status) ? { ...block, results:undefined, transactionState:undefined, connectionRecovery:undefined, executionStartedAt:undefined, status: "failed", error: info.message,errorInfo:info } : {...block,results:undefined,transactionState:undefined,connectionRecovery:undefined,executionStartedAt:undefined}),
      logs: appendLog(session, "stderr", info.message + "\n","",session.currentExecutionId,info) };
  }
  if (event.event === "session.reset") {
    const lastCommands = session.commandExecutions?.at(-1);
    return { ...session, results: [], variables: [], images: [], richOutputs:[], connection: undefined,connectionState:undefined,connectionRecovery:undefined,
      executionOutput: lastCommands ? {executionId:lastCommands.executionId,kind:"commands"} : undefined,
      notice: "Runtime da sessão reiniciado. Variáveis e conexão foram descartadas; reconecte antes de executar SQL.",
      blocks: session.blocks.map((block) => ["running", "queued", "cancelling"].includes(block.status) ? { ...block, results:undefined, transactionState:undefined, connectionRecovery:undefined, executionStartedAt:undefined, status: "cancelled" } : {...block,results:undefined,transactionState:undefined,connectionRecovery:undefined,executionStartedAt:undefined}),
      logs: appendLog(session, "system", `${translate("Sessão reiniciada: namespace e conexão descartados.")}\n`) };
  }
  if (event.event === "execution.started") {
    return { ...session, blocks: session.blocks.map((block) => block.id === session.currentBlockId && ["queued", "running", "cancelling"].includes(block.status) && block.executionStartedAt === undefined
      ? { ...block, status: block.status === "cancelling" ? "cancelling" : "running", executionStartedAt: Date.now() } : block) };
  }
  if (event.event === "execution.output") {
    const running = session.blocks.find((block) => block.status === "running" || block.status === "cancelling");
    return { ...session, logs: appendLog(session, event.payload.stream, event.payload.text, running?.block_name ?? "",event.payload.execution_id) };
  }
  if (event.event === "execution.export_progress") return {...session,notice:`Download: ${rowCount(event.payload.total_rows)} · ${(event.payload.size_bytes/1048576).toFixed(1)} MiB`};
  const payload = event.payload;
  const errorInfo=payload.error_info??(payload.error?errorInfoFor(payload.error):undefined);
  if(payload.connection_recovery){
    const blockId=payload.block_id??session.currentBlockId,block=session.blocks.find(item=>item.id===blockId);
    const scope=block?completionConnectionScope(session,block):{connectionId:session.savedConnectionId,database:session.database,schema:session.schema,container:session.container};
    session=applyConnectionRecovery(session,{...payload.connection_recovery,session_id:session.id,block_id:blockId,
      automatic_transactions:payload.automatic_transactions??(automaticTransactions&&block?.disable_automatic_transactions!==true),
      scope_inherited:payload.scope_inherited??(block?inheritsSessionScope(block):false),
      requested_scope:{connection_id:scope.connectionId,database:scope.database,schema:scope.schema,...(scope.container!==undefined?{container:scope.container}:{})}},automaticTransactions);
  }
  session = applyExecutionContextChange(session, session.currentBlockId, payload.context_change);
  const resultRefs = payload.results ?? [];
  const runningBlock = session.blocks.find(block => block.id === session.currentBlockId);
  const recovered=runningBlock?.connectionRecovery;
  const transactionState=payload.connection_recovery?.phase==="ready" && recovered?.phase==="ready"
    && recovered.recovery_id===payload.connection_recovery.recovery_id ? recovered.transaction_state : payload.transaction_state;
  const commands = payload.command_results ?? [];
  const commandExecution: CommandExecution | undefined = commands.length ? {
    executionId: payload.execution_id, blockId: session.currentBlockId, blockName: runningBlock?.block_name ?? "",
    commands, status: payload.status, durationMs: payload.duration_ms, error: errorInfo?.message??payload.error,errorInfo, hasResults: resultRefs.length > 0,
  } : undefined;
  return { ...session,
    commandExecutions: commandExecution ? [...(session.commandExecutions ?? []).filter(item => item.executionId !== payload.execution_id), commandExecution] : session.commandExecutions,
    executionOutput: payload.rich_outputs?.length ? {executionId:payload.execution_id,kind:"rich"}
      : resultRefs.length && payload.status !== "failed" ? {executionId:payload.execution_id,kind:"results",resultId:resultRefs.at(-1)?.result_id}
      : commands.length ? {executionId:payload.execution_id,kind:"commands"} : session.executionOutput,
    blocks: session.blocks.map(block => block.id === session.currentBlockId ? { ...block, status: payload.status, duration_ms: payload.duration_ms, executionStartedAt: undefined, transactionState, error: errorInfo?.message??payload.error,errorInfo, results: payload.connection_lost ? block.results : payload.results } : block),
    results: payload.connection_lost ? session.results : payload.status === "failed" ? [] : resultRefs.length ? resultRefs : session.results,
    resultRevision: session.resultRevision + (payload.status === "succeeded" ? 1 : 0),
    // Cancelling a queued job does not restart the kernel. session.reset owns namespace invalidation.
    variables: payload.status === "cancelled" || payload.connection_lost ? session.variables : payload.variables ?? session.variables,
    images: payload.status === "cancelled" || payload.connection_lost ? session.images : payload.rich_outputs?.filter((item) => item.type === "image").map(({ data, mime }) => ({ data, mime })) ?? [],
    richOutputs:payload.status === "cancelled" || payload.connection_lost ? session.richOutputs : payload.rich_outputs ?? [],
    notice:payload.export ? (payload.export.cancelled?"Download cancelado.":`Download concluído: ${rowCount(payload.export.total_rows)} · ${payload.export.files.map(f=>f.path).join(", ")}`) : session.notice,
    logs: errorInfo ? appendLog(session, "stderr", errorInfo.message + "\n",runningBlock?.block_name??"",payload.execution_id,errorInfo) : payload.export ? appendLog(session,"system",`Download: ${payload.export.files.map(f=>f.path).join(", ")}\n`,runningBlock?.block_name??"",payload.execution_id) : session.logs,
  };
}

type Completion = { resolve: (value: ExecutionFinished) => void; reject: (error: unknown) => void; sessionId: string; blockId: string };
export interface WorkspaceStorage { getItem(key: string): string | null; setItem(key: string, value: string): void;removeItem?(key:string):void }
const STORAGE_KEY = "datapyn.desktop.documents.v1";
const STORAGE_INDEX_KEY = "datapyn.desktop.documents.v2";
const storageDocumentKey=(id:string)=>`${STORAGE_INDEX_KEY}.${id}`;
export interface WorkspaceControllerOptions {nativePersistence?:boolean;maximizeFirstBlock?:boolean}
export interface NewSessionOptions {inheritConnection?:boolean;sourceSessionId?:string}

function portableChanged(next:SessionDocument,previous:SessionDocument):boolean {
  if(next===previous)return false;
  if(next.extras!==previous.extras||next.savedConnectionId!==previous.savedConnectionId||next.database!==previous.database||next.schema!==previous.schema||next.container!==previous.container||next.blocks.length!==previous.blocks.length)return true;
  if(next.blocks===previous.blocks)return false;
  return next.blocks.some((block,index)=>{
    const before=previous.blocks[index];if(block===before)return false;
    return !before||block.id!==before.id||block.code!==before.code||block.block_name!==before.block_name||block.language!==before.language||block.is_active!==before.is_active||block.height!==before.height||block.collapsed!==before.collapsed||block.connection_id!==before.connection_id||block.database_name!==before.database_name||block.schema!==before.schema||block.container!==before.container||block.sql_parameters!==before.sql_parameters||block.sql_parameters_enabled!==before.sql_parameters_enabled||block.disable_automatic_transactions!==before.disable_automatic_transactions||block.cell_type!==before.cell_type||block.block_key!==before.block_key;
  });
}
function headerChanged(next:SessionDocument,previous:SessionDocument):boolean {
  return next.id!==previous.id||next.title!==previous.title||next.filePath!==previous.filePath||next.modified!==previous.modified||next.focusedBlockId!==previous.focusedBlockId||next.maximizedBlockId!==previous.maximizedBlockId;
}

export class WorkspaceController {
  private state: WorkspaceState;
  private readonly listeners = new Set<() => void>();
  private readonly runtimeSessions = new Set<string>();
  private readonly creatingSessions = new Map<string, Promise<void>>();
  private readonly connectingSessions = new Map<string, {key:string; task?:Promise<ConnectionResponse>}>();
  private readonly recoveringConnections = new Map<string, Promise<void>>();
  private readonly dismissedRecoveries = new Set<string>();
  private readonly closingSessions = new Map<string, Promise<void>>();
  private readonly closedSessions: ClosedSession[] = [];
  private closedSessionBytes = 0;
  private closedHistoryGeneration = 0;
  private closedPlaceholderId?: string;
  /** Credentials for manually configured connections never enter persisted documents. */
  private readonly transientConnections = new Map<string,ConnectionConfig>();
  private readonly transientCredentialIds = new Map<string,{id:string;resolveDatabasePassword:boolean}>();
  private readonly directConnectionTargets = new Set<string>();
  private readonly importingSessions = new Map<string, Promise<ImportedData>>();
  private readonly completions = new Map<string, Completion>();
  private initialization?: Promise<void>;
  private runtimeGeneration = 0;
  private subscribed = false;
  private persistTimer?: ReturnType<typeof setTimeout>;
  private readonly cancelRequests = new Set<string>();
  private readonly periodicTimers = new Map<string, ReturnType<typeof setTimeout>>();
  private readonly pendingSqlReviews = new Map<string, AbortController>();
  private sharedDelimiter = "{{name}}";
  private automaticTransactions = true;
  private maximizeFirstBlock = false;
  private readonly nativeRecords=new Map<string,NativeDocumentRecord>();
  private readonly nativeSources=new Map<string,SessionDocument>();
  private readonly editorViews=new Map<string,Record<string,unknown>>();
  private readonly dirtyBrowserDocuments=new Set<string>();
  private readonly removedBrowserDocuments=new Set<string>();
  private readonly blockOwners=new Map<string,string>();
  private browserMigrationRead=false;
  private editingLocked=false;
  private workspaceIdentity?:string;
  setWorkspaceIdentity(id:string|undefined){if(this.workspaceIdentity!==id){for(const review of this.pendingSqlReviews.values())review.abort();this.recoveringConnections.clear();this.clearClosedSessions();}this.workspaceIdentity=id;}
  private clearClosedSessions(){this.closedHistoryGeneration++;this.closedSessions.length=0;this.closedSessionBytes=0;this.closedPlaceholderId=undefined;if(this.state.closedSessionCount)this.setState({...this.state});}
  setEditingLocked(locked:boolean){this.editingLocked=locked;}
  isEditingLocked(){return this.editingLocked;}
  private unsubscribeEditorViews?:()=>void;
  setSharedDelimiter(delimiter: string) { this.sharedDelimiter = delimiter; }
  setAutomaticTransactions(enabled: boolean) { this.automaticTransactions = enabled !== false; }
  setNewSessionPreferences(preferences:{maximizeFirstBlock:boolean}) {this.maximizeFirstBlock=preferences.maximizeFirstBlock;}
  onQueueFinished?: (session: SessionDocument, success: boolean, completion: QueueCompletion) => void;
  onConfirmSqlExecution?: (review: SqlExecutionReview, signal: AbortSignal) => Promise<boolean>;
  nativeSnapshot():NativeWorkspaceState {
    flushEditorViewStates();
    return {documents:this.state.sessions.map(session=>{
      const cached=this.nativeRecords.get(session.id),source=this.nativeSources.get(session.id),views=this.editorViews.get(session.id);
      if(cached&&source&&!portableChanged(session,source)&&!headerChanged(session,source)&&cached.editorViewState===views){this.nativeSources.set(session.id,session);return cached;}
      const document=cached&&source&&!portableChanged(session,source)?cached.document:encodeDocument(session);
      const ids=session.blocks.map(block=>block.id),blockIds=cached?.blockIds?.length===ids.length&&cached.blockIds.every((id,index)=>id===ids[index])?cached.blockIds:ids;
      const record:NativeDocumentRecord={...cached,title:session.title,filePath:session.filePath,modified:session.modified,sessionId:session.id,document,blockIds,focusedBlockId:session.focusedBlockId,maximizedBlockId:session.maximizedBlockId,editorViewState:views};
      this.nativeRecords.set(session.id,record);this.nativeSources.set(session.id,session);return record;
    }),activeIndex:Math.max(0,this.state.sessions.findIndex(session=>session.id===this.state.activeId))};
  }
  restoreSnapshot(snapshot: {documents?:NativeDocumentRecord[];activeIndex?:number}) {
    if(this.importingSessions.size)throw new Error("Aguarde ou cancele as importações antes de trocar de workspace.");
    if(this.state.sessions.some(s=>s.busy))throw new Error("Aguarde ou cancele as execuções antes de trocar de workspace.");
    this.clearClosedSessions();this.closingSessions.clear();
    for(const timer of this.periodicTimers.values())clearTimeout(timer);this.periodicTimers.clear();
    this.runtimeGeneration++;this.runtimeSessions.clear();this.creatingSessions.clear();this.connectingSessions.clear();this.recoveringConnections.clear();this.transientConnections.clear();this.transientCredentialIds.clear();this.directConnectionTargets.clear();this.cancelRequests.clear();
    this.nativeRecords.clear();this.nativeSources.clear();this.editorViews.clear();
    const seenBlocks=new Set<string>(),seenSessions=new Set<string>();
    const sessions=(snapshot.documents ?? []).map(entry=>{
      const title=typeof entry.title==="string"?entry.title:translate("Análise");
      const s=decodeDocument(entry.document,title,true);s.title=title;s.filePath=typeof entry.filePath==="string"?entry.filePath:undefined;s.modified=entry.modified===true;
      if(entry.sessionId&&/^[A-Za-z0-9_-]{1,128}$/.test(entry.sessionId))s.id=entry.sessionId;
      if(seenSessions.has(s.id))s.id=newId();seenSessions.add(s.id);
      s.blocks=s.blocks.map((block,index)=>{const savedId=entry.blockIds?.[index];if(typeof savedId==="string"&&/^[A-Za-z0-9_-]{1,128}$/.test(savedId)&&!seenBlocks.has(savedId))block={...block,id:savedId};seenBlocks.add(block.id);return block;});
      if(entry.focusedBlockId&&s.blocks.some(block=>block.id===entry.focusedBlockId))s.focusedBlockId=entry.focusedBlockId;
      if(entry.maximizedBlockId&&s.blocks.some(block=>block.id===entry.maximizedBlockId))s.maximizedBlockId=entry.maximizedBlockId;
      if(entry.editorViewState&&typeof entry.editorViewState==="object"){
        const views:Record<string,unknown>={};for(const block of s.blocks){const saved=entry.editorViewState[block.id];if(saved&&restoreEditorViewState(block.id,saved))views[block.id]=saved;}
        if(Object.keys(views).length)this.editorViews.set(s.id,views);
      }
      this.nativeRecords.set(s.id,{...entry,title:s.title,filePath:s.filePath,sessionId:s.id,editorViewState:this.editorViews.get(s.id)});this.nativeSources.set(s.id,s);return s;
    });
    if(!sessions.length)sessions.push(this.applyNewSessionLayout(newSession()));
    this.setState({...this.state,sessions,activeId:sessions[snapshot.activeIndex ?? 0]?.id ?? sessions[0].id},true);
  }

  constructor(private readonly transport: RuntimeTransport, private readonly storage?: WorkspaceStorage,private readonly options:WorkspaceControllerOptions={}) {
    this.maximizeFirstBlock=options.maximizeFirstBlock===true;
    const sessions=[this.applyNewSessionLayout(newSession())];
    this.state = { sessions, activeId: sessions[0].id, runtimeStatus: "connecting", message: "Iniciando runtime Python…", closedSessionCount: 0 };
    this.state.sessions.forEach(session=>{this.dirtyBrowserDocuments.add(session.id);session.blocks.forEach(block=>this.blockOwners.set(block.id,session.id));});
    if(!options.nativePersistence){const snapshot=this.readBrowserSnapshot();if(snapshot?.documents){try{this.restoreSnapshot(snapshot);}catch{/* Preserve the unreadable source without blocking preview startup. */}}}
    this.unsubscribeEditorViews=subscribeEditorViewStates((blockId,view)=>{
      const sessionId=this.blockOwners.get(blockId);if(!sessionId)return;
      const before=this.editorViews.get(sessionId)??{};
      this.editorViews.set(sessionId,{...before,[blockId]:view});this.dirtyBrowserDocuments.add(sessionId);
      this.state={...this.state,documentRevision:(this.state.documentRevision??0)+1};this.listeners.forEach(listener=>listener());
      if(!this.options.nativePersistence&&this.storage){clearTimeout(this.persistTimer);this.persistTimer=setTimeout(()=>this.persist(),500);}
    });
  }

  private readBrowserSnapshot():({sessions?:Array<Record<string,unknown>>}&Partial<NativeWorkspaceState>)|undefined {
    try{
      const index=JSON.parse(this.storage?.getItem(STORAGE_INDEX_KEY)??"null");
      if(index?.version===2&&Array.isArray(index.order)){
        const documents=index.order.map((id:unknown)=>typeof id==="string"?JSON.parse(this.storage?.getItem(storageDocumentKey(id))??"null"):null).filter((record:NativeDocumentRecord|null)=>record?.document);
        return{documents,activeIndex:Math.max(0,documents.findIndex((record:NativeDocumentRecord)=>record.sessionId===index.activeId))};
      }
      const old=JSON.parse(this.storage?.getItem(STORAGE_KEY)??"null");
      if(Array.isArray(old?.sessions))return{documents:old.sessions,activeIndex:old.activeIndex??0,sessions:old.sessions};
    }catch{/* Preserve an unreadable legacy recovery file and allow startup. */}
  }
  /** Read browser recovery only when the native profile has no authoritative state. */
  restoreBrowserDraftMigration():boolean {
    if(this.browserMigrationRead)return false;this.browserMigrationRead=true;
    const saved=this.readBrowserSnapshot();if(!saved?.documents?.length)return false;
    this.restoreSnapshot({documents:saved.documents,activeIndex:saved.activeIndex});return true;
  }
  dispose(){this.runtimeGeneration++;this.clearClosedSessions();this.closingSessions.clear();this.recoveringConnections.clear();for(const review of this.pendingSqlReviews.values())review.abort();this.pendingSqlReviews.clear();this.connectingSessions.clear();this.transientConnections.clear();this.transientCredentialIds.clear();this.directConnectionTargets.clear();this.unsubscribeEditorViews?.();this.unsubscribeEditorViews=undefined;if(this.persistTimer)clearTimeout(this.persistTimer);for(const timer of this.periodicTimers.values())clearTimeout(timer);this.periodicTimers.clear();}

  getSnapshot = () => this.state;
  subscribe = (listener: () => void) => { this.listeners.add(listener); return () => this.listeners.delete(listener); };
  private setState(next: WorkspaceState,restore=false) {
    const previousById=new Map(this.state.sessions.map(session=>[session.id,session]));
    const changed = next.sessions.length !== this.state.sessions.length || next.activeId !== this.state.activeId || next.sessions.some((s,i)=>{
      const before=this.state.sessions[i];if(!before)return true;
      if(s===before)return false;
      return headerChanged(s,before)||portableChanged(s,before);
    });
    if(this.editingLocked && changed && !restore)return;
    next={...next,closedSessionCount:this.closedSessions.length,documentRevision:(this.state.documentRevision ?? 0)+(changed?1:0)};
    this.state = next;
    if(changed){
      for(const session of next.sessions){
        const before=previousById.get(session.id);previousById.delete(session.id);
        if(!before||headerChanged(session,before)||portableChanged(session,before))this.dirtyBrowserDocuments.add(session.id);
        if(before?.blocks!==session.blocks){
          before?.blocks.forEach(block=>this.blockOwners.delete(block.id));
          session.blocks.forEach(block=>this.blockOwners.set(block.id,session.id));
        }
      }
      previousById.forEach(session=>{
        session.blocks.forEach(block=>this.blockOwners.delete(block.id));this.removedBrowserDocuments.add(session.id);this.dirtyBrowserDocuments.delete(session.id);
        this.nativeRecords.delete(session.id);this.nativeSources.delete(session.id);this.editorViews.delete(session.id);
      });
    }
    this.listeners.forEach((listener) => listener());
    if (this.storage && changed&&!this.options.nativePersistence) {
      clearTimeout(this.persistTimer);
      this.persistTimer = setTimeout(() => this.persist(), 500);
    }
  }
  persist() {
    if(this.options.nativePersistence||!this.storage)return;
    if(this.persistTimer){clearTimeout(this.persistTimer);this.persistTimer=undefined;}
    try {
      const snapshot=this.nativeSnapshot();
      for(const record of snapshot.documents){if(!this.dirtyBrowserDocuments.has(record.sessionId!))continue;this.storage.setItem(storageDocumentKey(record.sessionId!),JSON.stringify(record));this.dirtyBrowserDocuments.delete(record.sessionId!);}
      this.storage.setItem(STORAGE_INDEX_KEY,JSON.stringify({version:2,order:snapshot.documents.map(record=>record.sessionId),activeId:this.state.activeId}));
      for(const id of this.removedBrowserDocuments){this.storage.removeItem?.(storageDocumentKey(id));this.removedBrowserDocuments.delete(id);}
    }
    catch {
      // Reporting quota failure must not schedule another failing disk write.
      this.state = { ...this.state, message: "Não foi possível salvar o rascunho local. Salve sua análise como .dpw." };
      this.listeners.forEach((listener) => listener());
    }
  }
  patchSession(id: string, update: (session: SessionDocument) => SessionDocument) {
    this.setState({ ...this.state, sessions: this.state.sessions.map((session) => session.id === id ? update(session) : session) });
  }
  message(message: string) { this.setState({ ...this.state, message }); }
  session(id = this.state.activeId) { return this.state.sessions.find((session) => session.id === id); }
  activate(id: string) {
    if (!this.session(id)) return;
    // The last notice belongs to the tab the user is leaving; a runtime failure belongs to all of them.
    const message = id !== this.state.activeId && this.state.runtimeStatus === "ready" ? "" : this.state.message;
    this.setState({ ...this.state, activeId: id, message });
  }
  focusBlock(sessionId: string, blockId: string) { this.patchSession(sessionId, (session) => session.focusedBlockId === blockId ? session : { ...session, focusedBlockId: blockId }); }
  updateBlock(sessionId: string, id: string, update: Partial<Block>) {
    const scopeChanged=["connection_id","database_name","schema","container","disable_automatic_transactions"].some(key=>Object.hasOwn(update,key));
    this.patchSession(sessionId, (session) => ({ ...session, modified: true, blocks: session.blocks.map((block) => block.id === id ? { ...block, ...update,...(scopeChanged?{connectionRecovery:undefined}:{}) } : block) }));
  }
  renameSession(id: string, title: string) { if (title.trim()) this.patchSession(id, (session) => ({ ...session, title: title.trim(), modified: true })); }
  private applyNewSessionLayout(session:SessionDocument):SessionDocument {
    if(!this.maximizeFirstBlock)return session;
    const first=session.blocks[0];
    return {...session,focusedBlockId:first.id,maximizedBlockId:first.id,blocks:first.collapsed?session.blocks.map((block,index)=>index===0?{...block,collapsed:false}:block):session.blocks};
  }
  private inheritConnection(session:SessionDocument,source:SessionDocument,useFocusedBlock=true,preserveDocumentContext=false):SessionDocument {
    const block=useFocusedBlock?source.blocks.find(item=>item.id===source.focusedBlockId):undefined;
    const scope=block?completionConnectionScope(source,block):{connectionId:source.savedConnectionId,database:source.database,schema:source.schema,container:source.container};
    const pending=source.connectionState;
    const intended=pending && pending.phase!=="ready" && (pending.connectionId || this.directConnectionTargets.has(source.id));
    const routed=block?.connection_id!==undefined && block.connection_id!==(intended?pending?.connectionId:source.savedConnectionId);
    const changing=!routed && pending && pending.phase!=="ready"?pending:undefined;
    const directTarget=changing && this.directConnectionTargets.has(source.id)?this.transientConnections.get(source.id):undefined;
    const connectionId=directTarget?undefined:changing?.connectionId ?? scope.connectionId;
    const config=directTarget ?? (!connectionId?this.transientConnections.get(source.id)??source.connection:undefined);
    if(!connectionId && !config)return session;
    const inheritedDatabase=directTarget?changing?.scope?.database??directTarget.database:changing?.connectionId?changing.scope?.database:scope.database;
    const inheritedSchema=directTarget?changing?.scope?.schema??directTarget.schema:changing?.connectionId?changing.scope?.schema:scope.schema;
    const inheritedContainer=directTarget?changing?.scope?.container??directTarget.container:changing?.connectionId?changing.scope?.container:scope.container;
    const container=preserveDocumentContext?session.container??(session.database===undefined || session.database===inheritedDatabase?inheritedContainer:undefined):inheritedContainer;
    const database=preserveDocumentContext?session.database??inheritedDatabase:inheritedDatabase;
    const schema=preserveDocumentContext?session.schema??(session.database===undefined || session.database===inheritedDatabase?inheritedSchema:undefined):inheritedSchema;
    const sameConnection=!directTarget && connectionId===source.savedConnectionId;
    const name=changing?.name ?? (sameConnection?String(source.extras.connection_name ?? source.connection?.name ?? pending?.name ?? ""):(typeof block?.connection_name==="string"?block.connection_name:undefined));
    if(config){
      this.transientConnections.set(session.id,{...config,database:database??config.database,schema:schema??config.schema,container:container??config.container});
      const credentialId=this.transientCredentialIds.get(source.id);
      if(credentialId)this.transientCredentialIds.set(session.id,credentialId);
    }
    return {...session,savedConnectionId:connectionId,database,schema,container,connectionState:{phase:"preparing",connectionId,name,scope:{database,schema,...(container!==undefined?{container}:{})}},
      extras:{...session.extras,connection_name:name,...(sameConnection?{connection_group:source.extras.connection_group}:{})}};
  }
  private prepareNewSessionConnection(session:SessionDocument) {
    const task=session.savedConnectionId?this.connectSaved(session.id,session.savedConnectionId,String(session.extras.connection_name??""),{database:session.database,schema:session.schema,container:session.container})
      :this.transientConnections.has(session.id)?this.connect(session.id,this.transientConnections.get(session.id)!,this.transientCredentialIds.get(session.id)?.id,this.transientCredentialIds.get(session.id)?.resolveDatabasePassword):undefined;
    if(task)void task.catch(()=>{/* The target tab retains its authentication error and retry controls. */});
  }
  createSession(options:NewSessionOptions={}) {
    let session = this.applyNewSessionLayout(newSession(translate("Análise {number}",{number:this.state.sessions.length + 1})));
    const source=this.session(options.sourceSessionId);
    if(options.inheritConnection!==false && source)session=this.inheritConnection(session,source);
    this.setState({ ...this.state, sessions: [...this.state.sessions, session], activeId: session.id });
    this.prepareNewSessionConnection(session);
    return session;
  }
  importDocument(document: unknown, title: string, path?: string,options:NewSessionOptions={}) {
    let session = this.applyNewSessionLayout(decodeDocument(document, title)); session.filePath = path;
    const source=this.session(options.sourceSessionId);
    if(options.inheritConnection && source && !session.savedConnectionId && !session.extras.connection_name)session=this.inheritConnection(session,source,true,true);
    this.setState({ ...this.state, sessions: [...this.state.sessions, session], activeId: session.id });
    if(options.inheritConnection)this.prepareNewSessionConnection(session);
    this.message(`Aberto: ${title}`);
    return session;
  }
  importDocuments(input: unknown, title: string, path?: string) {
    const outer = object(input), document = "document" in outer ? object(outer.document) : outer;
    const tabs = document.tabs ?? document.sessions;
    if (!Array.isArray(tabs)) return [this.importDocument(document,title,path)];
    return tabs.map((tab,index) => this.importDocument(tab, String(object(tab).title ?? `${title} ${index+1}`)));
  }
  /** One import per kernel; other tabs and the editor stay responsive. */
  importData(sessionId: string, path: string, settings: ImportDataSettings = {}): Promise<ImportedData> {
    if(this.editingLocked)return Promise.reject(new Error("Aguarde a troca de workspace antes de importar."));
    const previous=this.importingSessions.get(sessionId), generation=this.runtimeGeneration;
    const task=(async()=>{
      if(previous)await previous.catch(()=>{});
      const session=this.session(sessionId);
      if(!session||generation!==this.runtimeGeneration)throw new Error("A aba foi encerrada durante a importação.");
      if(this.closingSessions.has(sessionId))throw new Error("A aba está sendo encerrada.");
      if(session.busy)throw new Error("Aguarde a execução antes de importar dados nesta aba.");
      const operationId=newId(), options={delimiter:null,...settings.options};
      const current=()=>generation===this.runtimeGeneration&&this.session(sessionId)?.dataImport?.operationId===operationId;
      this.patchSession(sessionId,s=>({...s,dataImport:{operationId,path,phase:"preparing",current:0,total:0}}));
      try {
        await this.ensureSession(sessionId);
        if(!current())throw new Error("A aba foi encerrada durante a importação.");
        if(this.session(sessionId)?.dataImport?.phase==="cancelling")throw new Error("Import cancelled");
        this.patchSession(sessionId,s=>({...s,dataImport:{...s.dataImport!,phase:"reading"}}));
        const imported=await this.transport.request<ImportedData>("data.import",{session_id:sessionId,operation_id:operationId,path,variable_name:settings.variableName,overwrite:settings.overwrite,options});
        if(!current())throw new Error("A aba foi encerrada durante a importação.");
        const code=importedDataCode(path,imported.result.variable_name,imported.options ?? options);
        this.patchSession(sessionId,s=>({...s,dataImport:undefined,results:[...s.results.filter(result=>result.result_id!==imported.result.result_id),imported.result],variables:imported.variables,resultRevision:s.resultRevision+1,executionOutput:undefined,
          ...(settings.addBlock===false?{}:{blocks:[...s.blocks,newBlock("python",code)],modified:true})}));
        return {...imported,code};
      } catch(failure) {
        if(current())this.patchSession(sessionId,s=>({...s,dataImport:{...s.dataImport!,phase:/\bimport cancelled\b/i.test(errorText(failure))?"cancelled":"error",error:errorText(failure)}}));
        throw failure;
      }
    })();
    const tracked=task.finally(()=>{if(this.importingSessions.get(sessionId)===tracked)this.importingSessions.delete(sessionId);});
    this.importingSessions.set(sessionId,tracked);return tracked;
  }
  async cancelImport(sessionId: string) {
    const state=this.session(sessionId)?.dataImport;
    if(!dataImportPending(state)||!state||state.phase==="cancelling")return;
    this.patchSession(sessionId,s=>({...s,dataImport:{...state,phase:"cancelling"}}));
    if(state.phase==="preparing")return;
    try {await this.transport.request("data.import_cancel",{session_id:sessionId,operation_id:state.operationId});}
    catch(failure){this.patchSession(sessionId,s=>s.dataImport?.operationId===state.operationId?{...s,dataImport:{...s.dataImport,phase:state.phase,error:errorText(failure)}}:s);throw failure;}
  }
  clearImportStatus(sessionId: string) {this.patchSession(sessionId,s=>dataImportPending(s.dataImport)?s:{...s,dataImport:undefined});}
  duplicateSession(id: string) {
    const original = this.session(id); if (!original) return;
    const title = translate("{name} (cópia)",{name:original.title});
    const copy = this.importDocument(encodeDocument(original),title);
    this.patchSession(copy.id,s=>({...this.inheritConnection(s,original,false),title,modified:true}));
    this.prepareNewSessionConnection(this.session(copy.id)!);return this.session(copy.id);
  }
  saved(id: string, path: string, savedDocument: Record<string, unknown>) {
    this.patchSession(id, (session) => ({ ...session, filePath: path, title: path.split(/[\\/]/).at(-1) ?? session.title,
      modified: JSON.stringify(encodeDocument(session)) !== JSON.stringify(savedDocument) }));
    this.message(this.session(id)?.modified ? `Arquivo salvo; há alterações mais recentes ainda não salvas: ${path}` : `Salvo: ${path}`);
  }
  addBlock(sessionId: string, language: Language = "sql", code = "", afterId?: string) {
    const block = newBlock(language, code);
    this.patchSession(sessionId, (session) => {
      const blocks = [...session.blocks];
      const index = afterId ? blocks.findIndex((item) => item.id === afterId) + 1 : blocks.length;
      blocks.splice(index < 0 ? blocks.length : index, 0, block);
      return { ...session, blocks, focusedBlockId: block.id, modified: true };
    });
    return block;
  }
  removeBlock(sessionId: string, blockId: string) {
    this.patchSession(sessionId, (session) => {
      if (session.busy) return session;
      let blocks = session.blocks.filter((block) => block.id !== blockId);
      if (!blocks.length) blocks = [newBlock()];
      return { ...session, blocks, focusedBlockId: session.focusedBlockId === blockId ? blocks[0].id : session.focusedBlockId, modified: true };
    });
  }
  moveBlock(sessionId: string, blockId: string, direction: -1 | 1) {
    this.patchSession(sessionId, (session) => {
      if (session.busy) return session;
      const blocks = [...session.blocks], index = blocks.findIndex((block) => block.id === blockId), target = index + direction;
      if (index < 0 || target < 0 || target >= blocks.length) return session;
      [blocks[index], blocks[target]] = [blocks[target], blocks[index]];
      return { ...session, blocks, modified: true };
    });
  }
  closeSession(id: string, options: {remember?: boolean} = {}): Promise<void> {
    const pending=this.closingSessions.get(id);if(pending)return pending;
    const generation=this.runtimeGeneration,identity=this.workspaceIdentity,historyGeneration=this.closedHistoryGeneration;
    const task=Promise.resolve().then(()=>{
      if(generation===this.runtimeGeneration&&identity===this.workspaceIdentity&&historyGeneration===this.closedHistoryGeneration)return this.closeSessionOnce(id,options);
    }).finally(()=>{if(this.closingSessions.get(id)===task)this.closingSessions.delete(id);});
    this.closingSessions.set(id,task);return task;
  }
  private async closeSessionOnce(id: string, options: {remember?: boolean}) {
    if(this.editingLocked)throw new Error("Aguarde a troca de workspace antes de fechar esta aba.");
    if(!this.session(id))return;
    if(this.importingSessions.has(id))throw new Error("Aguarde ou cancele a importação antes de fechar esta aba.");
    if (this.session(id)?.busy) throw new Error("Cancele a execução antes de fechar esta aba.");
    const generation=this.runtimeGeneration,identity=this.workspaceIdentity,historyGeneration=this.closedHistoryGeneration;
    this.stopPeriodic(id);
    if (this.runtimeSessions.has(id)) await this.transport.request("session.close", { session_id: id });
    if(generation!==this.runtimeGeneration||identity!==this.workspaceIdentity||historyGeneration!==this.closedHistoryGeneration||!this.session(id))return;
    // Edits can still arrive while the kernel is shutting down. Capture the
    // latest document and cursor just before removing it, not at the click.
    flushEditorViewStates();
    const current=this.session(id)!;
    if(options.remember!==false){
      const pending=current.connectionState?.phase!=="ready"?current.connectionState:undefined;
      const directTarget=Boolean(pending&&this.directConnectionTargets.has(id));
      const intended=directTarget?undefined:pending?.connectionId;
      const directConfig=directTarget?this.transientConnections.get(id):undefined;
      const document=encodeDocument(intended||directTarget?{...current,savedConnectionId:intended,
        database:pending?.scope?.database??directConfig?.database??(intended===current.savedConnectionId?current.database:undefined),
        schema:pending?.scope?.schema??directConfig?.schema??(intended===current.savedConnectionId?current.schema:undefined),
        container:pending?.scope?.container??directConfig?.container??(intended===current.savedConnectionId?current.container:undefined),
        extras:{...current.extras,connection_name:pending?.name??(intended===current.savedConnectionId?current.extras.connection_name:undefined),
          connection_group:!directTarget&&intended===current.savedConnectionId?current.extras.connection_group:undefined}}:current);
      const record:NativeDocumentRecord={title:current.title,filePath:current.filePath,modified:current.modified,document,
        blockIds:current.blocks.map(block=>block.id),focusedBlockId:current.focusedBlockId,
        maximizedBlockId:current.maximizedBlockId,editorViewState:this.editorViews.get(id)};
      const snapshot=JSON.stringify(record);
      this.closedSessions.push({snapshot,index:this.state.sessions.findIndex(session=>session.id===id),reconnectRequired:directTarget||(!intended&&!current.savedConnectionId&&Boolean(current.connection||this.transientConnections.has(id)))});
      this.closedSessionBytes+=snapshot.length*2;
      // Always retain the newest tab, including an unusually large script.
      while(this.closedSessions.length>1&&(this.closedSessions.length>CLOSED_SESSION_LIMIT||this.closedSessionBytes>CLOSED_SESSION_BYTES))this.closedSessionBytes-=this.closedSessions.shift()!.snapshot.length*2;
    }
    this.connectingSessions.delete(id);
    this.transientConnections.delete(id);
    this.transientCredentialIds.delete(id);
    this.directConnectionTargets.delete(id);
    this.runtimeSessions.delete(id);
    let sessions = this.state.sessions.filter((session) => session.id !== id);
    if (!sessions.length) {sessions = [this.applyNewSessionLayout(newSession())];this.closedPlaceholderId=sessions[0].id;}
    this.setState({ ...this.state, sessions, activeId: this.state.activeId === id ? sessions[0].id : this.state.activeId });
  }
  reopenClosedSession(): SessionDocument | undefined {
    if(this.editingLocked)return;
    const entry=this.closedSessions.at(-1);if(!entry)return;
    const record=JSON.parse(entry.snapshot) as NativeDocumentRecord;
    const session=decodeDocument(record.document,record.title);
    session.title=record.title;session.filePath=record.filePath;session.modified=record.modified===true;
    const remap=(id:string|undefined)=>session.blocks[record.blockIds?.indexOf(id??"")??-1]?.id;
    session.focusedBlockId=remap(record.focusedBlockId)??session.blocks[0].id;
    session.maximizedBlockId=remap(record.maximizedBlockId);
    const views:Record<string,unknown>={};
    for(const [oldId,view] of Object.entries(record.editorViewState??{})){
      const id=remap(oldId);if(id&&restoreEditorViewState(id,view))views[id]=view;
    }
    this.closedSessions.pop();this.closedSessionBytes-=entry.snapshot.length*2;
    let sessions=[...this.state.sessions];
    const placeholder=sessions.length===1&&sessions[0].id===this.closedPlaceholderId?sessions[0]:undefined;
    if(placeholder&&!placeholder.modified&&!placeholder.busy&&!placeholder.filePath&&!placeholder.connection&&!placeholder.savedConnectionId&&!placeholder.connectionState?.connectionId&&!this.connectingSessions.has(placeholder.id)&&!this.transientConnections.has(placeholder.id)&&!placeholder.periodicSeconds&&!placeholder.results.length&&!placeholder.variables.length&&!placeholder.logs.length&&placeholder.blocks.length===1&&!placeholder.blocks[0].code&&!dataImportPending(placeholder.dataImport)){
      sessions=[];
      // The automatic empty tab may already have a kernel/editor. Removing its
      // chrome must release those too; a pending session.create cleans up late.
      placeholder.blocks.forEach(block=>disposeModel(block.id));
      this.connectingSessions.delete(placeholder.id);
      if(this.runtimeSessions.delete(placeholder.id))void this.transport.request("session.close",{session_id:placeholder.id}).catch(error=>this.message(errorText(error)));
    }
    this.closedPlaceholderId=undefined;
    sessions.splice(Math.min(entry.index,sessions.length),0,session);
    if(Object.keys(views).length)this.editorViews.set(session.id,views);
    if(entry.reconnectRequired)session.notice="Aba recuperada. Reconecte ao banco antes de executar SQL.";
    this.setState({...this.state,sessions,activeId:session.id});
    this.prepareNewSessionConnection(session);
    return session;
  }
  reorderBlock(sessionId: string, blockId: string, beforeId: string) {
    this.patchSession(sessionId, session => {
      if (session.busy || blockId === beforeId) return session;
      const source = session.blocks.find(b => b.id === blockId); if (!source) return session;
      const blocks = session.blocks.filter(b => b.id !== blockId), index = blocks.findIndex(b => b.id === beforeId);
      blocks.splice(index < 0 ? blocks.length : index, 0, source);
      return { ...session, blocks, modified: true };
    });
  }
  duplicateBlock(sessionId: string, blockId: string) {
    const source = this.session(sessionId)?.blocks.find(b => b.id === blockId); if (!source) return;
    const copy = this.addBlock(sessionId, source.language, source.code, blockId);
    const { id: _id, status: _status, error: _error, errorInfo: _errorInfo, duration_ms: _duration, executionStartedAt: _startedAt, transactionState: _transactionState, connectionRecovery: _connectionRecovery, results: _results, ...definition } = source;
    this.updateBlock(sessionId, copy.id, { ...definition, block_key: copy.id, block_name: source.block_name ? `${source.block_name}_copy` : "" });
    return copy;
  }
  maximizeBlock(sessionId: string, blockId?: string) { this.patchSession(sessionId, s => ({ ...s, maximizedBlockId: s.maximizedBlockId === blockId ? undefined : blockId })); }
  connectSaved(sessionId: string, connectionId: string, name?: string,scope:{database?:string;schema?:string;container?:string}={}) {
    return this.establishConnection(sessionId, {key:connectionId,name,connectionId}, {connection_id:connectionId,...(scope.database!==undefined?{database:scope.database}:{}),...(scope.schema!==undefined?{schema:scope.schema}:{}),...(scope.container!==undefined?{container:scope.container}:{})});
  }
  /** Recover one physical connection without replacing the tab's Python kernel. */
  recoverConnection(sessionId:string,blockId?:string,acknowledgeStateLoss=false,expectedRecoveryId?:string):Promise<void> {
    const session=this.session(sessionId),block=blockId?session?.blocks.find(item=>item.id===blockId):undefined;
    if(!session || blockId && !block)return Promise.reject(new Error("Aba ou bloco encerrado."));
    if(this.editingLocked || session.busy || this.importingSessions.has(sessionId) || this.closingSessions.has(sessionId))return Promise.reject(new Error("Aguarde a operação atual antes de reconectar."));
    if(acknowledgeStateLoss&&expectedRecoveryId&&activeConnectionRecovery(session,block,this.automaticTransactions)?.recovery_id!==expectedRecoveryId)return Promise.reject(new Error("A conexão mudou. Revise novamente antes de reconectar."));
    const scope=block?completionConnectionScope(session,block):{connectionId:session.savedConnectionId,database:session.database,schema:session.schema,container:session.container};
    const params={session_id:sessionId,block_id:blockId,scope_inherited:block?inheritsSessionScope(block):false,
      automatic_transactions:this.automaticTransactions && block?.disable_automatic_transactions!==true,
      connection_id:scope.connectionId,database:scope.database,schema:scope.schema,...(scope.container!==undefined?{container:scope.container}:{}),acknowledge_state_loss:acknowledgeStateLoss};
    const fingerprint=JSON.stringify(params),pending=this.recoveringConnections.get(fingerprint);if(pending)return pending;
    const generation=this.runtimeGeneration,identity=this.workspaceIdentity,historyGeneration=this.closedHistoryGeneration;
    const fallback:ConnectionRecoveryState={...params,requested_scope:{connection_id:scope.connectionId,database:scope.database,schema:scope.schema,...(scope.container!==undefined?{container:scope.container}:{})},phase:"recovering",recovery_id:newId()};
    const current=()=>{
      const owner=this.session(sessionId),target=blockId?owner?.blocks.find(item=>item.id===blockId):undefined;
      return generation===this.runtimeGeneration&&identity===this.workspaceIdentity&&historyGeneration===this.closedHistoryGeneration&&!this.closingSessions.has(sessionId)&&owner&&(!blockId||target)&&recoveryMatches(owner,target,fallback,this.automaticTransactions)?owner:undefined;
    };
    const task=(async()=>{
      this.patchSession(sessionId,s=>applyConnectionRecovery(s,fallback,this.automaticTransactions));
      try {
        await this.ensureSession(sessionId);if(!current())return;
        const response=await this.transport.request<unknown>("connection.recover",params);
        if(!current())return;
        const result=response && typeof response==="object"?response as {recovery?:unknown;connection_recovery?:unknown}:undefined;
        const outcome=isConnectionRecoveryOutcome(response)?response:isConnectionRecoveryOutcome(result?.connection_recovery)?result.connection_recovery:isConnectionRecoveryOutcome(result?.recovery)?result.recovery:undefined;
        const recovery=isConnectionRecoveryState(outcome)?outcome:outcome?{...fallback,...outcome}:undefined;
        if(recovery&&!this.dismissedRecoveries.has(recovery.recovery_id))this.patchSession(sessionId,s=>applyConnectionRecovery(s,recovery,this.automaticTransactions,fallback.recovery_id));
      }catch(error){
        const owner=current();if(owner){const target=blockId?owner.blocks.find(item=>item.id===blockId):undefined,previous=activeConnectionRecovery(owner,target,this.automaticTransactions);
          this.patchSession(sessionId,s=>applyConnectionRecovery(s,{...fallback,...previous,phase:"error",error:errorText(error)},this.automaticTransactions));}
        throw error;
      }
    })().finally(()=>{if(this.recoveringConnections.get(fingerprint)===task)this.recoveringConnections.delete(fingerprint);});
    this.recoveringConnections.set(fingerprint,task);return task;
  }
  dismissConnectionRecovery(sessionId:string,blockId?:string) {
    const session=this.session(sessionId),recovery=blockId?session?.blocks.find(block=>block.id===blockId)?.connectionRecovery:session?.connectionRecovery;
    if(recovery?.phase!=="ready")return;
    this.dismissedRecoveries.add(recovery.recovery_id);while(this.dismissedRecoveries.size>64)this.dismissedRecoveries.delete(this.dismissedRecoveries.values().next().value!);
    this.patchSession(sessionId,s=>blockId?{...s,blocks:s.blocks.map(block=>block.id===blockId&&block.connectionRecovery?.phase==="ready"?{...block,connectionRecovery:undefined}:block)}:s.connectionRecovery?.phase==="ready"?{...s,connectionRecovery:undefined}:s);
  }
  private establishConnection(sessionId:string,target:{key:string;name?:string;connectionId?:string},params:Record<string,unknown>,fallback?:ConnectionConfig):Promise<ConnectionResponse> {
    const session=this.session(sessionId);
    if(!session)return Promise.reject(new Error("Aba encerrada."));
    if(this.closingSessions.has(sessionId))return Promise.reject(new Error("A aba está sendo encerrada."));
    if(session.busy||this.importingSessions.has(sessionId))return Promise.reject(new Error("Aguarde a execução ou importação para trocar a conexão."));
    const pending=this.connectingSessions.get(sessionId);
    if(pending)return pending.key===target.key ? pending.task! : Promise.reject(new Error("Uma conexão já está em andamento nesta aba."));
    const generation=this.runtimeGeneration,operation:{key:string;task?:Promise<ConnectionResponse>}={key:target.key};
    if(target.connectionId){this.directConnectionTargets.delete(sessionId);this.transientConnections.delete(sessionId);this.transientCredentialIds.delete(sessionId);}
    else if(fallback){
      this.directConnectionTargets.add(sessionId);this.transientConnections.set(sessionId,{...fallback});
      if(typeof params.credential_connection_id==="string")this.transientCredentialIds.set(sessionId,{id:params.credential_connection_id,resolveDatabasePassword:params.resolve_database_password!==false});
      else this.transientCredentialIds.delete(sessionId);
    }
    const scopeParams=target.connectionId?params:{...fallback,...params};
    const scope={...(typeof scopeParams.database==="string"?{database:scopeParams.database}:{}),...(typeof scopeParams.schema==="string"?{schema:scopeParams.schema}:{}),...(typeof scopeParams.container==="string"?{container:scopeParams.container}:{})};
    const targetState={name:target.name,connectionId:target.connectionId,...(Object.keys(scope).length?{scope}:{})};
    this.connectingSessions.set(sessionId,operation);
    const current=()=>generation===this.runtimeGeneration&&this.connectingSessions.get(sessionId)===operation&&Boolean(this.session(sessionId));
    this.patchSession(sessionId,s=>({...s,connectionState:{phase:"preparing",...targetState}}));
    operation.task=(async()=>{
      try {
        await this.ensureSession(sessionId);
        if(!current())throw new Error("A conexão foi interrompida.");
        this.patchSession(sessionId,s=>({...s,connectionState:{phase:"connecting",...targetState}}));
        let response:ConnectionResponse|undefined;
        for(let attempt=0;attempt<3;attempt++){
          if(!current()||this.closingSessions.has(sessionId))throw new Error("A conexão foi interrompida.");
          try{response=await this.transport.request<ConnectionResponse>("connection.connect",{session_id:sessionId,...params});break;}
          catch(error){
            // Backend classification is intentionally narrow. Never retry a
            // login, certificate/host-key decision or user cancellation here.
            if(attempt===2 || !(error instanceof RuntimeRequestError) || error.code!=="connection_unavailable" || error.details?.retryable!==true)throw error;
            await new Promise<void>(resolve=>setTimeout(resolve,attempt===0?300:800));
          }
        }
        if(!response)throw new Error("A conexão não foi estabelecida.");
        if(!current())throw new Error("A conexão foi interrompida.");
        const config=response.config??response.connection??fallback;
        const safeConfig=config?connectionMetadata(config):undefined;
        if(target.connectionId)this.transientConnections.delete(sessionId);
        else if(config)this.transientConnections.set(sessionId,{...fallback??config});
        this.patchSession(sessionId,s=>({...s,savedConnectionId:target.connectionId,connection:config?{...safeConfig,name:(fallback?fallback.name:target.name)||config.name,database:response.database??config.database,schema:response.schema??config.schema,container:response.container??config.container} as ConnectionConfig:undefined,
          database:response.database??config?.database,schema:response.schema??config?.schema,container:response.container??config?.container,notice:undefined,connectionRecovery:undefined,
          connectionState:{...targetState,phase:"ready",name:target.name??config?.name,...(!target.connectionId?{scope:{database:response.database??config?.database,schema:response.schema??config?.schema,...((response.container??config?.container)!==undefined?{container:response.container??config?.container}:{})}}:{})},
          extras:target.connectionId?s.extras:{...s.extras,connection_name:undefined,connection_group:undefined}}));
        return response;
      }catch(error){
        if(current()){const info=errorInfoFor(error,"Falha ao abrir a conexão");this.patchSession(sessionId,s=>({...s,connection:undefined,connectionState:{phase:"error",...targetState,error:info.message,errorInfo:info}}));}
        throw error;
      }finally{if(this.connectingSessions.get(sessionId)===operation)this.connectingSessions.delete(sessionId);}
    })();
    return operation.task;
  }
  async prepareSession(sessionId:string) {
    await this.ensureSession(sessionId);
    const pending=this.connectingSessions.get(sessionId);if(pending){await pending.task;return;}
    const session=this.session(sessionId);
    if(session?.connectionState?.phase==="error")throw new Error(session.connectionState.error);
    if(session?.savedConnectionId&&!session.connection){
      const {database,schema,container}=session;
      // Apply restored focus before authentication, not just in the frontend.
      await this.connectSaved(sessionId,session.savedConnectionId,String(session.extras.connection_name??""),{database,schema,...(container!==undefined?{container}:{})});
    }else if(session && !session.connection && this.transientConnections.has(sessionId)){
      const config=this.transientConnections.get(sessionId)!;
      await this.connect(sessionId,{...config,database:session.database??config.database,schema:session.schema??config.schema,container:session.container??config.container},this.transientCredentialIds.get(sessionId)?.id,this.transientCredentialIds.get(sessionId)?.resolveDatabasePassword);
    }
  }
  async disconnect(sessionId: string) {
    if(this.importingSessions.has(sessionId))throw new Error("Aguarde a importação antes de desconectar.");
    if (this.session(sessionId)?.busy) throw new Error("Aguarde a execução antes de desconectar.");
    if(this.connectingSessions.has(sessionId))throw new Error("Aguarde a conexão antes de desconectar.");
    await this.ensureSession(sessionId); await this.transport.request("connection.disconnect", { session_id: sessionId });
    this.transientConnections.delete(sessionId);
    this.transientCredentialIds.delete(sessionId);
    this.directConnectionTargets.delete(sessionId);
    this.patchSession(sessionId, s => ({ ...s, connection: undefined, connectionState:undefined,connectionRecovery:undefined,blocks:s.blocks.map(block=>({...block,connectionRecovery:undefined})),savedConnectionId: undefined, database: undefined, schema: undefined,container:undefined,extras:{...s.extras,connection_name:undefined,connection_group:undefined} }));
  }
  setContext(sessionId: string, context: { database?: string; schema?: string; container?: string }, blockId?: string) {
    if (blockId) { this.updateBlock(sessionId, blockId, { database_name: context.database, schema: context.schema, container:context.container }); return; }
    this.patchSession(sessionId, s => ({ ...s, ...context,modified:true }));
  }
  async startPeriodic(sessionId: string, seconds: number) {
    if (!Number.isFinite(seconds) || seconds < 1) throw new Error("Informe um intervalo de pelo menos um segundo.");
    this.stopPeriodic(sessionId);
    this.patchSession(sessionId, s => ({ ...s, periodicSeconds: seconds }));
    await this.runAll(sessionId);
  }
  stopPeriodic(sessionId: string) {
    clearTimeout(this.periodicTimers.get(sessionId)); this.periodicTimers.delete(sessionId);
    this.patchSession(sessionId, s => ({ ...s, periodicSeconds: undefined }));
  }
  private schedulePeriodic(sessionId: string) {
    clearTimeout(this.periodicTimers.get(sessionId));
    const seconds = this.session(sessionId)?.periodicSeconds; if (!seconds) return;
    this.periodicTimers.set(sessionId, setTimeout(() => {
      if (!this.session(sessionId)?.periodicSeconds) return;
      if (this.session(sessionId)?.busy||this.importingSessions.has(sessionId)) { this.schedulePeriodic(sessionId); return; }
      void this.runAll(sessionId).catch(error => { this.message(errorText(error)); this.stopPeriodic(sessionId); });
    }, seconds * 1000));
  }
  initialize() {
    if (!this.initialization) this.initialization = (async () => {
      const generation = this.runtimeGeneration;
      try {
        if (!this.subscribed) { await this.transport.subscribe((event) => this.onRuntimeEvent(event)); this.subscribed = true; }
        const runtimeInfo = await this.transport.request<RuntimeInfo>("system.info");
        if (generation !== this.runtimeGeneration) return;
        if (runtimeInfo.protocol_version !== 1) throw new Error("Versão incompatível do protocolo Python.");
        this.setState({ ...this.state, runtimeStatus: "ready", runtimeInfo, message: `Python ${runtimeInfo.python_version} pronto` });
      } catch (error) { if (generation === this.runtimeGeneration) this.setState({ ...this.state, runtimeStatus: "unavailable", message: errorText(error) }); }
    })();
    return this.initialization;
  }
  async retryRuntime() {
    if(this.importingSessions.size)throw new Error("Aguarde a importação antes de reiniciar o runtime.");
    if (this.state.sessions.some((session) => session.busy)) throw new Error("Aguarde a execução antes de reiniciar o runtime.");
    this.initialization = undefined;
    this.setState({ ...this.state, runtimeStatus: "connecting", message: "Reconectando ao runtime Python…" });
    await this.initialize();
  }
  ensureSession(sessionId: string): Promise<void> {
    const pending = this.creatingSessions.get(sessionId); if (pending) return pending;
    const creating = this.createRuntimeSession(sessionId).finally(() => {if(this.creatingSessions.get(sessionId)===creating)this.creatingSessions.delete(sessionId);});
    this.creatingSessions.set(sessionId, creating);
    return creating;
  }
  private async createRuntimeSession(sessionId: string) {
    const generation=this.runtimeGeneration,current=()=>generation===this.runtimeGeneration&&Boolean(this.session(sessionId));
    if(!this.runtimeSessions.has(sessionId)&&!this.connectingSessions.has(sessionId))this.patchSession(sessionId,s=>({...s,connectionState:{phase:"preparing"}}));
    try {
      await this.initialize();
      if(!current())throw new Error("A aba foi encerrada durante a preparação.");
      if (this.state.runtimeStatus !== "ready") throw new Error(this.state.message);
      if (this.session(sessionId)?.runtimeError) throw new Error(this.session(sessionId)!.notice ?? this.session(sessionId)!.runtimeError);
      if (this.runtimeSessions.has(sessionId)) return;
      await this.transport.request("session.create", { session_id: sessionId });
      if(!current()){
        if(generation===this.runtimeGeneration)void this.transport.request("session.close",{session_id:sessionId}).catch(()=>{});
        throw new Error("A aba foi encerrada durante a preparação.");
      }
      this.runtimeSessions.add(sessionId);
      if (this.session(sessionId)?.runtimeError) throw new Error(this.session(sessionId)!.notice ?? this.session(sessionId)!.runtimeError);
      if(!this.connectingSessions.has(sessionId))this.patchSession(sessionId,s=>({...s,connectionState:{phase:"ready"}}));
    }catch(error){
      if(current()&&!this.connectingSessions.has(sessionId))this.patchSession(sessionId,s=>({...s,connectionState:{phase:"error",error:errorText(error)}}));
      throw error;
    }
  }
  async connect(sessionId: string, config: ConnectionConfig, credentialConnectionId?:string,resolveDatabasePassword=true) {
    await this.establishConnection(sessionId,{key:newId(),name:config.name||config.database||config.db_type},{config,...(credentialConnectionId?{credential_connection_id:credentialConnectionId,resolve_database_password:resolveDatabasePassword}:{})},config);
    this.message(`Conectado: ${config.name || config.database || config.db_type}`);
  }
  async schema(sessionId: string): Promise<Record<string, unknown>> {
    await this.ensureSession(sessionId);
    return this.transport.request("schema.get", { session_id: sessionId });
  }
  async runBlock(sessionId: string, blockId: string, selection?: string, advance = false) {
    const session = this.session(sessionId), block = session?.blocks.find((item) => item.id === blockId);
    if (!session || !block) return;
    // Capture before awaiting: blur and advancing focus must not change what runs.
    const code = selection ?? selectedCode(blockId, block.code) ?? block.code;
    const completed = await this.runQueue(sessionId, [{ ...block, code }]);
    if (advance && completed && completed.status !== "cancelled") {
      const latest = this.session(sessionId); if (!latest) return;
      const index = latest.blocks.findIndex((item) => item.id === blockId);
      const next = latest.blocks[index + 1] ?? this.addBlock(sessionId, block.language);
      this.focusBlock(sessionId, next.id);
    }
  }
  async runAll(sessionId: string) {
    const session = this.session(sessionId); if (!session) return;
    const queue = session.blocks.filter((block) => block.is_active && block.code.trim()).map((block) => ({ ...block }));
    await this.runQueue(sessionId, queue);
  }
  async runToFile(sessionId:string,blockId:string,exportOptions:{path:string;format:"csv"|"parquet";options?:Record<string,unknown>},selection?:string) {
    const block=this.session(sessionId)?.blocks.find(b=>b.id === blockId);
    if(!block || block.language !== "sql")throw new Error("O download direto requer um bloco SQL.");
    return this.runQueue(sessionId,[{...block,code:selection ?? block.code,export:exportOptions}]);
  }
  private async runQueue(sessionId: string, queue: Block[]) {
    if(this.closingSessions.has(sessionId))throw new Error("A aba está sendo encerrada.");
    if(this.importingSessions.has(sessionId))throw new Error("Aguarde a importação antes de executar nesta aba.");
    const workspaceId = this.workspaceIdentity;
    const session = this.session(sessionId);
    if (session?.runtimeError) throw new Error(session.notice ?? session.runtimeError);
    if(session?.connectionState?.phase==="preparing"||session?.connectionState?.phase==="connecting")throw new Error("Aguarde a conexão antes de executar.");
    if(session?.connectionState?.phase==="error"&&queue.some(block=>block.language==="sql"&&!block.connection_id))throw new Error(session.connectionState.error??"A conexão não foi estabelecida.");
    if (this.session(sessionId)?.busy) throw new Error("Esta aba já tem uma execução em andamento.");
    const runnable = queue.filter((block) => block.code.trim() && (!block.cell_type || block.cell_type === "code"));
    if(session && runnable.some(block=>activeConnectionRecovery(session,session.blocks.find(item=>item.id===block.id),this.automaticTransactions)?.phase==="recovering"))throw new Error("A conexão deste bloco está sendo recuperada.");
    if(session && runnable.some(block=>activeConnectionRecovery(session,session.blocks.find(item=>item.id===block.id),this.automaticTransactions)?.acknowledgement_required))throw new Error("Revise e confirme a reconexão deste bloco antes de executar.");
    if (!runnable.length) { this.message("Escreva código no bloco antes de executar."); return; }
    this.cancelRequests.delete(sessionId);
    this.patchSession(sessionId, (session) => ({ ...session, busy: true, executionStartedAt: undefined, notice: undefined,
      blocks: session.blocks.map((block) => runnable.some((item) => item.id === block.id) ? { ...block, status: "queued", error: undefined,errorInfo:undefined, duration_ms:undefined, executionStartedAt:undefined } : block) }));
    let succeeded = true, failedError: string | undefined, cancelled = false, confirmationCancelled = false;
    let lastBlock = runnable[0], lastExecutionId = newId();
    let lastContext: NotificationContext = { tab_name: session?.title, block_name: lastBlock.block_name, blocks: 0,
      type: lastBlock.language === "sql" ? "SQL" : "Python", rows: 0 };
    let completed:ExecutionFinished|undefined;
    let queueResult:{result_id:string;rows:number}|undefined;
    try {
      await this.ensureSession(sessionId);
      for (const [index, block] of runnable.entries()) {
        if (this.cancelRequests.has(sessionId)) {succeeded=false;cancelled=true;break;}
        lastBlock = block; if (index) lastExecutionId = newId();
        const current=this.session(sessionId),liveBlock=current?.blocks.find(item=>item.id===block.id) ?? block;
        lastContext = { tab_name: current?.title, block_name: block.block_name, blocks: index + 1,
          type: block.language === "sql" ? "SQL" : "Python", rows: 0, connection: String(block.connection_name ?? current?.extras.connection_name ?? current?.connection?.name ?? ""), database: current ? completionConnectionScope(current,liveBlock).database : block.database_name };
        const result = await this.runOne(sessionId, block, lastExecutionId, {
          config: session?.extras.notification_config, context: { ...lastContext, block_id: block.id, workspace_id: workspaceId }, queue_result:queueResult, emit_notification: index === runnable.length - 1,
        });
        if (!result) {
          succeeded = false; cancelled = true; confirmationCancelled = true;
          this.stopPeriodic(sessionId);
          this.patchSession(sessionId, s => ({ ...s, notice: "Execução cancelada." }));
          break;
        }
        completed = result;
        // A periodic rerun could repeat a write whose outcome is unknown.
        if(result.connection_lost)this.stopPeriodic(sessionId);
        const frame = result.results.at(-1);
        if(frame)queueResult={result_id:frame.result_id,rows:frame.row_count};
        lastContext = { ...lastContext, success: result.status === "succeeded", error: result.error,
          result_id: frame?.result_id ?? (result.status === "succeeded" ? queueResult?.result_id : undefined), rows: result.export?.total_rows ?? frame?.row_count ?? (result.status === "succeeded" ? queueResult?.rows ?? 0 : 0) };
        if (result.status !== "succeeded") { succeeded = false; cancelled = result.status === "cancelled"; this.message(result.status === "failed" ? "Fila interrompida após erro." : "Execução cancelada."); break; }
      }
    } catch (error) { succeeded = false; failedError = errorText(error); this.message(failedError); throw error; }
    finally {
      this.cancelRequests.delete(sessionId);
      this.patchSession(sessionId, (session) => ({ ...session, busy: false, lastDurationMs: session.executionStartedAt ? Date.now() - session.executionStartedAt : undefined, executionStartedAt: undefined, currentExecutionId: undefined, currentBlockId: undefined,
        blocks: session.blocks.map((block) => ["queued", "running", "cancelling"].includes(block.status) ? { ...block, status: "cancelled", executionStartedAt:undefined } : block) }));
      this.schedulePeriodic(sessionId);
      const current = this.session(sessionId);
      const status = cancelled ? "cancelled" : succeeded ? "succeeded" : "failed";
      if(current && !confirmationCancelled) try { this.onQueueFinished?.(current,succeeded,{ blockId: lastBlock.id, executionId: lastExecutionId, workspaceId,
        status,
        context: { ...lastContext, success: succeeded, error: failedError ?? (cancelled ? "Execução cancelada." : lastContext.error) },
        notification: !failedError && completed?.execution_id === lastExecutionId && completed.status === status ? completed.notification : undefined }); }
      catch(error) { this.message(errorText(error)); }
    }
    return completed;
  }
  private async runOne(sessionId: string, block: Block, executionId: string, notification: Record<string, unknown>): Promise<ExecutionFinished | undefined> {
    const current = this.session(sessionId)!;
    // Queue source code is captured at Run All, but context follows earlier
    // commands in that queue and must be resolved from the current document.
    const liveBlock=current.blocks.find(item => item.id === block.id) ?? block,scope = completionConnectionScope(current, liveBlock);
    // One immutable request is reviewed and executed. Edits, focus, parameter
    // changes and another tab's context cannot change what the user approves.
    const request = structuredClone({ session_id: sessionId, block_id: block.id, execution_id: executionId,
      scope_inherited:inheritsSessionScope(liveBlock),
      language: block.language, code: block.code,
      automatic_transactions: this.automaticTransactions && liveBlock.disable_automatic_transactions !== true,
      disable_automatic_transactions: liveBlock.disable_automatic_transactions === true,
      ...(block.language === "sql" ? { variable_name: block.block_name || undefined } : {}),
      connection_id: scope.connectionId,
      database: scope.database, schema: scope.schema, ...(scope.container!==undefined?{container:scope.container}:{}),
      sql_parameters: block.sql_parameters_enabled === false ? [] : block.sql_parameters ?? [],
      connection_name: block.connection_id ? undefined : block.connection_name ?? this.session(sessionId)?.extras.connection_name,
      connection_group: block.connection_id ? undefined : block.connection_group ?? this.session(sessionId)?.extras.connection_group,
      shared_parameters: this.session(sessionId)?.extras.shared_parameters_enabled === false ? [] : this.session(sessionId)?.extras.shared_parameters ?? [],
      shared_delimiter: this.sharedDelimiter,
      locale: getLocale(),
      export: block.export,
      notification,
    });
    const generation = this.runtimeGeneration, pending = new AbortController();
    this.pendingSqlReviews.set(sessionId, pending);
    try {
      const response = await waitForSqlReview(this.transport.request("execution.review", request), pending.signal);
      if (pending.signal.aborted || generation !== this.runtimeGeneration || !this.session(sessionId)) return;
      const review = sqlSafetyReview(response);
      if (review.confirmation_required) {
        const sameConnection = !liveBlock.connection_id || liveBlock.connection_id === current.savedConnectionId;
        const connectionName = review.connection_name || String(liveBlock.connection_name
          ?? (sameConnection ? request.connection_name ?? current.extras.connection_name ?? current.connection?.name : undefined)
          ?? scope.connectionId ?? "") || undefined;
        const approved = await confirmSqlExecution({ ...review, session_id: sessionId, block_id: block.id, execution_id: executionId,
          code: block.code, language: block.language, tab_name: current.title, block_name: block.block_name,
          connection_name: connectionName, database: scope.database, schema: scope.schema }, pending.signal, this.onConfirmSqlExecution);
        if (!approved || this.cancelRequests.has(sessionId) || generation !== this.runtimeGeneration || !this.session(sessionId)) return;
        Object.assign(request, { confirmation_token: review.confirmation_token });
      }
    } finally { if (this.pendingSqlReviews.get(sessionId) === pending) this.pendingSqlReviews.delete(sessionId); }
    if (this.cancelRequests.has(sessionId)) return;
    const completion = new Promise<ExecutionFinished>((resolve, reject) => this.completions.set(executionId, { resolve, reject, sessionId, blockId: block.id }));
    // The event channel may report failure before execution.run's request acknowledgement.
    void completion.catch(() => {});
    this.patchSession(sessionId, (session) => ({ ...session, currentExecutionId: executionId, currentBlockId: block.id,
      ...(session.executionStartedAt === undefined ? { commandExecutions: [], executionOutput: undefined } : {}),
      executionStartedAt: session.executionStartedAt ?? Date.now(),
      blocks: session.blocks.map((item) => item.id === block.id ? { ...item, status: "running", error: undefined,errorInfo:undefined, executionStartedAt:undefined } : item) }));
    const acknowledged = this.transport.request("execution.run", request).then(() => completion).catch((error) => {
        // A terminal event is authoritative even if its request acknowledgement arrives later.
        if (this.completions.delete(executionId)) {
          const info=errorInfoFor(error);
          this.patchSession(sessionId, (session) => ({ ...session, blocks: session.blocks.map((item) => item.id === block.id ? { ...item, status: "failed", executionStartedAt:undefined, error: info.message,errorInfo:info } : item),
            logs:appendLog(session,"stderr",info.message+"\n",block.block_name,executionId,info) }));
        }
        throw error;
      });
    return Promise.race([acknowledged, completion]);
  }
  async cancel(sessionId: string) {
    const session = this.session(sessionId); if (!session?.busy) return;
    this.stopPeriodic(sessionId); this.cancelRequests.add(sessionId);
    if (this.pendingSqlReviews.has(sessionId)) { this.pendingSqlReviews.get(sessionId)?.abort(); return; }
    this.patchSession(sessionId, (item) => ({ ...item, notice: "Cancelamento reinicia somente esta sessão e descarta suas variáveis e conexão.",
      blocks: item.blocks.map((block) => block.status === "running" ? { ...block, status: "cancelling" } : block) }));
    if (session.currentExecutionId) await this.transport.request("execution.cancel", { session_id: sessionId, execution_id: session.currentExecutionId });
  }
  onRuntimeEvent(event: RuntimeEvent) {
    if (!isRuntimeEvent(event)) return;
    if(event.event==="connection.recovery"&&this.dismissedRecoveries.has(event.payload.recovery_id))return;
    if(event.event==="execution.finished"&&event.payload.connection_recovery&&this.dismissedRecoveries.has(event.payload.connection_recovery.recovery_id))event={...event,payload:{...event.payload,connection_recovery:undefined}};
    if(event.event==="data.import_progress"){
      const progress=event.payload;
      this.patchSession(progress.session_id,s=>s.dataImport?.operationId!==progress.operation_id||s.dataImport.phase==="cancelling"||progress.phase==="completed"?s:{...s,dataImport:{...s.dataImport,phase:progress.phase,current:progress.current,total:progress.total}});
      return;
    }
    if (event?.event === "backend.exited") {
      const message = event.payload.message || "O runtime Python foi encerrado.";
      for (const review of this.pendingSqlReviews.values()) review.abort(); this.pendingSqlReviews.clear();
      for (const timer of this.periodicTimers.values()) clearTimeout(timer); this.periodicTimers.clear();
      this.runtimeGeneration++; this.initialization = undefined; this.runtimeSessions.clear(); this.creatingSessions.clear(); this.connectingSessions.clear();this.recoveringConnections.clear();
      for (const completion of this.completions.values()) completion.reject(new Error(message));
      this.completions.clear();
      this.setState({ ...this.state, runtimeStatus: "unavailable", runtimeInfo: undefined, message,
        sessions: this.state.sessions.map((session) => ({ ...session, busy: false, currentExecutionId: undefined, currentBlockId: undefined,
          connection: undefined, connectionRecovery:undefined, connectionState:{...session.connectionState,...(session.connectionState?.phase==="ready"?{scope:{database:session.database,schema:session.schema,container:session.container}}:{}),phase:"error",error:message},variables: [], results: [], images: [], richOutputs:[], commandExecutions:[], executionOutput:undefined, periodicSeconds:undefined, runtimeError: undefined, notice: "Runtime encerrado. As variáveis e conexões foram descartadas.",
          dataImport:session.dataImport?{...session.dataImport,phase:"error",error:message}:undefined,
          blocks: session.blocks.map((block) => block.status === "running" || block.status === "cancelling" ? { ...block, results:undefined, transactionState:undefined, connectionRecovery:undefined, executionStartedAt:undefined, status: "failed", error: message } : block.status === "queued" ? { ...block, results:undefined, transactionState:undefined, connectionRecovery:undefined, executionStartedAt:undefined, status: "cancelled" } : {...block,results:undefined,transactionState:undefined,connectionRecovery:undefined,executionStartedAt:undefined}) })) });
      return;
    }
    if (!event || !event.payload?.session_id) return;
    this.patchSession(event.payload.session_id, (session) => applyRuntimeEvent(session, event,this.automaticTransactions));
    if (event.event === "session.error") {
      this.pendingSqlReviews.get(event.payload.session_id)?.abort();
      this.connectingSessions.delete(event.payload.session_id);
      this.cancelRequests.add(event.payload.session_id);
      for (const [id, completion] of this.completions) {
        if (completion.sessionId !== event.payload.session_id) continue;
        this.completions.delete(id); completion.reject(new Error(event.payload.error));
      }
      this.message(`Runtime da sessão indisponível: ${event.payload.error}`);
      return;
    }
    if (event.event === "session.reset") {
      this.pendingSqlReviews.get(event.payload.session_id)?.abort();
      this.connectingSessions.delete(event.payload.session_id);
      this.cancelRequests.add(event.payload.session_id);
      for (const [id, completion] of this.completions) {
        if (completion.sessionId !== event.payload.session_id) continue;
        this.completions.delete(id);
        completion.resolve({ session_id: completion.sessionId, execution_id: id, status: "cancelled", duration_ms: 0, results: [], variables: [] });
      }
    }
    if (event.event !== "execution.finished") return;
    const completion = this.completions.get(event.payload.execution_id);
    if (!completion || completion.sessionId !== event.payload.session_id) return;
    this.completions.delete(event.payload.execution_id);
    completion.resolve(event.payload);
  }
  clearResults(sessionId: string) { this.patchSession(sessionId, (session) => ({ ...session, results: [], images: [],richOutputs:[], commandExecutions:[], executionOutput:undefined, logs: [],blocks:session.blocks.map(b=>({...b,results:undefined})) })); }
  closeResult(sessionId:string,resultId:string) {
    this.patchSession(sessionId,s=>({...s,results:s.results.filter(r=>r.result_id !== resultId),blocks:s.blocks.map(b=>({...b,results:b.results?.filter(r=>r.result_id !== resultId)}))}));
    void this.transport.request("result.release",{session_id:sessionId,result_id:resultId}).catch(error=>this.message(errorText(error)));
  }
}
