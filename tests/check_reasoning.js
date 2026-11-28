const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../static/app.js"), "utf8");
const functions = source.slice(source.indexOf("function renderAssistantContent("), source.indexOf("function bindDropUpload("));
const context = vm.createContext({
  renderAgentTrace: () => "",
  renderMarkdown: (s) => s,
  escapeHtml: (s) => s,
});
vm.runInContext(functions, context);
const cases = JSON.parse(fs.readFileSync(path.join(__dirname, "reasoning_cases.json"), "utf8"));
for (const item of cases) {
  const parts = context.splitReasoningBlocks(item.text);
  assert.equal(parts.filter(p => p.type === "reasoning").map(p => p.text).join(""), item.thinking, item.text);
  assert.equal(parts.filter(p => p.type === "answer").map(p => p.text).join(""), item.answer, item.text);
}
const rendered = context.renderAssistantContent("<think> is literal output.", "Reason about `</think>`.");
assert.equal((rendered.match(/class="reasoning-block"/g) || []).length, 1);
assert.ok(rendered.endsWith("<think> is literal output."));
console.log(`PASS ${cases.length} shared parser cases and explicit-field rendering`);
