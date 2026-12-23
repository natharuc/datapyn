import React from "react";
import ReactDOM from "react-dom/client";
import { App,workspace } from "./App";
import {AppErrorBoundary} from "./AppErrorBoundary";
import {ownTitleBar,WindowControls} from "./WindowControls";
import {featureTranslate as t} from "./featureTranslations";
import "./styles.css";

function reportUnexpectedError(){
  const message=t("Ocorreu um erro inesperado. Se algo não responder, reabra o aplicativo.");
  if(workspace.getSnapshot().message !== message)workspace.message(message);
}

// The window can still be moved and closed if the interface stops.
if(ownTitleBar)document.documentElement.dataset.titleBar="own";
ReactDOM.createRoot(document.getElementById("root")!).render(<React.StrictMode>{ownTitleBar && <WindowControls/>}<AppErrorBoundary onUnexpectedError={reportUnexpectedError}><App /></AppErrorBoundary></React.StrictMode>);
