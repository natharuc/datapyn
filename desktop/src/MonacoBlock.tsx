import { isDocumentDatabase } from "./databaseCapabilities";
import { memo, useEffect, useRef } from "react";
import * as monaco from "monaco-editor/editor/editor.api.js";
import "monaco-editor/languages/definitions/sql/register.js";
import "monaco-editor/languages/definitions/python/register.js";
import "monaco-editor/editor/browser/coreCommands.js";
import "monaco-editor/editor/contrib/find/browser/findController.js";
import "monaco-editor/editor/contrib/comment/browser/comment.js";
import "monaco-editor/editor/contrib/clipboard/browser/clipboard.js";
import "monaco-editor/editor/contrib/suggest/browser/suggestController.js";
import "monaco-editor/editor/contrib/snippet/browser/snippetController2.js";
import "monaco-editor/editor/contrib/linesOperations/browser/linesOperations.js";
import "monaco-editor/editor/contrib/wordOperations/browser/wordOperations.js";
import "monaco-editor/editor/contrib/multicursor/browser/multicursor.js";
import "monaco-editor/editor/contrib/folding/browser/folding.js";
import "monaco-editor/editor/contrib/contextmenu/browser/contextmenu.js";
import "monaco-editor/editor/contrib/format/browser/formatActions.js";
import "monaco-editor/editor/contrib/hover/browser/hoverContribution.js";
import "monaco-editor/editor/contrib/inlineCompletions/browser/inlineCompletions.contribution.js";
import "monaco-editor/editor/contrib/bracketMatching/browser/bracketMatching.js";
import "monaco-editor/editor/contrib/dropOrPasteInto/browser/copyPasteContribution.js";
import EditorWorker from "monaco-editor/editor/editor.worker.js?worker";
import { runtime, type Language } from "./runtime";
import {translate as t,useLocale} from "./i18n";
import { models, getCompletionContext, completionGates, inlineGates, contextVersions, editorPreferences, pendingInsertions, consumePendingFocus, markEditorFocused, wasEditorFocused, insertInEditor, takeRestoredEditorViewState,captureEditorViewState,consumeManualSuggestions,triggerLocalSuggestions,takePendingReveal,type EditorPreferences } from "./editorRegistry";
import { syntaxDiagnostics } from "./syntaxDiagnostics";
export { selectedCode, focusEditor, editorAction, getRegisteredEditor, formatEditor, forceAutocomplete, transformEditorSelection, insertInEditor, replaceEditorCode, disposeModel, setCompletionContext } from "./editorRegistry";
export type { EditorPreferences } from "./editorRegistry";
import { InlineRequestGate, LanguageRequestGate, languageParams, mergeCompletions, type LanguageCompletion } from "./editorLanguage";
import { completionSite, completionInsertion, contextualCompletions, escapePythonString, filterCompletions, localCompletions, pythonSymbols } from "./editorCompletions";
import { useOwnerDocumentRevision } from "./useOwnerDocument";
import { normalizeEditorFontSize } from "./preferences";
import { bindEditorFontZoom, editorFontOptions } from "./editorFont";

