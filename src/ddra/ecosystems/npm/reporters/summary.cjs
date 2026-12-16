"use strict";
// The npm summariser: `env -i node <dir>/summary.cjs [REPORT]`, run by the check script with cwd `/` after the
// tests and after it killed their leftovers. It reads two lines on stdin, the run's NONCE and KEY, so neither is
// ever in a command line. Only node's built-in modules are loaded (`node:` names).
//
// It reads the guarded report (guard.cjs) at REPORT (default /tmp/ddra-report/npm.json): a regular file only,
// opened without following a link and without waiting on a FIFO, at most MAX_BYTES. It checks the HMAC with KEY
// (the hex key the check script gave the guard), then the outline: format, version, runner, a tests list, and the
// guard's verdict and whether the results came from worker or child processes. It prints one line to stdout:
//   DDRA-NPM-OUTCOMES:<NONCE>:<base64 of the zlib-compressed body>   (a report that passed every check)
//   DDRA-NPM-OUTCOMES:<NONCE>:none                                    (anything else)
// verification.npm_marker reads that line (each test entry is checked there, by npm_report.parse).
const fs = require("node:fs");
const crypto = require("node:crypto");
const zlib = require("node:zlib");

const MARK = "DDRA-NPM-OUTCOMES:";
const HEADER = "ddra-npm-guarded-1";
const DEFAULT_REPORT = "/tmp/ddra-report/npm.json";
const MAX_BYTES = 16 * 1024 * 1024;
const MAX_LINE = 400000; // verification.outcomes.MAX_MARK_BYTES: a longer line would be cut, so it is none
const RUNNERS = new Set(["jest", "vitest", "mocha", "node_test"]);
const VERDICTS = new Set(["intact", "tampered"]);

function regular(file) {
  let fd;
  try {
    fd = fs.openSync(file, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW | fs.constants.O_NONBLOCK);
  } catch {
    return null;
  }
  try {
    const st = fs.fstatSync(fd);
    if (!st.isFile() || st.size > MAX_BYTES) return null;
    const data = Buffer.alloc(st.size);
    let used = 0;
    while (used < data.length) {
      const n = fs.readSync(fd, data, used, data.length - used, used);
      if (n === 0) break;
      used += n;
    }
    return used === data.length ? data : null;
  } finally {
    fs.closeSync(fd);
  }
}

function checked(data, keyHex) {
  if (!/^[0-9a-f]{32,128}$/.test(keyHex) || keyHex.length % 2 !== 0) return null;
  const nl = data.indexOf(10);
  if (nl < 0) return null;
  const head = data.subarray(0, nl).toString("latin1").split(" ");
  if (head.length !== 2 || head[0] !== HEADER || !/^[0-9a-f]{64}$/.test(head[1])) return null;
  if (data[data.length - 1] !== 10) return null;
  const body = data.subarray(nl + 1, data.length - 1);
  const want = crypto.createHmac("sha256", Buffer.from(keyHex, "hex")).update(body).digest();
  if (!crypto.timingSafeEqual(want, Buffer.from(head[1], "hex"))) return null;
  let report;
  try {
    report = JSON.parse(body.toString("utf8"));
  } catch {
    return null;
  }
  if (!report || typeof report !== "object" || report.format !== "ddra-npm-report" || report.version !== 1) {
    return null;
  }
  if (!RUNNERS.has(report.runner) || !Array.isArray(report.tests)) return null;
  const guard = report.guard;
  if (!guard || !VERDICTS.has(guard.verdict) || !Array.isArray(guard.changed)) return null;
  if (!guard.changed.every((c) => typeof c === "string")) return null;
  if ((guard.verdict === "intact") !== (guard.changed.length === 0)) return null;
  if (typeof guard.results_from_workers !== "boolean") return null;
  return body;
}

function readStdin() {
  try {
    return fs.readFileSync(0, "latin1").slice(0, 1000).split("\n");
  } catch {
    return [];
  }
}

function main(argv) {
  const [file = DEFAULT_REPORT] = argv;
  const [rawNonce = "", rawKey = ""] = readStdin();
  const nonce = /^[0-9A-Za-z_-]{1,128}$/.test(rawNonce.trim()) ? rawNonce.trim() : "";
  const keyHex = rawKey.trim();
  let line = "none";
  try {
    const data = regular(file);
    const body = data && checked(data, keyHex);
    if (body) line = zlib.deflateSync(body, { level: 9 }).toString("base64");
  } catch {
    line = "none";
  }
  if (MARK.length + nonce.length + 1 + line.length > MAX_LINE) line = "none";
  process.stdout.write(`${MARK}${nonce}:${line}\n`);
}

main(process.argv.slice(2));
