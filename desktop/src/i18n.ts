import { useCallback, useSyncExternalStore } from "react";
import portuguese from "../../source/src/language/pt-BR.json";
import english from "../../source/src/language/en-US.json";
import additions from "./i18nEnglish.json";
import features from "./featureEnglish.json";
import interfaceMessages from "./messagesEnglish.json";
import runtimeMessages from "./runtimePortuguese.json";
import { loadPreferences } from "./preferences";

export type Locale = "pt-BR" | "en-US";
type Variables = Record<string, string | number>;
type Dictionary = Record<string, string>;
const listeners = new Set<() => void>();
// The first session and startup errors are created before React applies the preferences.
let locale: Locale = typeof document === "undefined" ? "pt-BR" : loadPreferences().locale;
if(typeof document !== "undefined") document.documentElement.lang = locale;
// No prototype: runtime messages are looked up here too, and one can be "constructor".
const dictionary = (...entries:Dictionary[]):Dictionary => Object.assign(Object.create(null),...entries);
const ptKeys = dictionary(), enKeys = dictionary(), enText = dictionary(), ptText = dictionary();
// The runtime writes its errors in English, so their dictionary goes from English to Portuguese.
const messages = dictionary(interfaceMessages,...Object.entries(runtimeMessages).map(([source,translated]) => ({[translated]:source})));
const newEnglish = dictionary(features,additions,messages);
const normal = (text: string) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[&:.…]/g, "").replace(/\s+/g, " ").trim().toLowerCase();
function flatten(value: unknown, target: Dictionary, prefix = "") {
  if (!value || typeof value !== "object") return;
  Object.entries(value).forEach(([key,item]) => { const path = prefix ? `${prefix}.${key}` : key; if(typeof item === "string") target[path] = item.replace(/&(?=\w)/g, ""); else flatten(item,target,path); });
}
flatten(portuguese,ptKeys); flatten(english,enKeys);
Object.entries(ptKeys).forEach(([key,text]) => { if(enKeys[key]) {enText[normal(text)] = enKeys[key];ptText[normal(enKeys[key])]=text;} });
// A known source is already Portuguese. Without this, "séries" would match the English "Series" of another text.
const sources = new Set([...Object.values(ptKeys),...Object.keys(newEnglish)]);
/** "Linhas|traço" tells apart equal Portuguese words that need different translations. */
const CONTEXT = /\|[\p{L} ]+$/u;
Object.entries(newEnglish).forEach(([text,translated]) => {
  // Near matches ignore case, so a fragment such as the file name "gráfico" must not replace the label "Gráfico".
  const fragment = CONTEXT.test(text) || /^\p{Ll}/u.test(text), near = normal(text), reverse = normal(translated);
  if(!fragment || !(near in enText)) enText[near] = translated;
  if(!fragment || !(reverse in ptText)) ptText[reverse] = text.replace(CONTEXT,"");
});
// "..." is one of the texts and has nothing left to compare, so it would be the near match of every empty text.
delete enText[""];delete ptText[""];
function known(text:string, selected:Locale):string|undefined {
  return selected === "en-US" ? enKeys[text] ?? newEnglish[text] ?? enText[normal(text)]
    : ptKeys[text] ?? (sources.has(text) ? text.replace(CONTEXT,"") : ptText[normal(text)]);
}

// Status messages and errors arrive already composed, such as "Aberto: vendas.sql" or "Unknown variable: vendas".
// The messages with variables are matched as patterns, in both languages, starting with the most specific one.
const literal = (text:string) => text.replace(/\{\w+\}/g,"");
const templates = Object.entries(messages)
  .filter(([source]) => /\{\w+\}/.test(source))
  .flatMap(([source,translated]) => [{source,text:source},{source,text:translated}])
  .sort((left,right) => literal(right.text).length - literal(left.text).length)
  .map(({source,text}) => {
    const names:string[] = [], pattern = text.split(/\{(\w+)\}/).map((part,index,parts) => {
      // A name at the start stops at ": ", so that it does not take the title of the error with it.
      if(index % 2) {names.push(part);return index === 1 && !parts[0] ? "((?:(?!: )[^])+?)" : "([^]+?)";}
      return part.replace(/[.*+?^${}()|[\]\\]/g,"\\$&");
    }).join("");
    return {source,names,pattern:new RegExp(`^${pattern}$`)};
  });
