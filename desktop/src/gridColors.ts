/** Canvas cannot read CSS variables. These are the tokens of theme.css, checked by gridColors.test.ts. */
export const GRID_COLORS = {
  dark: {
    accentColor: "#9ab7ff", accentLight: "#223a78", bgCell: "#1c1f23", bgCellMedium: "#23272c",
    bgHeader: "#282c32", bgHeaderHasFocus: "#223a78", bgHeaderHovered: "#31363d", bgIconHeader: "#989fab",
    textDark: "#eceef2", textMedium: "#adb3bd", textLight: "#989fab", textHeader: "#eceef2",
    borderColor: "#30353c", horizontalBorderColor: "#30353c",
  },
  light: {
    accentColor: "#1f4fd6", accentLight: "#dbe5ff", bgCell: "#ffffff", bgCellMedium: "#f7f9fc",
    bgHeader: "#f1f4f9", bgHeaderHasFocus: "#dbe5ff", bgHeaderHovered: "#e4eaf4", bgIconHeader: "#5d6675",
    textDark: "#15181e", textMedium: "#4e5663", textLight: "#5d6675", textHeader: "#15181e",
    borderColor: "#dbe1ea", horizontalBorderColor: "#dbe1ea",
  },
} as const;