(globalThis as typeof globalThis & { MonacoEnvironment: monaco.Environment }).MonacoEnvironment = { getWorker: () => new EditorWorker() };
// The editor sits on the block: its colors are the tokens of theme.css, with the blue and amber of the brand in the code.
// Monaco files JOIN, AND, IN and NULL under the SQL operators.
const syntaxRules = (keyword: string, text: string, routine: string, number: string, comment: string) => [
  { token: "keyword", foreground: keyword }, { token: "string", foreground: text }, { token: "string.sql", foreground: text },
  { token: "predefined.sql", foreground: routine }, { token: "operator.sql", foreground: keyword }, { token: "number", foreground: number }, { token: "comment", foreground: comment },
];
monaco.editor.defineTheme("datapyn", {
  base: "vs-dark", inherit: true,
  rules: syntaxRules("9ab7ff", "ffd27a", "7fd8c4", "ff9e8a", "8a919d"),
  colors: { "editor.background": "#1c1f23", "editor.foreground": "#eceef2", "editorLineNumber.foreground": "#7c8490", "editorLineNumber.activeForeground": "#eceef2",
    "editor.lineHighlightBackground": "#25292e", "editor.selectionBackground": "#2c4a96", "editorCursor.foreground": "#ffc53d", "editorIndentGuide.background1": "#30353c",
    "editorWidget.background": "#282c32", "editorWidget.border": "#474d57", "editorSuggestWidget.selectedBackground": "#3369ff", "editorSuggestWidget.selectedForeground": "#ffffff",
    "editorSuggestWidget.selectedIconForeground": "#ffffff", "editorSuggestWidget.highlightForeground": "#9ab7ff", "editorSuggestWidget.focusHighlightForeground": "#ffd27a", "focusBorder": "#7ea2ff",
    "scrollbar.shadow": "#00000000", "scrollbarSlider.background": "#474d5780", "scrollbarSlider.hoverBackground": "#5b626ecc", "scrollbarSlider.activeBackground": "#6d7583" },
});
monaco.editor.defineTheme("datapyn-light", {
  base: "vs", inherit: true,
  rules: syntaxRules("1f4fd6", "8a5a00", "0b6e63", "b5401f", "667080"),
  colors: { "editor.background": "#ffffff", "editor.foreground": "#15181e", "editorLineNumber.foreground": "#7b8494", "editorLineNumber.activeForeground": "#15181e",
    "editor.lineHighlightBackground": "#f4f7fb", "editor.selectionBackground": "#c9d8ff", "editorCursor.foreground": "#3369ff", "editorIndentGuide.background1": "#dbe1ea",
    "editorWidget.background": "#ffffff", "editorWidget.border": "#b9c3d1", "editorSuggestWidget.selectedBackground": "#3369ff", "editorSuggestWidget.selectedForeground": "#ffffff",
    "editorSuggestWidget.selectedIconForeground": "#ffffff", "editorSuggestWidget.highlightForeground": "#1f4fd6", "editorSuggestWidget.focusHighlightForeground": "#ffd27a", "focusBorder": "#3369ff",
    "scrollbar.shadow": "#00000000", "scrollbarSlider.background": "#b9c3d180", "scrollbarSlider.hoverBackground": "#9aa6b8cc", "scrollbarSlider.activeBackground": "#8391a8" },
});
let activeTheme="datapyn";
function applyTheme(preferences?:EditorPreferences,view:Window=window){const name=preferences?.theme==="light"||(preferences?.theme==="system"&&view.matchMedia("(prefers-color-scheme: light)").matches)?"datapyn-light":"datapyn";if(name!==activeTheme){monaco.editor.setTheme(name);activeTheme=name;}}

