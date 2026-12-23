import { useState } from "react";
import { translate as t, useLocale } from "./i18n";
import { marked } from "marked";
import DOMPurify from "dompurify";
export function MarkdownBlock({ code, onChange, raw = false }: {code:string;onChange:(code:string)=>void;raw?:boolean}) {
  useLocale();
  const [editing,setEditing]=useState(false);
  return <div className="markdown-block"><button className="text-button" onClick={()=>setEditing(!editing)}>{t(raw ? editing ? "Visualizar texto" : "Editar texto" : editing ? "Visualizar Markdown" : "Editar Markdown")}</button>{editing ? <textarea value={code} onChange={e=>onChange(e.target.value)}/> : raw ? <pre>{code}</pre> : <div className="markdown-preview" dangerouslySetInnerHTML={{__html:DOMPurify.sanitize(marked.parse(code) as string)}}/>}</div>;
}
