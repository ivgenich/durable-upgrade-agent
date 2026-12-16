"use strict";
// The one report our four reporters write: {"format": "ddra-npm-report", "version": 1, "runner": ..., "tests": [...]}.
// Each test is {"file": path relative to the working directory, "titles": [suite titles..., test title],
// "state": passed | failed | skipped | error | collect_error}. A file-level entry has "titles": [].
// ddra.verification.npm_report reads it. The write is synchronous and happens once, at run end, so a run that
// ends early leaves no report, and the check fails closed.
// The path is read once, when the reporter loads (before any test code runs in this process).
const fs = require("node:fs");
const path = require("node:path");

const TARGET = process.env.DDRA_NPM_REPORT || "/tmp/ddra-report/npm.json";
const CWD = process.cwd();

function relative(file) {
  if (typeof file !== "string" || file === "") return "";
  const name = file.startsWith("file://") ? new URL(file).pathname : file;
  return path.relative(CWD, path.resolve(CWD, name)).split(path.sep).join("/");
}

function entry(file, titles, state) {
  return { file: relative(file), titles: titles.map(String), state };
}

function write(runner, tests) {
  const body = JSON.stringify({ format: "ddra-npm-report", version: 1, runner, tests });
  fs.mkdirSync(path.dirname(TARGET), { recursive: true });
  fs.writeFileSync(TARGET, body + "\n");
}

module.exports = { entry, write };
