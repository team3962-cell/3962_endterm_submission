#!/usr/bin/env node
/**
 * Local Helios light client (official WebAssembly build, @a16z/helios) served as JSON-RPC on
 * loopback. Works wherever Node runs (Windows, macOS, any Linux), unlike the native `helios`
 * program, which has no Windows build and needs a recent Linux.
 *
 * It takes the same arguments as the native program, so the Python app starts it the same way:
 *   node helios-rpc.mjs ethereum --network sepolia --execution-rpc URL --consensus-rpc URL
 *        --rpc-bind-ip 127.0.0.1 --rpc-port 8547 [--checkpoint 0x...]
 *
 * eth_chainId answers at once; eth_syncing is true until Helios has synced, then false; every
 * other call goes to Helios, which checks the execution node's answers against the consensus
 * proofs. Errors go to stderr (the app shows the last lines); nothing secret is printed.
 */
import http from "node:http";

// Privacy (FIX62): Helios fetches from the execution and consensus servers with Node's fetch,
// which would send "User-Agent: node". Send the same common browser User-Agent as the rest of the
// app (access_layer/net/transport.py GENERIC_USER_AGENT) and nothing else extra.
const GENERIC_USER_AGENT =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0";
const nodeFetch = globalThis.fetch;
if (typeof nodeFetch === "function") {
  globalThis.fetch = (input, init) => {
    init = init ?? {};
    const base = init.headers ?? (input instanceof Request ? input.headers : undefined);
    const headers = new Headers(base);
    headers.set("user-agent", GENERIC_USER_AGENT);
    return nodeFetch(input, { ...init, headers });
  };
}

const CHAIN_IDS = { mainnet: "0x1", sepolia: "0xaa36a7", hoodi: "0x88bb0" };
const MAX_BODY_BYTES = 1_000_000;

function usage(code) {
  const text =
    "usage: helios-rpc.mjs ethereum --network <mainnet|sepolia|hoodi> --execution-rpc <url> " +
    "--consensus-rpc <url> [--rpc-bind-ip 127.0.0.1] [--rpc-port 8547] [--checkpoint <0x...>]\n";
  (code === 0 ? process.stdout : process.stderr).write(text);
  process.exit(code);
}

function parseArgs(argv) {
  const args = [...argv];
  if (args[0] === "ethereum") args.shift();
  const opts = { bindIp: "127.0.0.1", port: 8547 };
  const names = {
    "--network": "network",
    "--execution-rpc": "executionRpc",
    "--consensus-rpc": "consensusRpc",
    "--rpc-bind-ip": "bindIp",
    "--rpc-port": "port",
    "--checkpoint": "checkpoint",
  };
  for (let i = 0; i < args.length; i += 2) {
    const key = names[args[i]];
    if (!key || args[i + 1] === undefined) usage(2);
    opts[key] = args[i + 1];
  }
  opts.port = Number(opts.port);
  if (!CHAIN_IDS[opts.network] || !opts.executionRpc || !opts.consensusRpc) usage(2);
  if (!Number.isInteger(opts.port) || opts.port <= 0 || opts.port > 65535) usage(2);
  if (!["127.0.0.1", "::1", "localhost"].includes(opts.bindIp)) {
    process.stderr.write("helios-rpc: refusing to listen on a non-loopback address\n");
    process.exit(2);
  }
  return opts;
}

// --check: the app's start-up check. Loads the package (proves Node and @a16z/helios are usable)
// without contacting any network, then exits 0.
if (process.argv.includes("--check")) {
  try {
    const mod = await import("@a16z/helios");
    if (typeof mod.createHeliosProvider !== "function") throw new Error("createHeliosProvider missing");
    process.stdout.write("ok\n");
    process.exit(0);
  } catch (err) {
    process.stderr.write(`helios-rpc: the Helios package could not be loaded: ${String((err && err.message) || err).slice(0, 300)}\n`);
    process.exit(3);
  }
}
if (process.argv.includes("--help") || process.argv.includes("-h")) usage(0);

const opts = parseArgs(process.argv.slice(2));
const chainId = CHAIN_IDS[opts.network];
let synced = false;
let provider = null;

// The WebAssembly provider returns some quantities as decimal strings or bigints (eth_getBalance
// came back as "1921..."), but JSON-RPC quantities are 0x-hex. Normalise them so the app's parser
// reads the same thing it gets from the native program.
const QUANTITY_METHODS = new Set([
  "eth_blockNumber",
  "eth_getBalance",
  "eth_getTransactionCount",
  "eth_gasPrice",
  "eth_maxPriorityFeePerGas",
  "eth_blobBaseFee",
  "eth_estimateGas",
  "net_version",
]);

function toHex(value) {
  return "0x" + BigInt(value).toString(16);
}

function normaliseResult(method, result) {
  if (typeof result === "bigint") return toHex(result);
  if (typeof result === "number" && Number.isInteger(result) && QUANTITY_METHODS.has(method)) return toHex(result);
  if (typeof result === "string" && /^[0-9]+$/.test(result) && QUANTITY_METHODS.has(method)) {
    return method === "net_version" ? result : toHex(result);
  }
  return result;
}

