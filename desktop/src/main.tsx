import React from "react";
import ReactDOM from "react-dom/client";
import { App,workspace } from "./App";
import {AppErrorBoundary} from "./AppErrorBoundary";
import {featureTranslate as t} from "./featureTranslations";
import "./styles.css";

function reportUnexpectedError(){
  const message=t("Ocorreu um erro inesperado. Se algo não responder, reabra o aplicativo.");
  if(workspace.getSnapshot().message !== message)workspace.message(message);
}

ReactDOM.createRoot(document.getElementById("root")!).render(<React.StrictMode><AppErrorBoundary onUnexpectedError={reportUnexpectedError}><App /></AppErrorBoundary></React.StrictMode>);
