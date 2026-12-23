import {afterEach,describe,it,expect} from "vitest";
import {setLocale} from "./i18n";
import {readNotificationFlags,savedTemplate,saveNotificationFlags,shownTemplate} from "./notificationPreferences";
afterEach(()=>setLocale("pt-BR"));
describe("canonical notification preferences",()=>{
  it("turns flags off without resetting templates or transports",async()=>{
    const settings={enabled:true,sound:true,success_title:"{{tab_name}}",telegram:{enabled:true,chat_id:"test"}},requests:unknown[]=[];
    const transport={request:async<T>(method:string,params?:unknown)=>{requests.push({method,params});return {settings} as T;},subscribe:async()=>()=>{}};
    expect(await readNotificationFlags(transport)).toEqual({notifications:true,notificationSound:true});
    await saveNotificationFlags(transport,{notifications:false,notificationSound:false});
    expect(requests.at(-1)).toEqual({method:"notifications.settings.set",params:{settings:{...settings,enabled:false,sound:false}}});
  });
  it("shows the unedited messages in the interface language and saves them unchanged",()=>{
    const success="Concluído! {{rows}} linhas retornadas",error="Erro: {{error}}";
    expect([success,error].map(shownTemplate)).toEqual([success,error]);
    setLocale("en-US");
    expect([success,error].map(shownTemplate)).toEqual(["Complete! {{rows}} rows returned","Error: {{error}}"]);
    expect([success,error].map(shownTemplate).map(savedTemplate)).toEqual([success,error]);
    for(const edited of ["Erro","Salvo","{{rows}} linhas"])expect([shownTemplate(edited),savedTemplate(edited)]).toEqual([edited,edited]);
  });
});
