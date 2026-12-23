import {createElement,type ReactNode} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {afterEach,describe,expect,it,vi} from "vitest";
vi.mock("./PanelControls",()=>({Modal:({title,children}:{title:string;children:ReactNode})=>createElement("section",{"aria-label":title},children)}));
import {ConnectionDialog} from "./ConnectionDialog";
import {setLocale,type Locale} from "./i18n";

function dialog(mode:"connect"|"save",locale:Locale) {
  setLocale(locale);
  return renderToStaticMarkup(createElement(ConnectionDialog,{mode,onConnect:async()=>{},onClose:()=>{}}));
}
afterEach(()=>{setLocale("pt-BR");});

describe("Connection dialog",()=>{
  it("says that a connection made without saving is only for the tab",()=>{
    const portuguese=dialog("connect","pt-BR"),english=dialog("connect","en-US");
    expect(portuguese).toContain("Nome (opcional)");
    expect(portuguese).toContain("Vale só para esta aba. Para guardar, use Nova conexão em Conexões.");
    expect(english).toContain("Name (optional)");
    expect(english).toContain("Used only in this tab. To keep it, use New connection under Connections.");
  });
  it("requires a name only to save the connection",()=>{
    expect(dialog("save","pt-BR")).toContain("Nome <input required=\"\"");
    expect(dialog("save","pt-BR")).not.toContain("Vale só para esta aba");
    expect(dialog("connect","pt-BR")).toContain("Nome (opcional) <input value=\"\"");
  });
});