/** The other values are names, paths and counts: a tab called "Linhas" keeps its name. */
const MESSAGE_VARIABLES = new Set(["error","reason","detail"]);
/** Some services keep the name of the exception: "ValueError: Invalid package version". */
const EXCEPTION = /^[A-Z]\w*(?:Error|Exception)$/;
function composed(message:string, selected:Locale, depth:number):string {
  const template = templates.find(item => item.pattern.test(message)), separator = message.indexOf(": ");
  if(template) {
    const values = template.pattern.exec(message)!.slice(1);
    return (selected === "en-US" ? newEnglish[template.source] : template.source).replace(/\{(\w+)\}(\.?)/g,(_match,name:string,period:string) => {
      const value = values[template.names.indexOf(name)], shown = MESSAGE_VARIABLES.has(name) ? resolve(value,selected,depth + 1) : value;
      return shown.endsWith(".") ? shown : shown + period;
    });
  }
  if(separator > 0) {
    // Runtime errors join a title and a detail: "Dados inválidos: @cliente: valor obrigatório não preenchido".
    const start = message.slice(0,separator), title = known(start,selected) ?? (EXCEPTION.test(start) ? start : undefined);
    if(title !== undefined) return `${title}: ${resolve(message.slice(separator + 2),selected,depth + 1)}`;
  }
  return message;
}
/** A database error can repeat ": " thousands of times, but only its first parts are messages of the application. */
const MAX_DEPTH = 4;
const resolve = (text:string, selected:Locale, depth:number):string => known(text,selected) ?? (depth < MAX_DEPTH ? composed(text,selected,depth) : text);
const composedMessages = new Map<string,string>();
function translateMessage(text:string, selected:Locale):string {
  const key = `${selected} ${text}`;
  let result = composedMessages.get(key);
  if(result === undefined) {
    if(composedMessages.size >= 500) composedMessages.clear();
    composedMessages.set(key,result = composed(text,selected,0));
  }
  return result;
}

export function getLocale(): Locale { return locale; }
export function setLocale(value: Locale) {
  const next: Locale = value === "en-US" ? "en-US" : "pt-BR";
  if(next === locale) return;
  locale = next;
  if(typeof document !== "undefined") document.documentElement.lang = next;
  listeners.forEach(listener=>listener());
}
export function subscribeLocale(listener:()=>void) { listeners.add(listener); return ()=>{listeners.delete(listener);}; }
export function useLocale(): Locale { return useSyncExternalStore(subscribeLocale,getLocale,getLocale); }
export function translate(keyOrPortuguese:string, variables:Variables = {}, selected:Locale = locale):string {
  const source = known(keyOrPortuguese,selected) ?? translateMessage(keyOrPortuguese,selected);
  return source.replace(/\{(\w+)\}/g,(match,key)=>key in variables ? String(variables[key]) : match);
}
/** Both languages use the singular only for one: "1 coluna", "0 colunas", "2 colunas". */
export function translateCount(count:number, one:string, many:string, variables:Variables = {}):string {
  return translate(count === 1 ? one : many,{count:count.toLocaleString(locale),...variables});
}
export function useTranslation() { const current = useLocale(); const t = useCallback((source:string,vars?:Variables)=>translate(source,vars,current),[current]); return {t,locale:current}; }
/** Used by settings search to match labels in either supported language. */
export function localizedSearch(query:string,...labels:string[]):boolean {
  const needle=normal(query); return !needle||labels.some(label=>normal(translate(label,{},"pt-BR")).includes(needle)||normal(translate(label,{},"en-US")).includes(needle));
}
