import { translate as t, useLocale } from "./i18n";
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { ChevronDown, ChevronRight, Copy, Database, Download, Folder, FolderPlus, LoaderCircle, Pencil, Plug, Plus, RefreshCw, Search, Settings2, Star, Trash2, Upload, X } from "lucide-react";
import { open, save } from "@tauri-apps/plugin-dialog";
import { connections, connectionRows, effectiveConnectionColor, effectiveGroupColor, groupDescendants, groupHierarchy, catalogDropAllowed, moveCatalogRow, CONNECTION_MIME, GROUP_MIME, type ConnectionGroup, type ConnectionTreeRow, type SavedConnection, type ConnectionsController } from "./connections";
import { ConnectionDialog } from "./ConnectionDialog";
import { ConnectionStringDialog } from "./ConnectionStringDialog";
import { useConnectionDrag } from "./connectionDrag";
import { Modal } from "./PanelControls";
import { ContextMenu, type ContextMenuItem } from "./ContextMenu";
import { useOwnerDocumentRevision } from "./useOwnerDocument";
import { errorText, isDesktop } from "./runtime";
import { DatabaseIcon } from "./DatabaseIcon";
import "./connections.css";

export interface ConnectionsSidebarProps {
  activeConnectionId?: string; onConnect: (connection: SavedConnection, newTab?: boolean) => Promise<void> | void;
  onDisconnect?: () => Promise<void> | void; onError?: (message: string) => void; disabled?: boolean; newTabDisabled?: boolean;
  controller?: ConnectionsController; compact?: boolean;
  onManageTunnels?: () => void;
}

interface ConnectionMenuState {
  row: ConnectionTreeRow;
  ownerDocument: Document;
  x: number;
  y: number;
  opening: number;
}

function readExpanded(): Set<string> {
  try { return new Set(JSON.parse(localStorage.getItem("datapyn.desktop.connection-groups.v1") ?? "[]")); } catch { return new Set(); }
}

