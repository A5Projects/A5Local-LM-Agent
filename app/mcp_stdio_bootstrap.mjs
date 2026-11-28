// Keep this third-party server's console logging off the MCP protocol stream.
// The installed server itself is left untouched.
import { pathToFileURL } from "node:url";
console.log = console.error;
console.info = console.error;
console.debug = console.error;
await import(pathToFileURL(process.argv[2]).href);
// mrkrsl/web-search-mcp closes its browser instances in its SIGTERM handler.
process.stdin.on("end", () => process.emit("SIGTERM"));