const completionKinds: Record<string, monaco.languages.CompletionItemKind> = {
  variable: monaco.languages.CompletionItemKind.Variable, table: monaco.languages.CompletionItemKind.Class, class: monaco.languages.CompletionItemKind.Class,
  field: monaco.languages.CompletionItemKind.Field, column: monaco.languages.CompletionItemKind.Field,
  keyword: monaco.languages.CompletionItemKind.Keyword, function: monaco.languages.CompletionItemKind.Function,
  method: monaco.languages.CompletionItemKind.Method, module: monaco.languages.CompletionItemKind.Module,
  property: monaco.languages.CompletionItemKind.Property, snippet: monaco.languages.CompletionItemKind.Snippet,
  database: monaco.languages.CompletionItemKind.Module, schema: monaco.languages.CompletionItemKind.Module,
  routine: monaco.languages.CompletionItemKind.Function, constant: monaco.languages.CompletionItemKind.Constant,
  statement: monaco.languages.CompletionItemKind.Keyword, param: monaco.languages.CompletionItemKind.Variable,
};
const symbolCache = new WeakMap<monaco.editor.ITextModel, { version: number; firstLine: number; items: LanguageCompletion[] }>();
for (const language of ["sql", "python"]) monaco.languages.registerCompletionItemProvider(language, {
  triggerCharacters: [".", ...(language === "sql" ? [" ", ",", "(", "=", "@", "#", "[", '"', "`"] : ['"', "'"])],
  provideCompletionItems(model, position, _trigger, token) {
    const id = model.uri.path.split("/").at(-1) ?? "", context = getCompletionContext(id);
    const manual = consumeManualSuggestions(id);
    if ((editorPreferences.get(id)?.autocomplete === false && !manual) || token.isCancellationRequested || model.isDisposed()) return { suggestions: [] };
    const site = completionSite(language as Language, model.getLineContent(position.lineNumber), position.column, context?.dbType ?? context?.schemaSnapshot?.db_type);
    if (site.blocked) { completionGates.get(id)?.cancel(); return { suggestions: [] }; }
    // Scan a bounded window only when suggestions are requested, never on each model change.
    const firstLine = Math.max(1, position.lineNumber - 200), lastLine = Math.min(model.getLineCount(), position.lineNumber + 200);
    const before = model.getValueInRange({ startLineNumber: firstLine, startColumn: 1, endLineNumber: position.lineNumber, endColumn: position.column }).slice(-32_768);
    const source = model.getValueInRange({ startLineNumber: firstLine, startColumn: 1, endLineNumber: lastLine, endColumn: model.getLineMaxColumn(lastLine) }).slice(0, 64_000);
    let symbols = symbolCache.get(model);
    if (language === "python" && (!symbols || symbols.version !== model.getVersionId() || symbols.firstLine !== firstLine)) { symbols = { version: model.getVersionId(), firstLine, items: pythonSymbols(source) }; symbolCache.set(model, symbols); }
    const sourceCursor = model.getOffsetAt(position) - model.getOffsetAt({ lineNumber: firstLine, column: 1 });
    const entries = localCompletions(language as Language, site, context, before, symbols?.items, source, sourceCursor);
    const version = model.getVersionId(), contextVersion = contextVersions.get(id), gate = completionGates.get(id) ?? new LanguageRequestGate(); completionGates.set(id, gate);
    const record = models.get(id), editor = record?.editor, intent = record?.completionIntent, navigation = record?.completionNavigation;
    if (record) record.completionQuery = { version, line: position.lineNumber, column: position.column, intent, navigation };
    const valid = () => !model.isDisposed() && model.getVersionId() === version && contextVersions.get(id) === contextVersion && models.get(id)?.editor === editor && editor?.hasTextFocus() === true && record?.completionIntent === intent && editor.getPosition()?.equals(position) === true;
    const remote = model.getValueLength() > 500_000 || language === "sql" && isDocumentDatabase(context?.dbType ?? context?.schemaSnapshot?.db_type) ? [] : gate.suggest(runtime, `${language}:${version}:${contextVersion}:${position.lineNumber}:${position.column}`,
      () => ({ ...languageParams(context, { language: language as Language, code: model.getValue(), line: position.lineNumber, column: position.column }), block_id: id }), valid,
      () => { if (valid() && record?.completionNavigation === navigation) triggerLocalSuggestions(id); }, manual ? 0 : 120);
    const contextualRemote = site.stringColumn ? remote.filter(entry => ["field", "column"].includes(entry.kind ?? "")) : site.member ? remote.filter(entry => !["keyword", "snippet", ...(language === "sql" ? ["variable"] : [])].includes(entry.kind ?? "")) : remote;
    const items = mergeCompletions(filterCompletions(contextualCompletions(contextualRemote,site,context,language as Language,entries), site.prefix, language as Language), entries, language as Language);
    return { incomplete: true, suggestions: items.map((entry) => {
      const startColumn = entry.start_column ?? site.startColumn, endColumn = entry.end_column ?? site.endColumn;
      const insert = { startLineNumber: position.lineNumber, endLineNumber: position.lineNumber, startColumn, endColumn: position.column };
      const replace = { ...insert, endColumn: Math.max(position.column, endColumn) };
      return { label: entry.label, kind: completionKinds[(entry.kind ?? "variable").toLowerCase()] ?? monaco.languages.CompletionItemKind.Text,
        detail: entry.detail, documentation: entry.documentation, filterText: site.stringColumn ? escapePythonString(entry.filterText ?? entry.label, site.quote ?? '"') : site.quote && language === "sql" ? `${site.quote}${entry.filterText ?? entry.label}` : entry.filterText,
        sortText: entry.sortText ?? `${site.member ? "0" : "1"}:${entry.label}`,
        insertText: completionInsertion(entry, site, language as Language),
        insertTextRules: entry.kind === "snippet" && entry.is_snippet !== false ? monaco.languages.CompletionItemInsertTextRule.InsertAsSnippet : undefined,
        range: { insert, replace } };
    }) };
  },
});
for (const language of ["sql", "python"]) monaco.languages.registerInlineCompletionsProvider(language, {
  async provideInlineCompletions(model, position, completion, token) {
    const id = model.uri.path.split("/").at(-1) ?? "", context = getCompletionContext(id);
    if (!editorPreferences.get(id)?.aiAutocomplete || !context?.sessionId) return { items: [] };
    const version = model.getVersionId(), contextVersion = contextVersions.get(id);
    const record=models.get(id),editor=record?.editor,intent=record?.completionIntent;
    const valid = () => !token.isCancellationRequested && !model.isDisposed() && model.getVersionId() === version && contextVersions.get(id) === contextVersion && models.get(id)?.editor===editor && editor?.hasTextFocus()===true && record?.completionIntent===intent && editor.getPosition()?.equals(position)===true;
    const gate=inlineGates.get(id)??new InlineRequestGate();inlineGates.set(id,gate);
    const insertText=await gate.complete(runtime,`${language}:${version}:${contextVersion}:${position.lineNumber}:${position.column}`,()=>{
      const offset=model.getOffsetAt(position),start=model.getPositionAt(Math.max(0,offset-2_000)),end=model.getPositionAt(Math.min(model.getValueLength(),offset+500));
      const prefix=model.getValueInRange(new monaco.Range(start.lineNumber,start.column,position.lineNumber,position.column)),suffix=model.getValueInRange(new monaco.Range(position.lineNumber,position.column,end.lineNumber,end.column));
      const body=`Continue ${language} code at <CURSOR>. Output only raw text to insert, without Markdown fences, explanation or repeating the existing code. Preserve indentation.\nContext: ${JSON.stringify({ variables: context.variables.slice(0, 80), tables: context.tables.slice(0, 80), database: context.database, schema: context.schema, container:context.container }).slice(0, 2000)}\n${prefix}<CURSOR>${suffix}`;
      return {session_id:context.sessionId,body,timeout:8,block_id:id};
    },valid,token,completion.triggerKind===monaco.languages.InlineCompletionTriggerKind.Explicit?0:350);
    return valid()&&insertText?{items:[{insertText,range:new monaco.Range(position.lineNumber,position.column,position.lineNumber,position.column)}]}:{items:[]};
  },
  disposeInlineCompletions() {},
});
for (const language of ["sql", "python"]) monaco.languages.registerDocumentFormattingEditProvider(language, {
  async provideDocumentFormattingEdits(model, options, token) {
    const version = model.getVersionId(), id = model.uri.path.split("/").at(-1) ?? "";
    const { code, error } = await runtime.request<{ code: string; error?: string | null }>("language.format", { ...languageParams(getCompletionContext(id), { language: language as Language, code: model.getValue() }), options });
    if (error) throw new Error(error);
    return token.isCancellationRequested || model.isDisposed() || version !== model.getVersionId() ? [] : [{ range: model.getFullModelRange(), text: code }];
  },
});

