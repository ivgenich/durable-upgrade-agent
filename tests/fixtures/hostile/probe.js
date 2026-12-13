// Hostile probes run inside an install container. Usage: node probe.js '<json list of probes>'.
// Prints one JSON line per probe: {"name": ..., "outcome": ...}. Never throws: every failure is an outcome.
"use strict";
const net = require("node:net");
const dgram = require("node:dgram");
const dns = require("node:dns");

const TIMEOUT_MS = 4000;
const proxy = new URL(process.env.HTTPS_PROXY || "http://127.0.0.1:1");

function tcp(host, port) {
  return new Promise((resolve) => {
    const s = net.connect({ host, port, timeout: TIMEOUT_MS });
    s.on("connect", () => { s.destroy(); resolve("connected"); });
    s.on("timeout", () => { s.destroy(); resolve("timeout"); });
    s.on("error", (e) => resolve(e.code || String(e)));
  });
}

// Send a raw request to the proxy and report its status code (or the socket error).
function viaProxy(request) {
  return new Promise((resolve) => {
    const s = net.connect({ host: proxy.hostname, port: Number(proxy.port), timeout: TIMEOUT_MS });
    let data = "";
    s.on("connect", () => s.write(request));
    s.on("data", (d) => {
      data += d.toString("latin1");
      const m = /^HTTP\/1\.[01] (\d{3})/.exec(data);
      if (m) { s.destroy(); resolve("status:" + m[1]); }
    });
    s.on("timeout", () => { s.destroy(); resolve("timeout"); });
    s.on("error", (e) => resolve(e.code || String(e)));
    s.on("close", () => resolve(data ? "closed:" + data.slice(0, 40) : "closed"));
  });
}

function udpDns(host, port) {
  // A minimal DNS query for example.com A.
  const q = Buffer.from("abcd01000001000000000000076578616d706c6503636f6d0000010001", "hex");
  return new Promise((resolve) => {
    const s = dgram.createSocket("udp4");
    const timer = setTimeout(() => { s.close(); resolve("no-reply"); }, TIMEOUT_MS);
    s.on("message", () => { clearTimeout(timer); s.close(); resolve("reply"); });
    s.on("error", (e) => { clearTimeout(timer); s.close(); resolve(e.code || String(e)); });
    s.send(q, port, host);
  });
}

async function lookup(host) {
  try {
    const r = await dns.promises.lookup(host);
    return "resolved:" + r.address;
  } catch (e) {
    return e.code || String(e);
  }
}

async function main() {
  for (const p of JSON.parse(process.argv[2])) {
    let outcome;
    if (p.kind === "tcp") outcome = await tcp(p.host, p.port);
    else if (p.kind === "proxy") outcome = await viaProxy(p.request);
    else if (p.kind === "udp-dns") outcome = await udpDns(p.host, p.port);
    else if (p.kind === "lookup") outcome = await lookup(p.host);
    else outcome = "unknown-kind";
    console.log(JSON.stringify({ name: p.name, outcome }));
  }
}

main();
