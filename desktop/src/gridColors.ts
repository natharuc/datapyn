/** Canvas cannot read CSS variables. These are the tokens of theme.css, checked by gridColors.test.ts. */
export const GRID_COLORS = {
  dark: {
    accentColor: "#abc6df", accentLight: "#303b49", bgCell: "#1e2024", bgCellMedium: "#222529",
    bgHeader: "#292c31", bgHeaderHasFocus: "#303b49", bgHeaderHovered: "#33373e", bgIconHeader: "#979da6",
    textDark: "#dedfe3", textMedium: "#a7abb3", textLight: "#979da6", textHeader: "#dedfe3",
    borderColor: "#34373d", horizontalBorderColor: "#34373d",
  },
  light: {
    accentColor: "#416888", accentLight: "#e4edf7", bgCell: "#ffffff", bgCellMedium: "#f4f6fa",
    bgHeader: "#edf1f7", bgHeaderHasFocus: "#e4edf7", bgHeaderHovered: "#e5ebf3", bgIconHeader: "#5f6b7b",
    textDark: "#29313a", textMedium: "#536174", textLight: "#5f6b7b", textHeader: "#29313a",
    borderColor: "#d8e0eb", horizontalBorderColor: "#d8e0eb",
  },
} as const;
