import { useEffect, useRef, useState } from "react";
import { Channel, invoke } from "@tauri-apps/api/core";
import { translate as t, useLocale } from "./i18n";
import "./windowControls.css";

type TitleBarButton = "minimize" | "maximize" | "close";
export interface TitleBarState { hovered: TitleBarButton | null; pressed: boolean; maximized: boolean; active: boolean }

/** On Windows the header is the title bar. Other systems keep the native one. */
export const ownTitleBar = (globalThis as { __DATAPYN_TITLE_BAR__?: boolean }).__DATAPYN_TITLE_BAR__ === true;

/** Physical pixels from the top right corner, the reference that survives a resize. */
export function titleBarArea(box: Pick<DOMRect, "top" | "right" | "width" | "height">, viewportWidth: number, scale: number) {
  const [right, top, width, height] = [viewportWidth - box.right, box.top, box.width, box.height].map(value => Math.round(value * scale));
  return { right, top, width, height };
}

/** Calls back when the scale changes. Another monitor can change it alone, which is not a resize. */
export function watchScale(view: Pick<Window, "devicePixelRatio" | "matchMedia">, changed: () => void) {
  let query: MediaQueryList;
  const watch = () => {
    query = view.matchMedia(`(resolution: ${view.devicePixelRatio}dppx)`);
    query.addEventListener("change", update);
  };
  const stop = () => query.removeEventListener("change", update);
  const update = () => { stop(); watch(); changed(); };
  watch();
  return stop;
}

const shapes: Record<TitleBarButton | "restore", string> = {
  minimize: "M.5 5.5h9",
  maximize: "M2 .5h6A1.5 1.5 0 0 1 9.5 2v6A1.5 1.5 0 0 1 8 9.5H2A1.5 1.5 0 0 1 .5 8V2A1.5 1.5 0 0 1 2 .5z",
  restore: "M2 2.5h4A1.5 1.5 0 0 1 7.5 4v4A1.5 1.5 0 0 1 6 9.5H2A1.5 1.5 0 0 1 .5 8V4A1.5 1.5 0 0 1 2 2.5zM2.6 .5H8A1.5 1.5 0 0 1 9.5 2v5.4",
  close: "M.5.5l9 9M9.5.5l-9 9",
};

/** The page paints the buttons; the host answers the pointer over them (window_frame.rs). */
export function WindowControls() {
  useLocale();
  const container = useRef<HTMLDivElement>(null);
  const [state, setState] = useState<TitleBarState>({ hovered: null, pressed: false, maximized: false, active: true });
  useEffect(() => {
    const element = container.current;
    if (!element) return;
    let reported = "";
    const page = new Channel<TitleBarState>(setState);
    const report = () => {
      const area = titleBarArea(element.getBoundingClientRect(), window.innerWidth, window.devicePixelRatio), key = JSON.stringify(area);
      if (key === reported) return;
      reported = key;
      void invoke("title_bar_controls", { area, page }).catch(() => { reported = ""; });
    };
    // The interface size changes the height.
    const sizes = new ResizeObserver(report);
    sizes.observe(element);
    window.addEventListener("resize", report);
    const stopScale = watchScale(window, report);
    return () => { sizes.disconnect(); window.removeEventListener("resize", report); stopScale(); };
  }, []);
  const button = (name: TitleBarButton, label: string, shape = shapes[name]) => <button type="button" tabIndex={-1} aria-label={label}
    className={`${name}${state.hovered === name ? state.pressed ? " pressed" : " hovered" : ""}`} onClick={() => void invoke("title_bar_press", { button: name })}>
    <svg viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d={shape}/></svg></button>;
  return <div ref={container} className={`window-controls${state.active ? "" : " inactive"}`}>
    {button("minimize", t("Minimizar"))}
    {button("maximize", t(state.maximized ? "Restaurar" : "Maximizar"), state.maximized ? shapes.restore : undefined)}
    {button("close", t("Fechar"))}
  </div>;
}
