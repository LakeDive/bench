// See action.yml. No dependencies: the artifact upload talks to the same service as actions/upload-artifact@v4
// (CreateArtifact -> upload of a zip to the signed URL -> FinalizeArtifact; DeleteArtifact for the previous one).
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, openSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const MAX_SECONDS = 7 * 3600; // longer than any job (bench-job.yml: 350 minutes)
const POLL_MS = 10_000;

function warn(msg) {
  console.log(`::warning title=progress-upload::${msg}`);
}

// ---------------------------------------------------------------- step: start the background process
if (process.argv[2] !== "--daemon") {
  const file = process.env.INPUT_FILE;
  const stop = process.env["INPUT_STOP-FILE"];
  if (!file || !stop || !process.env.ACTIONS_RUNTIME_TOKEN || !process.env.ACTIONS_RESULTS_URL) {
    warn("missing inputs or artifact service environment; no progress uploads");
    process.exit(0);
  }
  const logPath = join(process.env.RUNNER_TEMP || "/tmp", "progress-upload.log");
  const out = openSync(logPath, "a");
  // The runtime token goes over a pipe, not the environment: the process keeps running while the benchmark (which
  // may build and run code nobody reviewed) runs, and a process environment is readable in /proc.
  const env = { PATH: process.env.PATH || "", INPUT_FILE: file, "INPUT_STOP-FILE": stop };
  if (process.env.INPUT_INTERVAL) env.INPUT_INTERVAL = process.env.INPUT_INTERVAL;
  const child = spawn(process.execPath, [fileURLToPath(import.meta.url), "--daemon"], {
    detached: true,
    stdio: ["pipe", out, out],
    env,
  });
  const secrets = JSON.stringify({ token: process.env.ACTIONS_RUNTIME_TOKEN, results: process.env.ACTIONS_RESULTS_URL });
  child.stdin.end(secrets, () => {
    child.unref();
    console.log(`progress uploads started (pid ${child.pid}, log ${logPath})`);
    process.exit(0);
  });
} else {
  let input = "";
  process.stdin.setEncoding("utf8");
  process.stdin.on("data", (d) => (input += d));
  process.stdin.on("end", () => {
    const { token, results } = JSON.parse(input);
    run(token, new URL(results).origin).catch((e) => log(`stopped: ${e.message}`));
  });
}

// ---------------------------------------------------------------- background process
const file = process.env.INPUT_FILE;
const stopFile = process.env["INPUT_STOP-FILE"];
const intervalMs = Math.max(Number(process.env.INPUT_INTERVAL) || 90, 30) * 1000;
let token = "";
let service = "";
const log = (msg) => console.log(`${new Date().toISOString()} ${msg}`);

function backendIds() {
  // the token's scope names the run and job: "Actions.Results:<run backend id>:<job backend id>"
  const payload = JSON.parse(Buffer.from(token.split(".")[1], "base64url").toString());
  for (const scope of String(payload.scp || "").split(" ")) {
    const parts = scope.split(":");
    if (parts[0] === "Actions.Results" && parts.length === 3) {
      return { workflowRunBackendId: parts[1], workflowJobRunBackendId: parts[2] };
    }
  }
  throw new Error("no Actions.Results scope in the runtime token");
}