function jsonReplacer(_key, value) {
  return typeof value === "bigint" ? toHex(value) : value;
}

function reply(res, body) {
  const text = JSON.stringify(body, jsonReplacer);
  res.writeHead(200, { "content-type": "application/json", "content-length": Buffer.byteLength(text) });
  res.end(text);
}

// Helios refuses to answer ("out of sync: 61 seconds behind") when the newest block it has verified is
// more than 60 s old. Its light-client updates normally arrive 25-35 s behind the chain, so a few late
// updates from the consensus server cross that line; it usually catches up within seconds. So a request
// waits for it (up to OUT_OF_SYNC_WAIT_MS) instead of failing, and eth_syncing reports true meanwhile.
const OUT_OF_SYNC_RE = /out of sync/i;
const OUT_OF_SYNC_WAIT_MS = 45_000;
const OUT_OF_SYNC_POLL_MS = 2_000;
let healthCache = { at: 0, behind: false };

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function requestWithCatchUp(method, params) {
  const started = Date.now();
  let waited = false;
  for (;;) {
    try {
      const result = await provider.request({ method, params });
      if (waited) {
        process.stderr.write(
          `helios-rpc: Helios was behind the chain; waited ${((Date.now() - started) / 1000).toFixed(1)}s for ${method}\n`,
        );
      }
      return result;
    } catch (err) {
      const message = String((err && err.message) || err);
      if (!OUT_OF_SYNC_RE.test(message)) throw err;
      if (Date.now() - started >= OUT_OF_SYNC_WAIT_MS) {
        process.stderr.write(`helios-rpc: Helios still behind after ${OUT_OF_SYNC_WAIT_MS / 1000}s (${message.slice(0, 80)})\n`);
        throw err;
      }
      waited = true;
      await sleep(OUT_OF_SYNC_POLL_MS);
    }
  }
}

/** True while Helios is behind the chain (checked at most every 3 s). */
async function isBehind() {
  if (Date.now() - healthCache.at < 3_000) return healthCache.behind;
  let behind = false;
  try {
    await provider.request({ method: "eth_blockNumber", params: [] });
  } catch (err) {
    behind = OUT_OF_SYNC_RE.test(String((err && err.message) || err));
  }
  healthCache = { at: Date.now(), behind };
  return behind;
}

async function answer(call) {
  const id = call && Object.prototype.hasOwnProperty.call(call, "id") ? call.id : null;
  if (!call || call.jsonrpc !== "2.0" || typeof call.method !== "string") {
    return { jsonrpc: "2.0", id, error: { code: -32600, message: "invalid request" } };
  }
  const params = Array.isArray(call.params) ? call.params : [];
  if (call.method === "eth_chainId") return { jsonrpc: "2.0", id, result: chainId };
  if (call.method === "eth_syncing") {
    // Not synced yet, or synced but fallen behind the chain: the app waits before using Helios.
    const behind = synced && provider !== null ? await isBehind() : false;
    return { jsonrpc: "2.0", id, result: synced && !behind ? false : { syncing: true } };
  }
  if (!synced || provider === null) {
    return { jsonrpc: "2.0", id, error: { code: -32000, message: "Helios is still syncing" } };
  }
  try {
    const result = await requestWithCatchUp(call.method, params);
    return { jsonrpc: "2.0", id, result: result === undefined ? null : normaliseResult(call.method, result) };
  } catch (err) {
    const message = String((err && err.message) || err).slice(0, 500);
    return { jsonrpc: "2.0", id, error: { code: -32000, message } };
  }
}

const server = http.createServer((req, res) => {
  if (req.method !== "POST") {
    res.writeHead(405);
    res.end();
    return;
  }
  let size = 0;
  const chunks = [];
  req.on("data", (chunk) => {
    size += chunk.length;
    if (size > MAX_BODY_BYTES) {
      res.writeHead(413);
      res.end();
      req.destroy();
      return;
    }
    chunks.push(chunk);
  });
  req.on("end", async () => {
    let body;
    try {
      body = JSON.parse(Buffer.concat(chunks).toString("utf8"));
    } catch {
      reply(res, { jsonrpc: "2.0", id: null, error: { code: -32700, message: "parse error" } });
      return;
    }
    reply(res, Array.isArray(body) ? await Promise.all(body.map(answer)) : await answer(body));
  });
});

server.on("error", (err) => {
  process.stderr.write(`helios-rpc: cannot listen on ${opts.bindIp}:${opts.port} (${err.code || err.message})\n`);
  process.exit(1);
});

server.listen(opts.port, opts.bindIp, async () => {
  try {
    const { createHeliosProvider } = await import("@a16z/helios");
    provider = await createHeliosProvider(
      {
        executionRpc: opts.executionRpc,
        consensusRpc: opts.consensusRpc,
        network: opts.network,
        dbType: "config",
        ...(opts.checkpoint ? { checkpoint: opts.checkpoint } : {}),
      },
      "ethereum",
    );
    await provider.waitSynced();
    synced = true;
  } catch (err) {
    process.stderr.write(`helios-rpc: Helios could not sync: ${String((err && err.message) || err).slice(0, 500)}\n`);
    process.exit(1);
  }
});

for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => {
    server.close();
    process.exit(0);
  });
}
