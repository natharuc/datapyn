/** How each AI agent learns about the MCP server of DataPyn. */
export interface CommandLine { program: string; arguments: string[]; in_terminal: boolean; folder: string }
export interface AgentClient { id: string; name: string; icon?: string; where: string; setup: (command: CommandLine) => string }

/** cmd, PowerShell and Git Bash all accept a Windows path between double quotes. */
const quoted = (part: string) => /^[\w./:=@%+,-]+$/.test(part) ? part
  : /^([A-Za-z]:)?\\/.test(part) ? `"${part}"` : `'${part.replaceAll("'", `'\\''`)}'`;
const inTerminal = (command: string) => ({ program, arguments: first }: CommandLine) =>
  `${command} ${[program, ...first, "mcp"].map(quoted).join(" ")}`;
const inFile = (root: string, details: Record<string, unknown> = {}) => ({ program, arguments: first }: CommandLine) =>
  JSON.stringify({ [root]: { datapyn: { ...details, command: program, args: [...first, "mcp"] } } }, null, 2);

const TERMINAL = "Cole no terminal e pressione Enter.";
export const AGENT_CLIENTS: AgentClient[] = [
  { id: "claude-code", name: "Claude Code", icon: "claude", where: TERMINAL, setup: inTerminal("claude mcp add --transport stdio --scope user datapyn --") },
  { id: "claude-desktop", name: "Claude Desktop", icon: "claude", where: "No Claude, abra Configurações → Desenvolvedor → Editar configuração e acrescente:", setup: inFile("mcpServers") },
  { id: "codex", name: "Codex", icon: "codex", where: TERMINAL, setup: inTerminal("codex mcp add datapyn --") },
  { id: "cursor", name: "Cursor", icon: "cursor", where: "Acrescente ao arquivo ~/.cursor/mcp.json:", setup: inFile("mcpServers") },
  { id: "vscode", name: "VS Code", icon: "copilot", where: "No VS Code, execute “MCP: Open User Configuration” e acrescente:", setup: inFile("servers", { type: "stdio" }) },
  { id: "copilot", name: "Copilot CLI", icon: "copilot", where: "Acrescente ao arquivo ~/.copilot/mcp-config.json:", setup: inFile("mcpServers", { type: "stdio", tools: ["*"] }) },
  { id: "gemini", name: "Gemini CLI", where: TERMINAL, setup: inTerminal("gemini mcp add -s user datapyn") },
  { id: "other", name: "Outro", where: "Cadastre um servidor MCP local (stdio) com estes dados:", setup: inFile("mcpServers") },
];