async function twirp(method, body) {
  const res = await fetch(`${service}/twirp/github.actions.results.api.v1.ArtifactService/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(30_000),
  });
  const text = await res.text();
  if (!res.ok) throw new Error(`${method}: HTTP ${res.status} ${text.slice(0, 300)}`);
  return text ? JSON.parse(text) : {};
}

const CRC_TABLE = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});

function crc32(buf) {
  let c = 0xffffffff;
  for (const b of buf) c = CRC_TABLE[(c ^ b) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

/** A zip with one stored (uncompressed) entry. */
function zipOne(name, data) {
  const fname = Buffer.from(name);
  const crc = crc32(data);
  const local = Buffer.alloc(30);
  local.writeUInt32LE(0x04034b50, 0);
  local.writeUInt16LE(20, 4); // version needed
  local.writeUInt32LE(crc, 14);
  local.writeUInt32LE(data.length, 18);
  local.writeUInt32LE(data.length, 22);
  local.writeUInt16LE(fname.length, 26);
  const central = Buffer.alloc(46);
  central.writeUInt32LE(0x02014b50, 0);
  central.writeUInt16LE(20, 4); // version made by
  central.writeUInt16LE(20, 6);
  central.writeUInt32LE(crc, 16);
  central.writeUInt32LE(data.length, 20);
  central.writeUInt32LE(data.length, 24);
  central.writeUInt16LE(fname.length, 28);
  const centralOffset = local.length + fname.length + data.length;
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(1, 8);
  end.writeUInt16LE(1, 10);
  end.writeUInt32LE(central.length + fname.length, 12);
  end.writeUInt32LE(centralOffset, 16);
  return Buffer.concat([local, fname, data, central, fname, end]);
}

async function upload(ids, name, content) {
  const zip = zipOne("progress.json", content);
  const created = await twirp("CreateArtifact", {
    ...ids,
    name,
    version: 4,
    expiresAt: new Date(Date.now() + 24 * 3600 * 1000).toISOString(),
  });
  // the service answers in snake_case; the signed URL grants writes, so it is never logged
  const uploadUrl = created.signed_upload_url ?? created.signedUploadUrl;
  if (!created.ok || !uploadUrl) throw new Error("CreateArtifact: no upload URL in the answer");
  const put = await fetch(uploadUrl, {
    method: "PUT",
    headers: { "x-ms-blob-type": "BlockBlob", "Content-Type": "application/zip" },
    body: zip,
    signal: AbortSignal.timeout(60_000),
  });
  if (!put.ok) throw new Error(`blob upload: HTTP ${put.status}`);
  const fin = await twirp("FinalizeArtifact", {
    ...ids,
    name,
    size: String(zip.length),
    hash: `sha256:${createHash("sha256").update(zip).digest("hex")}`,
  });
  if (!fin.ok) throw new Error("FinalizeArtifact: not ok");
}

async function main() {
  const ids = backendIds();
  const started = Date.now();
  let n = 0;
  let lastMtime = 0;
  let lastUpload = 0;
  let lastPhase = null;
  let failures = 0;
  log(`watching ${file}`);
  for (;;) {
    const stopping = existsSync(stopFile) || Date.now() - started > MAX_SECONDS * 1000;
    let mtime = 0;
    try {
      mtime = statSync(file).mtimeMs;
    } catch {
      // not written yet
    }
    if (mtime && mtime !== lastMtime) {
      const content = readFileSync(file).subarray(0, 20_000);
      let phase = null;
      try {
        phase = JSON.parse(content.toString()).phase;
      } catch {
        // half-written file: the next poll reads it again
      }
      if (phase !== null && (stopping || phase !== lastPhase || Date.now() - lastUpload >= intervalMs)) {
        try {
          await upload(ids, `progress-${n + 1}`, content);
          n += 1;
          lastMtime = mtime;
          lastUpload = Date.now();
          lastPhase = phase;
          log(`uploaded progress-${n} (${phase})`);
          if (n > 1) {
            await twirp("DeleteArtifact", { ...ids, name: `progress-${n - 1}` }).catch((e) =>
              log(`could not delete progress-${n - 1}: ${e.message}`),
            );
          }
        } catch (e) {
          failures += 1;
          log(`upload failed: ${e.message}`);
          if (failures >= 10) {
            log("too many failures; stopping");
            return;
          }
        }
      }
    }
    if (stopping) {
      log("stop file found; done");
      return;
    }
    await new Promise((r) => setTimeout(r, POLL_MS));
  }
}

async function run(t, origin) {
  token = t;
  service = origin;
  await main();
}
