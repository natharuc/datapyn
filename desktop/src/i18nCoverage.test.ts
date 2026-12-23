import {readdirSync,readFileSync} from "node:fs";
import ts from "typescript";
import {describe,expect,it} from "vitest";
import portuguese from "../../source/src/language/pt-BR.json";
import additions from "./i18nEnglish.json";
import features from "./featureEnglish.json";
import messages from "./messagesEnglish.json";
import runtimeMessages from "./runtimePortuguese.json";
import {translate} from "./i18n";
import splash from "./splashEnglish.json";

/** Every text of the interface is written in Portuguese and needs an entry in one of the dictionaries. */
interface Text {place:string;text:string;translated:boolean;shown:boolean}

/** Names, units and shortcuts that are the same in both languages. A language is shown by its own name. */
const UNTRANSLATED=new Set(["DataPyn","datapyn.com","github.com/natharuc/datapyn","DataFrames / Series","Português (Brasil)","STARTTLS","SSL","KiB","MiB","Ctrl O","Ctrl S",
  "Tauri · React · Monaco · Dockview · Plotly","SQL Server · PostgreSQL · MySQL · MariaDB · SQLite · Databricks · Elasticsearch · Azure Cosmos DB · MongoDB"]);
const TRANSLATORS=["translate","featureTranslate","translateCount"];
/** Attributes the browser shows or reads aloud. */
const ATTRIBUTES=new Set(["title","aria-label","aria-description","placeholder","alt","label"]);

function legacyTexts(value:unknown,into:string[]=[]):string[] {
  if(typeof value==="string")into.push(value.replace(/&(?=\w)/g,""));
  else if(value && typeof value==="object")Object.values(value).forEach(item=>legacyTexts(item,into));
  return into;
}
// The runtime writes its errors in English, so their dictionary goes from English to Portuguese.
const fromRuntime=Object.fromEntries(Object.entries(runtimeMessages).map(([source,text])=>[text,source]));
const dictionary:Record<string,string>={...features,...additions,...messages,...fromRuntime};
const sources=new Set([...Object.keys(dictionary),...legacyTexts(portuguese)]);

