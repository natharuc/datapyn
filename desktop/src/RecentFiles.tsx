import { FolderOpen } from "lucide-react";
import { importFileName } from "./dataImport";
import { translate as t } from "./i18n";
import { Modal } from "./PanelControls";

/** Name first: paths in the same folder differ only at the end, so a long folder loses its start. */
export function RecentFiles({ files, onOpen, onReveal, onClear, onClose }: {
  files: string[];
  onOpen: (path: string) => void;
  onReveal: (path: string) => void;
  onClear: () => void;
  onClose: () => void;
}) {
  return <Modal title={t("Recentes")} className="recent-files" onClose={onClose}>
    {files.length ? <ul>{files.map(path => {
      const name = importFileName(path), folder = path.slice(0, -name.length).replace(/[\\/]$/, "");
      return <li key={path}>
        <button type="button" className="recent-file" title={path} onClick={() => onOpen(path)}><span>{name}</span><small><bdi>{folder}</bdi></small></button>
        <button type="button" className="icon-button" title={t("Mostrar na pasta")} aria-label={`${t("Mostrar na pasta")}: ${name}`} onClick={() => onReveal(path)}><FolderOpen size={15} /></button>
      </li>;
    })}</ul> : <p className="recent-empty">{t("Nenhum arquivo recente.")}</p>}
    {files.length > 0 && <footer className="modal-footer"><button type="button" onClick={onClear}>{t("Limpar recentes")}</button></footer>}
  </Modal>;
}
