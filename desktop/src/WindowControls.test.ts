import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";
import { setLocale } from "./i18n";
import { ownTitleBar, titleBarArea, watchScale, WindowControls } from "./WindowControls";

afterEach(() => setLocale("pt-BR"));

describe("window controls", () => {
  it("keeps the native title bar unless the host gives it up", () => expect(ownTitleBar).toBe(false));

  it("measures the buttons from the top right corner, in physical pixels", () => {
    expect(titleBarArea({ top: 0, right: 1440, width: 138, height: 48 }, 1440, 1)).toEqual({ right: 0, top: 0, width: 138, height: 48 });
    expect(titleBarArea({ top: 0, right: 960, width: 138, height: 53.3333 }, 960, 1.5)).toEqual({ right: 0, top: 0, width: 207, height: 80 });
  });

  it("notices each new scale, even when the size of the page stays the same", () => {
    const listening = new Map<string, () => void>();
    const view = { devicePixelRatio: 1, matchMedia: (media: string) => ({
      addEventListener: (_: string, listener: () => void) => listening.set(media, listener),
      removeEventListener: () => listening.delete(media),
    }) as unknown as MediaQueryList };
    const seen: number[] = [], stop = watchScale(view, () => seen.push(view.devicePixelRatio));
    for (const scale of [1.5, 1.25]) {
      const [listener] = listening.values();
      view.devicePixelRatio = scale;
      listener();
    }
    expect(seen).toEqual([1.5, 1.25]);
    expect([...listening.keys()]).toEqual(["(resolution: 1.25dppx)"]);
    stop();
    expect(listening.size).toBe(0);
  });

  it("leaves out of the draggable area whatever is inside its boxes", () => {
    const css = readFileSync(new URL("./windowControls.css", import.meta.url), "utf8").replace(/\/\*[^]*?\*\//g, "");
    const [first, ...rest] = [...css.matchAll(/([^{}]+)\{[^{}]*app-region:\s*([\w-]+)/g)].map(([, selectors, value]) => ({ value, selectors: selectors.trim().split(/,\s*/) }));
    expect(first).toEqual({ value: "initial", selectors: ["", "::before", "::after"].map(part => `:where([data-title-bar]) *${part}`) });
    // "none" would count as "no-drag".
    expect(rest.map(({ value }) => value)).toEqual(["drag", "no-drag", "no-drag"]);
  });

  it("orders and names the buttons as Windows does, in both languages", () => {
    const labels = () => [...renderToStaticMarkup(createElement(WindowControls)).matchAll(/aria-label="([^"]+)"/g)].map(match => match[1]);
    expect(labels()).toEqual(["Minimizar", "Maximizar", "Fechar"]);
    setLocale("en-US");
    expect(labels()).toEqual(["Minimize", "Maximize", "Close"]);
  });
});
