import readline from "node:readline";
console.log("Fixture startup log, not an MCP response");
process.on("SIGTERM", () => process.exit(0));
readline.createInterface({input: process.stdin}).on("line", line => {
  const message = JSON.parse(line);
  const answer = result => process.stdout.write(JSON.stringify({jsonrpc: "2.0", id: message.id, result}) + "\n");
  if (message.method === "initialize") answer({protocolVersion: "2024-11-05", capabilities: {tools: {}}, serverInfo: {name: "fixture", version: "1"}});
  if (message.method === "tools/list") answer({tools: [{name: "get-web-search-summaries"}, {name: "get-single-web-page-content"}]});
  if (message.method === "tools/call") {
    if (message.params.arguments.query === "hang") return;
    if (message.params.arguments.query === "error") return answer({isError: true, content: [{type: "text", text: "Fixture search failed"}]});
    const text = message.params.name === "get-single-web-page-content" ? "page ".repeat(5000) : "**1. Fixture**\nURL: https://example.org\nDescription: Search works.";
    answer({content: [{type: "text", text}]});
  }
});