export function ConnectionsSidebar({ activeConnectionId, onConnect, onDisconnect, onError, disabled = false, newTabDisabled = false, controller = connections, compact = false, onManageTunnels }: ConnectionsSidebarProps) {
  useLocale();
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  const [query, setQuery] = useState(""), [favorites, setFavorites] = useState(false), [expanded, setExpanded] = useState(readExpanded);
  const [selected, setSelected] = useState<string>(), [menu, setMenu] = useState<ConnectionMenuState>(), [edit, setEdit] = useState<SavedConnection | "new">();
  const [groupEdit, setGroupEdit] = useState<ConnectionGroup | "new">(), [deleting, setDeleting] = useState<ConnectionTreeRow>();
  const [manager, setManager] = useState(false), [busy, setBusy] = useState(false), [scroll, setScroll] = useState(0), [height, setHeight] = useState(320);
  const [stringExport, setStringExport] = useState<SavedConnection>();
  const viewport = useRef<HTMLDivElement>(null), tree = useRef<HTMLDivElement>(null), menuOpening = useRef(0);
  const documentRevision = useOwnerDocumentRevision(viewport);
  const rows = useMemo(() => connectionRows(state.catalog, expanded, query, favorites), [state.catalog, expanded, query, favorites]);
  const groupPaths = useMemo(() => new Map(groupHierarchy(state.catalog.groups).map(({ group, label }) => [group.id, label])), [state.catalog.groups]);
  useEffect(() => { void controller.ensureLoaded(); }, [controller]);
  useEffect(() => { const element = viewport.current; if (!element) return; const Resize = (element.ownerDocument.defaultView as (Window & typeof globalThis) | null)?.ResizeObserver; if (!Resize) return; const observer = new Resize(([entry]) => setHeight(entry.contentRect.height)); observer.observe(element); return () => observer.disconnect(); }, [documentRevision]);
  useEffect(() => { setMenu(undefined); }, [documentRevision]);
  useEffect(() => { try { localStorage.setItem("datapyn.desktop.connection-groups.v1", JSON.stringify([...expanded])); } catch { /* Optional view preference. */ } }, [expanded]);
  useEffect(() => { if (!state.loaded) return; setExpanded((prior) => new Set([...prior, ...state.catalog.groups.filter((group) => !group.parent_id).map((group) => group.id)])); }, [state.loaded]);
  const rowHeight = 32, first = Math.max(0, Math.floor(scroll / rowHeight) - 6), end = Math.min(rows.length, Math.ceil((scroll + height) / rowHeight) + 6);
  const active = state.catalog.connections.find((connection) => connection.id === activeConnectionId);
  const activeGroupPath = active ? groupPaths.get(active.group_id ?? "") ?? t("Sem grupo") : undefined;
  const perform = async (task: () => Promise<unknown> | unknown) => {
    setBusy(true); try { await task(); } catch (failure) { onError?.(errorText(failure)); } finally { setBusy(false); }
  };
  const connect = async (connection: SavedConnection, newTab = false) => {
    if (newTab ? newTabDisabled : disabled) return;
    try { await onConnect(connection, newTab); } catch (failure) { onError?.(errorText(failure)); }
  };
  const expand = (id: string) => setExpanded(previous => previous.has(id) ? previous : new Set([...previous, id]));
  const move = async (source: ConnectionTreeRow, target: ConnectionTreeRow | null) => {
    await perform(() => moveCatalogRow(controller, source, target));
    const targetId = target?.group?.id ?? target?.connection?.group_id;
    if (targetId) expand(targetId);
  };
  const pointerDrag = useConnectionDrag(viewport, { rows, allowed: (source, target) => !busy && catalogDropAllowed(state.catalog, source, target), move: (source, target) => void move(source, target), expand });
  const toggle = (id: string) => setExpanded((previous) => { const next = new Set(previous); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  function openMenu(row: ConnectionTreeRow, ownerDocument: Document, x: number, y: number) {
    setSelected(row.key);
    setMenu({ row, ownerDocument, x, y, opening: ++menuOpening.current });
  }
  async function transfer(importing: boolean) {
    if (!isDesktop()) throw new Error(t("Importação e exportação estão disponíveis no desktop."));
    const options = { filters: [{ name: t("Conexões DataPyn"), extensions: ["json"] }] };
    const path = importing ? await open({ ...options, multiple: false }) : await save({ ...options, defaultPath: "datapyn-connections.json" });
    if (typeof path !== "string") return;
    await controller.mutate(importing ? "connections.import" : "connections.export", { path });
  }
  function keyboard(event: React.KeyboardEvent) {
    const index = rows.findIndex((row) => row.key === selected), current = rows[index];
    if (event.key === "ArrowDown" || event.key === "ArrowUp" || event.key === "Home" || event.key === "End") {
      event.preventDefault(); const next = event.key === "Home" ? 0 : event.key === "End" ? rows.length - 1 : Math.max(0, Math.min(rows.length - 1, index + (event.key === "ArrowDown" ? 1 : -1)));
      setSelected(rows[next]?.key); if (viewport.current) { if (next * rowHeight < scroll) viewport.current.scrollTop = next * rowHeight; else if ((next + 1) * rowHeight > scroll + height) viewport.current.scrollTop = (next + 1) * rowHeight - height; }
    } else if (current?.group && (event.key === "ArrowLeft" || event.key === "ArrowRight")) {
      event.preventDefault(); if (expanded.has(current.group.id) !== (event.key === "ArrowRight")) toggle(current.group.id);
    } else if (current && event.key === "Enter") {
      event.preventDefault(); if (current.connection) void connect(current.connection, event.ctrlKey || event.metaKey); else if (current.group) toggle(current.group.id);
    } else if (current && (event.key === "F2" || event.key === "Delete" || event.key === "ContextMenu" || (event.shiftKey && event.key === "F10"))) {
      event.preventDefault(); if (event.key === "Delete") setDeleting(current); else if (event.key === "F2") { if (current.connection) setEdit(current.connection); else if (current.group) setGroupEdit(current.group); } else {
        const owner = event.currentTarget.ownerDocument, bounds = owner.getElementById(`connection-row-${current.key}`)?.getBoundingClientRect() ?? event.currentTarget.getBoundingClientRect();
        openMenu(current, owner, bounds.left + 12, bounds.bottom);
      }
    }
  }
  async function drop(event: React.DragEvent, target: ConnectionTreeRow | null) {
    event.preventDefault(); const connectionId = event.dataTransfer.getData(CONNECTION_MIME), groupId = event.dataTransfer.getData(GROUP_MIME);
    const source = connectionId ? { key: `c:${connectionId}`, depth: 0, connection: state.catalog.connections.find(item => item.id === connectionId) } : { key: `g:${groupId}`, depth: 0, group: state.catalog.groups.find(item => item.id === groupId) };
    if (source.connection || source.group) await move(source, target);
  }
  const selection = rows.find((row) => row.key === selected);
  const menuItems: ContextMenuItem[] = [];
  if (menu?.row.connection) {
    const connection = menu.row.connection;
    menuItems.push(
      { id: "connect", label: t("Conectar nesta aba"), icon: <Plug size={14} />, disabled, onSelect: () => void connect(connection) },
      { id: "connect-new", label: t("Conectar em nova aba"), icon: <Database size={14} />, disabled: newTabDisabled, onSelect: () => void connect(connection, true) },
      { id: "copy-string", label: t("Copiar connection string"), icon: <Copy size={14} />, onSelect: () => setStringExport(connection) },
      { id: "edit", label: t("Editar conexão"), icon: <Pencil size={14} />, separator: true, disabled: busy, onSelect: () => setEdit(connection) },
      { id: "clone", label: t("Duplicar conexão"), icon: <Copy size={14} />, disabled: busy, onSelect: () => void perform(() => controller.mutate("connections.clone", { connection_id: connection.id, name: t("{name} (cópia)", { name: connection.name }) })) },
      { id: "favorite", label: connection.favorite ? t("Remover favorita") : t("Marcar como favorita"), icon: <Star size={14} />, disabled: busy, onSelect: () => void perform(() => controller.save({ ...connection, favorite: !connection.favorite }, undefined, connection.has_password)) },
    );
  } else if (menu?.row.group) {
    const group = menu.row.group;
    menuItems.push(
      { id: "edit-group", label: t("Editar grupo"), icon: <Pencil size={14} />, disabled: busy, onSelect: () => setGroupEdit(group) },
      { id: "subgroup", label: t("Criar subgrupo"), icon: <FolderPlus size={14} />, disabled: busy, onSelect: () => { setSelected(menu.row.key); setGroupEdit("new"); } },
    );
  }
  if (menu) menuItems.push({ id: "delete", label: menu.row.connection ? t("Excluir conexão") : t("Excluir grupo"), icon: <Trash2 size={14} />, separator: true, danger: true, disabled: busy, onSelect: () => setDeleting(menu.row) });
  return <section className={`connections-sidebar ${compact ? "compact" : ""}`} aria-label={t("Conexões")}>
    {!compact && active && <div className="connections-active"><DatabaseIcon dbType={active.config.db_type} color={effectiveConnectionColor(active,state.catalog)} /><div><strong title={active.name}>{active.name}</strong><small title={active.config.database}>{active.config.db_type} · {active.config.database}</small><small className="connections-active-group" title={activeGroupPath}>{activeGroupPath}</small></div>{onDisconnect && activeConnectionId && <button className="icon-button" title={t("Desconectar")} aria-label={t("Desconectar")} disabled={disabled || busy} onClick={() => void perform(onDisconnect)}><X size={14} /></button>}</div>}
    <div className="connections-toolbar"><button className="connections-new" onClick={() => setEdit("new")}><Plus size={14} /><span>{t("Nova conexão")}</span></button><button className="icon-button" title={t("Novo grupo")} aria-label={t("Novo grupo")} onClick={() => setGroupEdit("new")}><FolderPlus size={14} /></button><button className="icon-button" title={t("Gerenciar conexões")} aria-label={t("Gerenciar conexões")} onClick={() => setManager(true)}><Settings2 size={14} /></button><button className="icon-button" title={t("Atualizar conexões")} aria-label={t("Atualizar conexões")} onClick={() => void controller.refresh()} disabled={state.loading}><RefreshCw size={14} /></button></div>
    <div className="connections-search"><Search size={14} /><input aria-label={t("Buscar conexões")} value={query} onChange={(event) => { setQuery(event.target.value); if (viewport.current) viewport.current.scrollTop = 0; }} placeholder={t("Buscar conexões")} /><button className={`icon-button ${favorites ? "selected" : ""}`} title={t("Mostrar favoritas")} aria-label={t("Mostrar favoritas")} aria-pressed={favorites} onClick={() => setFavorites(!favorites)}><Star size={14} fill={favorites ? "currentColor" : "none"} /></button></div>
    {state.error && <p className="catalog-error" role="alert">{t(state.error)}</p>}
    {state.loading && !state.loaded && <p className="catalog-empty"><LoaderCircle size={15} className="spin" /> {t("Carregando catálogo…")}</p>}
    <div className="connection-tree-viewport" ref={viewport} onScroll={(event) => setScroll(event.currentTarget.scrollTop)} onDragOver={(event) => { if (event.dataTransfer.types.includes(CONNECTION_MIME) || event.dataTransfer.types.includes(GROUP_MIME)) event.preventDefault(); }} onDrop={(event) => void drop(event, null)}>
      <div ref={tree} role="tree" tabIndex={0} aria-label={t("Conexões salvas agrupadas")} aria-activedescendant={selected ? `connection-row-${selected}` : undefined} style={{ height: Math.max(rows.length * rowHeight, 32), position: "relative" }} onKeyDown={keyboard}>
        {rows.slice(first, end).map((row, offset) => <div id={`connection-row-${row.key}`} data-connection-row-key={row.key} key={row.key} role="treeitem" aria-level={row.depth + 1} aria-selected={selected === row.key} aria-expanded={row.group ? expanded.has(row.group.id) || !!query : undefined} className={`connection-tree-row ${row.group ? "group" : "leaf"} ${selected === row.key ? "selected" : ""} ${row.connection && activeConnectionId === row.connection.id ? "active" : ""} ${pointerDrag.drag?.target?.key === row.key && pointerDrag.drag.valid ? "drop-target" : ""}`} style={{ position: "absolute", top: (first + offset) * rowHeight, height: rowHeight, paddingLeft: 8 + row.depth * 14,borderLeftColor:activeConnectionId===row.connection?.id&&row.connection?effectiveConnectionColor(row.connection,state.catalog):undefined }}
          title={row.connection ? `${row.connection.config.db_type}\n${row.connection.config.host}\n${row.connection.config.database}` : row.group?.name}
          draggable={false} onDragStart={event => event.preventDefault()} onPointerDown={event => { if (event.button === 1) event.preventDefault(); if (!busy) pointerDrag.start(event, row); }}
          onDragOver={(event) => { if (event.dataTransfer.types.includes(CONNECTION_MIME) || event.dataTransfer.types.includes(GROUP_MIME)) { event.preventDefault(); event.stopPropagation(); } }} onDrop={(event) => { event.stopPropagation(); void drop(event, row); }}
          onClick={() => { if (pointerDrag.consumeClick()) return; setSelected(row.key); tree.current?.focus(); if (row.group) toggle(row.group.id); else if (compact && row.connection) void connect(row.connection); }} onDoubleClick={(event) => { if (row.connection && !pointerDrag.consumeClick()) void connect(row.connection, event.ctrlKey || event.metaKey); }}
          onAuxClick={(event) => { if (event.button === 1 && row.connection) { event.preventDefault(); void connect(row.connection, true); } }} onContextMenu={(event) => { event.preventDefault(); event.stopPropagation(); openMenu(row, event.currentTarget.ownerDocument, event.clientX, event.clientY); }}>
          {row.group ? <>{expanded.has(row.group.id) || query ? <ChevronDown size={13} /> : <ChevronRight size={13} />}<Folder size={14} style={{ color: effectiveGroupColor(row.group,state.catalog) }} /><span>{row.group.name}</span></> : <><DatabaseIcon dbType={row.connection?.config.db_type} color={row.connection?effectiveConnectionColor(row.connection,state.catalog):undefined} /><span>{row.connection?.name}</span>{row.connection?.favorite && <Star size={12} fill="currentColor" />}{activeConnectionId === row.connection?.id && <Plug size={12} />}</>}
        </div>)}
      </div>
      {!rows.length && !state.loading && <p className="catalog-empty">{query || favorites ? t("Nenhuma conexão corresponde ao filtro.") : t("Nenhuma conexão salva.")}</p>}
      {pointerDrag.drag && <div className={`connection-root-drop ${!pointerDrag.drag.target && pointerDrag.drag.valid ? "drop-target" : ""}`}>{t("Sem grupo")}</div>}
    </div>
    {pointerDrag.drag && <div className={`connection-drag-label ${pointerDrag.drag.valid ? "valid" : "invalid"}`} style={{ left: pointerDrag.drag.x + 12, top: pointerDrag.drag.y + 12 }} aria-hidden="true">{pointerDrag.drag.source.connection?.name ?? pointerDrag.drag.source.group?.name}</div>}
    {stringExport && <ConnectionStringDialog connection={stringExport} controller={controller} onClose={() => setStringExport(undefined)} />}
    {edit && <ConnectionDialog mode="save" connectionId={edit === "new" ? undefined : edit.id} initial={edit === "new" ? undefined : { ...edit.config, name: edit.name }} initialGroupId={edit === "new" ? selection?.group?.id ?? null : edit.group_id} initialColor={edit === "new" ? undefined : edit.color} hasPassword={edit !== "new" && edit.has_password} hasSshPassword={edit !== "new" && edit.has_ssh_password} hasSshPassphrase={edit !== "new" && edit.has_ssh_passphrase} groups={state.catalog.groups} tunnels={state.catalog.ssh_tunnels} onManageTunnels={onManageTunnels} onClose={() => setEdit(undefined)} onConnect={async (config, metadata) => { await controller.save({ id: edit === "new" ? undefined : edit.id, name: config.name!.trim(), config, group_id: metadata?.group_id ?? null, color: metadata?.color, favorite: edit !== "new" && edit.favorite }, config.password || undefined, metadata?.save_password, metadata?.save_ssh_credentials); }} />}
    {groupEdit && <GroupDialog initial={groupEdit === "new" ? undefined : groupEdit} groups={state.catalog.groups} defaultParent={selection?.group?.id ?? null} onClose={() => setGroupEdit(undefined)} onSave={async (group) => { await controller.mutate("groups.save", { group }); setExpanded((prior) => new Set([...prior, ...(group.parent_id ? [group.parent_id] : [])])); }} />}
    {menu && <ContextMenu key={menu.opening} ownerDocument={menu.ownerDocument} anchor={{ x: menu.x, y: menu.y }} returnFocus={tree.current} label={menu.row.connection?.name ?? menu.row.group!.name} items={menuItems} onClose={() => setMenu(undefined)} />}
    {deleting && <Modal title={t("Excluir {kind}",{kind:deleting.connection?t("conexão"):t("grupo")})} onClose={() => setDeleting(undefined)}><p className="catalog-modal-copy">{deleting.connection ? t("Excluir “{name}” do catálogo?",{name:deleting.connection.name}) : t("Excluir “{name}”? As conexões e subgrupos serão movidos para o grupo pai.",{name:deleting.group!.name})}</p><footer className="modal-footer"><button className="secondary-button" onClick={() => setDeleting(undefined)}>{t("Cancelar")}</button><button className="primary-button danger-button" disabled={busy} onClick={() => void perform(async () => { await controller.mutate(deleting.connection ? "connections.delete" : "groups.delete", deleting.connection ? { connection_id: deleting.connection.id } : { group_id: deleting.group!.id }); setDeleting(undefined); })}>{t("Excluir")}</button></footer></Modal>}
    {manager && <Modal title={t("Gerenciar conexões")} className="connection-manager" onClose={() => setManager(false)}><div className="connection-manager-buttons"><button className="secondary-button" onClick={() => { setManager(false); setEdit("new"); }}><Database size={15} />{t("Nova conexão")}</button><button className="secondary-button" onClick={() => { setManager(false); setGroupEdit("new"); }}><FolderPlus size={15} />{t("Novo grupo")}</button><button className="secondary-button" disabled={busy} onClick={() => void perform(() => transfer(true))}><Upload size={15} />{t("Importar conexões")}</button><button className="secondary-button" title={t("Exportar sem senhas")} disabled={busy} onClick={() => void perform(() => transfer(false))}><Download size={15} />{t("Exportar conexões")}</button></div><footer className="modal-footer"><button className="primary-button" onClick={() => setManager(false)}>{t("Concluído")}</button></footer></Modal>}
  </section>;
}

function GroupDialog({ initial, groups, defaultParent, onClose, onSave }: { initial?: ConnectionGroup; groups: ConnectionGroup[]; defaultParent: string | null; onClose: () => void; onSave: (group: { id?: string; name: string; parent_id: string | null; color: string }) => Promise<void> }) {
  useLocale();
  const [name, setName] = useState(initial?.name ?? ""), [parent, setParent] = useState(initial ? initial.parent_id : defaultParent), [color, setColor] = useState(initial?.color ?? ""), [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const forbidden = initial ? groupDescendants(groups, initial.id) : new Set<string>();
  return <Modal title={initial ? t("Editar grupo") : t("Novo grupo")} onClose={() => { if (!busy) onClose(); }}><form className="catalog-group-form" onSubmit={(event) => { event.preventDefault(); setBusy(true); void onSave({ id: initial?.id, name: name.trim(), parent_id: parent, color }).then(onClose, (failure) => setError(errorText(failure))).finally(() => setBusy(false)); }}><label className="field">{t("Nome")}<input required value={name} onChange={(event) => setName(event.target.value)} /></label><label className="field">{t("Grupo pai")}<select aria-label={t("Grupo pai")} value={parent ?? ""} onChange={(event) => setParent(event.target.value || null)}><option value="">{t("Raiz")}</option>{groupHierarchy(groups).filter(({ group }) => !forbidden.has(group.id)).map(({ group, label }) => <option key={group.id} value={group.id}>{label}</option>)}</select></label><label className="field">{t("Cor")}<input type="color" disabled={!color} value={color||"#dcdc8b"} onChange={(event) => setColor(event.target.value)} /></label><label className="checkbox-field"><input type="checkbox" checked={!color} onChange={event=>setColor(event.target.checked?"":"#dcdc8b")}/>{t("Herdar cor do grupo pai")}</label>{error && <p className="form-error" role="alert">{t(error)}</p>}<footer className="modal-footer"><button type="button" className="secondary-button" disabled={busy} onClick={onClose}>{t("Cancelar")}</button><button className="primary-button" disabled={busy || !name.trim()}>{t("Salvar grupo")}</button></footer></form></Modal>;
}

/** Chooses with one click. A block may return to the connection of its tab; a tab may connect without saving. */
export function ConnectionPicker({ title = t("Escolher conexão"), currentId, onSelect, onDefault, onUnsaved, onClose }: { title?: string; currentId?: string; onSelect: (connection: SavedConnection) => Promise<void> | void; onDefault?: () => void; onUnsaved?: () => void; onClose: () => void }) {
  useLocale();
  const [error, setError] = useState("");
  return <Modal title={title} className="connection-picker" onClose={onClose}>{onDefault && <button className="secondary-button picker-default" onClick={() => { onDefault(); onClose(); }}>{t("Usar conexão padrão da aba")}</button>}{error && <p className="catalog-error" role="alert">{t(error)}</p>}<ConnectionsSidebar compact activeConnectionId={currentId} onConnect={async (connection) => { await onSelect(connection); onClose(); }} onError={setError} />{onUnsaved && <footer className="modal-footer"><button className="secondary-button" onClick={() => { onClose(); onUnsaved(); }}>{t("Conectar sem salvar")}</button></footer>}</Modal>;
}
