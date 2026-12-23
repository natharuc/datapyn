import { translate } from "./i18n";
/** Chart options are saved by their English names. */
const aliases:Record<string,string>={sum:"Soma",mean:"Média",min:"Mínimo",max:"Máximo",count:"Contagem",median:"Mediana",default:"Padrão",categorical:"Categórica",teal:"Verde-azulada",warm:"Quente",ocean:"Oceano"};
export function featureTranslate(source:string,variables?:Record<string,string|number>) { return translate(aliases[source]??source,variables); }