const wordsOf=(texts:string[])=>new Set(texts.flatMap(text=>text.replace(/\{\w+\}/g," ").toLowerCase().match(/\p{L}{2,}/gu)??[]));
const englishWords=wordsOf(Object.values({...dictionary,...splash}));
const portugueseWords=new Set([...wordsOf(Object.keys({...dictionary,...splash}))].filter(word=>!englishWords.has(word)));
/** Colors, SQL keywords and lowercase identifiers can contain the letters of a Portuguese word. */
const looksPortuguese=(text:string)=>/[ãõçáéíóúâêôà]/i.test(text)||!/^(?:#[0-9a-fA-F]+|[a-z]+|[^a-z]+)$/.test(text)&&[...wordsOf([text])].some(word=>portugueseWords.has(word));
const english=(text:string)=>(splash as Record<string,string>)[text] ?? translate(text,{},"en-US");

/** `Fechar ${title}` is checked as "Fechar 1", which is how a composed message reaches the translator. */
function sample(node:ts.Node):string|undefined {
  if(ts.isStringLiteralLike(node))return node.text;
  if(ts.isTemplateExpression(node))return node.head.text+node.templateSpans.map(span=>`1${span.literal.text}`).join("");
  return ts.isJsxText(node)?node.text.replace(/\s+/g," ").trim():undefined;
}
function shownDirectly(node:ts.Node):boolean {
  if(ts.isJsxText(node))return true;
  let parent=node.parent;
  while(ts.isConditionalExpression(parent)||ts.isParenthesizedExpression(parent)||ts.isBinaryExpression(parent)||ts.isTemplateSpan(parent)||ts.isTemplateExpression(parent))parent=parent.parent;
  if(ts.isJsxExpression(parent))parent=parent.parent;
  if(ts.isJsxElement(parent)||ts.isJsxFragment(parent))return true;
  // Components receive the Portuguese source and translate it themselves.
  return ts.isJsxAttribute(parent) && ATTRIBUTES.has(parent.name.getText()) && /^[a-z]/.test(parent.parent.parent.tagName.getText());
}
/** The column filter keeps both languages side by side: phrase(locale,"não nulo","not null"). */
function bilingual(call:ts.CallExpression):boolean {
  const [pt,en]=call.arguments.slice(-2).map(sample);
  return call.arguments.length>1 && pt!==undefined && en!==undefined && /^(text|phrase)$/.test(call.expression.getText()) && !looksPortuguese(en);
}
function texts(file:string):Text[] {
  const source=ts.createSourceFile(file,readFileSync(new URL(file,import.meta.url),"utf8"),ts.ScriptTarget.Latest,true,file.endsWith("x")?ts.ScriptKind.TSX:ts.ScriptKind.TS);
  const translators=new Set([...TRANSLATORS,"t"]),found:Text[]=[];
  const visit=(node:ts.Node,translated:boolean)=>{
    if(ts.isImportDeclaration(node)||ts.isLiteralTypeNode(node))return;
    if(ts.isCallExpression(node)){
      if(bilingual(node))return;
      const call=ts.isIdentifier(node.expression)&&translators.has(node.expression.text),count=node.expression.getText()==="translateCount";
      visit(node.expression,false);
      node.arguments.forEach((argument,index)=>visit(argument,call&&(count?index===1||index===2:index===0)));
      return;
    }
    const text=sample(node);
    if(text && /\p{L}{2}/u.test(text))found.push({place:`${file.slice(2)}:${source.getLineAndCharacterOfPosition(node.getStart()).line+1}`,text,translated,shown:!translated&&shownDirectly(node)});
    // Conditions and lookups inside t(…) choose a text, they are not texts themselves.
    if(ts.isConditionalExpression(node)){visit(node.condition,false);visit(node.whenTrue,translated);visit(node.whenFalse,translated);}
    else if(ts.isPropertyAssignment(node))visit(node.initializer,translated);
    else if(ts.isElementAccessExpression(node)){visit(node.expression,translated);visit(node.argumentExpression,false);}
    else if(ts.isBinaryExpression(node)){const chooses=/^(\|\||\?\?|&&|\+)$/.test(node.operatorToken.getText());visit(node.left,chooses&&translated);visit(node.right,chooses&&translated);}
    else ts.forEachChild(node,child=>visit(child,translated));
  };
  ts.forEachChild(source,function aliases(node):void {
    if(ts.isImportSpecifier(node)&&TRANSLATORS.includes((node.propertyName??node.name).text))translators.add(node.name.text);
    ts.forEachChild(node,aliases);
  });
  visit(source,false);
  return found;
}
const files=readdirSync(new URL(".",import.meta.url)).filter(name=>/\.tsx?$/.test(name)&&!/\.test\.tsx?$|\.d\.ts$|TestFixture\.tsx$/.test(name));
const all=files.flatMap(file=>texts(`./${file}`)).filter(item=>!UNTRANSLATED.has(item.text));
const report=(items:Text[])=>[...new Set(items.map(item=>`${item.place} ${item.text}`))];

describe("interface texts in both languages",()=>{
  it("reads the texts of the whole interface",()=>{
    expect(all.filter(item=>item.translated).length).toBeGreaterThan(1200);
  });
  it("has English for every text passed to the translator",()=>{
    expect(report(all.filter(item=>item.translated && !sources.has(item.text) && !(item.place.startsWith("splash.ts") && item.text in splash)))).toEqual([]);
  });
  it("has English for every Portuguese text or message written outside the screens",()=>{
    expect(report(all.filter(item=>!item.translated && looksPortuguese(item.text) && !sources.has(item.text) && looksPortuguese(english(item.text))))).toEqual([]);
  });
  it("keeps capitals and final punctuation, which a near match can change",()=>{
    const shape=(text:string)=>{
      const letters=text.replace(/\{\w+\}/g,"").match(/\p{L}/gu) ?? [""],capitals=letters.length>3&&letters.every(letter=>letter===letter.toUpperCase());
      return `${capitals} ${letters[0]===letters[0].toUpperCase()} ${text.replace("...","…").match(/[.…:!?]*$/)![0]}`;
    };
    expect(report(all.filter(item=>(item.translated||looksPortuguese(item.text)) && /^\P{Ll}| /u.test(item.text) && english(item.text)!==item.text && shape(english(item.text))!==shape(item.text)))).toEqual([]);
  });
  it("keeps the same variables and has no empty or repeated entry",()=>{
    const variables=(text:string)=>(text.match(/\{\w+\}/g) ?? []).sort();
    expect(Object.entries(dictionary).filter(([source,text])=>!text.trim()||`${variables(source)}`!==`${variables(text)}`)).toEqual([]);
    const entries=[features,additions,messages,fromRuntime] as Record<string,string>[];
    expect(Object.keys(fromRuntime)).toHaveLength(Object.keys(runtimeMessages).length);
    expect(entries.flatMap((entry,index)=>Object.keys(entry).filter(key=>entries.slice(index+1).some(other=>key in other&&other[key]!==entry[key])))).toEqual([]);
  });
  it("writes Portuguese with its accents",()=>{
    const plain=(word:string)=>word.normalize("NFD").replace(/[\u0300-\u036f]/g,"");
    const texts=[...sources].filter(text=>!/[@#_]|^[a-z]+$/.test(text)),accented=new Set([...wordsOf(texts.map(text=>text.replace(/\p{L}+-l[oa]s?/gu," ")))].filter(word=>plain(word)!==word).map(plain));
    // Words that are right with and without the accent, as in "esta aba está". Series is the pandas type.
    const both=new Set(["as","esta","pode","series"]);
    expect(texts.filter(text=>[...wordsOf([text])].some(word=>accented.has(word)&&plain(word)===word&&!both.has(word)))).toEqual([]);
  });
  it("shows no Portuguese text without passing it through the translator",()=>{
    expect(report(all.filter(item=>item.shown && looksPortuguese(item.text)))).toEqual([]);
  });
});