interface Props { id: string; code: string; language: Language; height: number|"100%"; onChange: (code: string) => void; onFocus: () => void; preferences?: EditorPreferences; onCursor?: (line: number, column: number) => void;onFontSizeChange?:(size:number)=>void;onReady?:(id:string)=>void }

/** Editor lifetime and model lifetime differ: switching tabs preserves undo and cursor. */
export const MonacoBlock = memo(function MonacoBlock({ id, code, language, height, onChange, onFocus, preferences, onCursor,onFontSizeChange,onReady }: Props) {
  useLocale();
  const container = useRef<HTMLDivElement>(null);
  const documentRevision = useOwnerDocumentRevision(container);
  const fontSize = useRef(normalizeEditorFontSize(preferences?.fontSize));
  const callbacks = useRef({ onChange, onFocus, onCursor,onFontSizeChange,onReady }); callbacks.current = { onChange, onFocus, onCursor,onFontSizeChange,onReady };
  useEffect(() => {
    if (!container.current) return;
    const host = container.current, view = host.ownerDocument.defaultView ?? window;
    applyTheme(preferences,view);
    let record = models.get(id);
    if (!record) {
      record = { model: monaco.editor.createModel(code, language, monaco.Uri.parse(`datapyn://blocks/${id}`)), viewState: takeRestoredEditorViewState(id) };
      models.set(id, record);
    }
    // Dockview contains paint and transforms its panels, so even fixed widgets
    // need an external host in this editor's own document (including popouts).
    const overflowHost = host.ownerDocument.createElement("div");
    overflowHost.className = "datapyn-monaco-overflow monaco-editor";
    host.ownerDocument.body.appendChild(overflowHost);
    // React keeps the outer element when its panel changes windows, but Monaco rejects elements
    // created by a window that is gone. Every editor mounts on an element of the current document.
    const mount = host.ownerDocument.createElement("div");
    mount.style.cssText = "width:100%;height:100%";
    host.appendChild(mount);
    let editor: monaco.editor.IStandaloneCodeEditor;
    try { editor = monaco.editor.create(mount, {
      model: record.model, theme: activeTheme, fontFamily: "'JetBrains Mono', 'Cascadia Code', 'Fira Code', Consolas, 'Courier New', monospace", ...editorFontOptions(preferences?.fontSize),
      minimap: { enabled: false }, automaticLayout: true,
      scrollBeyondLastLine: false, overviewRulerLanes: 0, hideCursorInOverviewRuler: true,
      lineNumbersMinChars: 3, folding: true, renderLineHighlight: "line", wordWrap: "off",
      padding: { top: 12, bottom: 12 }, smoothScrolling: false,
      scrollbar: { verticalScrollbarSize: 9, horizontalScrollbarSize: 9 },
      bracketPairColorization: { enabled: true }, tabSize: 4,
      mouseWheelZoom:false, wordBasedSuggestions:"off", quickSuggestions:{other:true,comments:false,strings:false},quickSuggestionsDelay:35,
      suggestOnTriggerCharacters:true,suggest: { insertMode: "replace",matchOnWordStartOnly:false,showIcons:true },
      fixedOverflowWidgets: true, overflowWidgetsDomNode: overflowHost,
    }); } catch (error) { overflowHost.remove(); mount.remove(); throw error; }
    const editorNode = editor.getDomNode();
    const syncOverflowTheme = () => { overflowHost.className = `datapyn-monaco-overflow ${editorNode?.className ?? "monaco-editor"}`; };
    syncOverflowTheme();
    const overflowTheme = new view.MutationObserver(syncOverflowTheme);
    if (editorNode) overflowTheme.observe(editorNode, { attributes: true, attributeFilter: ["class"] });
    record.editor = editor;
    record.container = host;
    record.clearMarkers = () => { if (!record.model.isDisposed()) monaco.editor.setModelMarkers(record.model, "datapyn", []); };
    if (record.viewState) editor.restoreViewState(record.viewState);
    if (consumePendingFocus(id) || (documentRevision > 0 && wasEditorFocused(id))) queueMicrotask(() => { if (record.editor === editor) { editor.focus(); const range = takePendingReveal(id); if (range) { editor.setSelection(range); editor.revealRangeInCenter(range); } } });
    const changed = editor.onDidChangeModelContent(() => { record.completionQuery = undefined; completionGates.get(id)?.cancel();inlineGates.get(id)?.cancel();callbacks.current.onChange(record.model.getValue()); });
    const focused = editor.onDidFocusEditorText(() => { markEditorFocused(id); callbacks.current.onFocus(); });
    const blurred = editor.onDidBlurEditorText(() => { record.completionQuery = undefined; record.completionIntent = (record.completionIntent ?? 0) + 1; completionGates.get(id)?.cancel();inlineGates.get(id)?.cancel(); });
    const completionKeys = editor.onKeyDown(event => {
      if (event.keyCode === monaco.KeyCode.Escape) { record.completionQuery = undefined; record.completionIntent = (record.completionIntent ?? 0) + 1; completionGates.get(id)?.cancel();inlineGates.get(id)?.cancel(); }
      if (event.keyCode === monaco.KeyCode.UpArrow || event.keyCode === monaco.KeyCode.DownArrow) record.completionNavigation = (record.completionNavigation ?? 0) + 1;
    });
    const manualSuggestAction = editor.addAction({ id: "datapyn.triggerLocalSuggestions", label: "DataPyn IntelliSense", keybindings: [monaco.KeyMod.CtrlCmd | monaco.KeyCode.Space], precondition: "editorTextFocus", run: () => triggerLocalSuggestions(id) });
    const cursor = editor.onDidChangeCursorPosition(({ position }) => {
      const query=record.completionQuery;
      if(query&&(query.line!==position.lineNumber||query.column!==position.column)){record.completionQuery=undefined;completionGates.get(id)?.cancel();}
      callbacks.current.onCursor?.(position.lineNumber, position.column);
    });
    let viewTimer:ReturnType<typeof setTimeout>|undefined;
    const scheduleView=()=>{clearTimeout(viewTimer);viewTimer=setTimeout(()=>captureEditorViewState(id),300);};
    const selectionView=editor.onDidChangeCursorSelection(scheduleView),scrollView=editor.onDidScrollChange(scheduleView);
    const changeFontSize = (value: number) => {
      const next = normalizeEditorFontSize(value);
      if (next === fontSize.current) return;
      // Synchronous state is essential for several wheel events before React renders.
      fontSize.current = next;
      editor.updateOptions(editorFontOptions(next));
      callbacks.current.onFontSizeChange?.(next);
    };
    const removeFontZoom = bindEditorFontZoom(host, direction => changeFontSize(fontSize.current + direction));
    const fontActions = [
      editor.addAction({ id: "editor.action.fontZoomIn", label: "Increase Editor Font Size", run: () => changeFontSize(fontSize.current + 1) }),
      editor.addAction({ id: "editor.action.fontZoomOut", label: "Decrease Editor Font Size", run: () => changeFontSize(fontSize.current - 1) }),
      editor.addAction({ id: "editor.action.fontZoomReset", label: "Reset Editor Font Size", run: () => changeFontSize(13) }),
    ];
    if (pendingInsertions.has(id)) queueMicrotask(() => {
      if (record.editor !== editor) return;
      const texts = pendingInsertions.get(id) ?? []; pendingInsertions.delete(id);
      for (const text of texts) insertInEditor(id, text);
    });
    // Hidden desktop webviews may suspend animation frames. The microtask
    // follows creation, restored cursor state and the preference effects.
    queueMicrotask(()=>{if(record.editor === editor)callbacks.current.onReady?.(id);});
    return () => { overflowTheme.disconnect();clearTimeout(viewTimer);selectionView.dispose();scrollView.dispose();captureEditorViewState(id);changed.dispose(); focused.dispose(); blurred.dispose();completionKeys.dispose();manualSuggestAction.dispose();cursor.dispose();removeFontZoom();fontActions.forEach(action => action.dispose()); completionGates.get(id)?.cancel();inlineGates.get(id)?.cancel(); record.viewState = editor.saveViewState(); record.editor = undefined; record.container = undefined; try { editor.dispose(); } finally { overflowHost.remove(); mount.remove(); } };
    // Creating a new widget for a changed code prop discards undo history.
    // The separate effect below synchronizes external edits into the stable model.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id,documentRevision]);
  useEffect(() => {
    const record = models.get(id); if (!record) return;
    if (record.model.getLanguageId() !== language) monaco.editor.setModelLanguage(record.model, language);
    if (record.model.getValue() !== code) {
      record.model.pushStackElement();
      record.model.pushEditOperations([], [{ range: record.model.getFullModelRange(), text: code }], () => null);
      record.model.pushStackElement();
    }
  }, [id, code, language]);
  useEffect(() => {
    fontSize.current = normalizeEditorFontSize(preferences?.fontSize);
    models.get(id)?.editor?.updateOptions(editorFontOptions(fontSize.current));
  }, [id, preferences?.fontSize, documentRevision]);
  useEffect(() => { editorPreferences.set(id, preferences); applyTheme(preferences,container.current?.ownerDocument.defaultView??window); models.get(id)?.editor?.updateOptions({ fontFamily: preferences?.fontFamily ?? "'JetBrains Mono', 'Cascadia Code', 'Fira Code', Consolas, 'Courier New', monospace", wordWrap: preferences?.wordWrap ? "on" : "off", minimap: { enabled: !!preferences?.minimap }, lineNumbers: preferences?.lineNumbers === false ? "off" : "on", tabSize: preferences?.tabSize ?? 4, readOnly: preferences?.readOnly ?? false, quickSuggestions: preferences?.autocomplete !== false, suggestOnTriggerCharacters: preferences?.autocomplete !== false, inlineSuggest: { enabled: !!preferences?.aiAutocomplete } }); }, [id, preferences,documentRevision]);
  useEffect(() => {
    const record = models.get(id); if (!record) return;
    const renderMarkers = () => {
      if (record.model.isDisposed()) return;
      monaco.editor.setModelMarkers(record.model, "datapyn", syntaxDiagnostics.snapshot(id).markers.map(marker => ({ startLineNumber: marker.start_line, startColumn: marker.start_column, endLineNumber: marker.end_line, endColumn: marker.end_column, message: marker.message, severity: marker.severity === "warning" ? monaco.MarkerSeverity.Warning : marker.severity === "info" ? monaco.MarkerSeverity.Info : monaco.MarkerSeverity.Error })));
    };
    const unsubscribe = syntaxDiagnostics.subscribe(id, renderMarkers); renderMarkers();
    return unsubscribe;
  }, [id, documentRevision]);
  return <div className="monaco-block" ref={container} style={{ height }} aria-label={`Editor ${language}`} />;
});
