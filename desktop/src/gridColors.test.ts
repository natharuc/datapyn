import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { chartThemeConfig } from "./chartModel";
import { GRID_COLORS } from "./gridColors";

const css = readFileSync(new URL("./theme.css", import.meta.url), "utf8");
const [dark, light] = css.split(":root[data-theme=light]");
const tokens = (block: string) => Object.fromEntries([...block.matchAll(/--([\w-]+):\s*(#[\da-f]{3,8});/gi)].map(([, name, value]) => [name, value.length === 4 ? `#${[...value.slice(1)].map(digit => digit + digit).join("")}` : value]));
const luminance = (color: string) => [1, 3, 5].map(start => parseInt(color.slice(start, start + 2), 16) / 255).map(value => value <= .04045 ? value / 12.92 : ((value + .055) / 1.055) ** 2.4).reduce((sum, value, index) => sum + value * [.2126, .7152, .0722][index], 0);
const contrast = (a: string, b: string) => (Math.max(luminance(a), luminance(b)) + .05) / (Math.min(luminance(a), luminance(b)) + .05);

describe.each([["dark", tokens(dark)], ["light", tokens(light)]] as const)("%s canvas colors", (theme, token) => {
  const grid = GRID_COLORS[theme];
  it("repeats the workbench tokens", () => {
    expect(grid).toMatchObject({ bgCell: token.input, bgHeader: token.card, bgHeaderHovered: token.hover, accentLight: token.selected, textDark: token.text, textMedium: token.muted, textLight: token.dim, borderColor: token["border-muted"] });
    expect(chartThemeConfig({}, theme === "light")).toMatchObject({ background_color: token.input });
  });
  it("keeps cell and header text readable, selected or not", () => {
    for (const [text, surface] of [[grid.textDark, grid.bgCell], [grid.textDark, grid.accentLight], [grid.textMedium, grid.bgCell], [grid.textLight, grid.bgCell], [grid.textHeader, grid.bgHeader], [grid.textHeader, grid.bgHeaderHasFocus], [grid.bgIconHeader, grid.bgHeader]] as const) expect(contrast(text, surface), `${text} on ${surface}`).toBeGreaterThanOrEqual(4.5);
  });
});
