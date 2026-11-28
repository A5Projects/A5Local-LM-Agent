import readline from "node:readline";
import { getPlatformSupport, getAvailableBackends, probe, spawn } from "@microsoft/mxc-sdk/v1";

// This host-owned launcher never evaluates workload text. MXC owns the process tree.
const lines = readline.createInterface({ input: process.stdin });
let child;
let started = false;
let cancelled = false;
const send = value => process.stdout.write(JSON.stringify(value) + "\n");
const cancel = () => { cancelled = true; child?.kill(); };
lines.on("close", cancel);
process.on("SIGTERM", cancel);
process.on("SIGINT", cancel);
lines.on("line", async line => {
  if (started) { cancel(); return; }
  started = true;
  try {
    const input = JSON.parse(line);
    if (input.action === "probe") {
      const support = getPlatformSupport(), checked = probe(input.request);
      const ok = support.isSupported && checked.tier === "base-container" && !checked.needsDaclAugmentation && !checked.error;
      send({ type: "result", ok, support, backends: getAvailableBackends(), probe: checked,
        ...(!ok ? {error: checked.error || support.reason || "Native Windows BaseContainer support is required. Legacy ACL-based fallbacks are disabled."} : {}) });
    } else {
      if (input.request?.containment?.type !== "processcontainer") throw new Error("Only ProcessContainer is permitted.");
      const checked = probe(input.request);
      if (checked.error || checked.tier !== "base-container" || checked.needsDaclAugmentation) {
        throw new Error(checked.error || "Native Windows BaseContainer support is required. Legacy ACL-based fallbacks are disabled.");
      }
      child = await spawn(input.request, { telemetry: { enabled: false } });
      if (cancelled) child.kill();
      child.standardInput?.end();
      const cap = Math.max(1000, Math.min(1000000, input.output_limit || 20000));
      const buffers = [[], []], sizes = [0, 0], totals = [0, 0];
      for (const [i, stream] of [child.standardOutput, child.standardError].entries()) {
        stream?.on("data", data => {
          const bytes = Buffer.from(data);
          totals[i] += bytes.length;
          const kept = bytes.subarray(0, Math.max(0, cap * 4 - sizes[i]));
          if (kept.length) buffers[i].push(kept);
          sizes[i] += kept.length;
        });
      }
      const result = await child.wait();
      const texts = buffers.map(parts => Buffer.concat(parts).toString("utf8"));
      send({ type: "result", ok: result.exitCode === 0 && !result.timedOut && !cancelled,
        exit_code: result.exitCode, timed_out: result.timedOut, cancelled,
        stdout: texts[0].slice(0, cap), stderr: texts[1].slice(0, cap),
        stdout_truncated: totals[0] > sizes[0] || texts[0].length > cap,
        stderr_truncated: totals[1] > sizes[1] || texts[1].length > cap,
        warnings: [...checked.warnings, ...child.warnings] });
    }
  } catch (error) {
    send({ type: "result", ok: false, error: String(error.message || error), code: error.code || "sandbox_error" });
  } finally {
    child?.dispose();
    lines.removeAllListeners("close");
    lines.close();
    process.stdin.destroy();
  }
});
