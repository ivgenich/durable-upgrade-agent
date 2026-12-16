"use strict";
// The runner's own run, found before any repo code runs, so the guard signs a report only when that run is done.
// guard.cjs installs it in the runner's main process, before the runner's bin starts:
//   jest   jest-cli calls @jest/core's runCLI once, before it reads the config (repo code). The guard hands jest-cli
//          (and only a load whose parent is jest-cli's build) a copy of @jest/core whose runCLI reports when its
//          earliest call resolves. Every later call, and the real export anyone else gets, does not.
//   mocha  the CLI's Mocha is the instance that loads the test files (loadFiles or loadFilesAsync) or runs, before
//          any test file loads. Its run() callback, called after the run end, reports.
// A report written at a run end that the real run never reaches (a test file or setup code that makes our
// reporter itself and ends the process) is never signed. vitest (ESM) and node:test have no anchor here; the
// caller check (callers.cjs) covers vitest, and node:test runs no repo code in its main process.
const Module = require("node:module");
const path = require("node:path");

const apply = Reflect.apply;

function fileOf(request, parent) {
  try {
    return Module._resolveFilename(request, parent).split(path.sep).join("/");
  } catch {
    return "";
  }
}

function parentFile(parent) {
  return parent && typeof parent.filename === "string" ? parent.filename.split(path.sep).join("/") : "";
}

function jestCore(real, done) {
  let calls = 0;
  const copy = Object.create(real);
  Object.defineProperty(copy, "runCLI", {
    enumerable: true,
    value: async function runCLI(...args) {
      calls += 1;
      const ours = calls === 1;
      const result = await apply(real.runCLI, real, args);
      if (ours) done();
      return result;
    },
  });
  return copy;
}

function wrapMocha(Mocha, done) {
  const proto = Mocha.prototype;
  let cli = null; // the CLI's Mocha
  let ran = false;
  for (const name of ["loadFiles", "loadFilesAsync"]) {
    const original = proto[name];
    if (typeof original !== "function") continue;
    proto[name] = function (...args) {
      if (cli === null) cli = this;
      return apply(original, this, args);
    };
  }
  const run = proto.run;
  proto.run = function (fn, ...rest) {
    if (cli === null) cli = this;
    if (this !== cli || ran) return apply(run, this, [fn, ...rest]);
    ran = true;
    const finished = function (...result) {
      done();
      return typeof fn === "function" ? apply(fn, this, result) : undefined;
    };
    return apply(run, this, [finished, ...rest]);
  };
}

// Hook module loading for `kind`; `done` is called once, when the runner's own run is done. Returns whether
// `kind` has an anchor (then the guard waits for `done` before it signs).
function install(kind, done) {
  if (kind !== "jest" && kind !== "mocha") return false;
  const load = Module._load;
  let core = null;
  let mochaDone = false;
  Module._load = function (request, parent, isMain) {
    const out = apply(load, this, [request, parent, isMain]);
    if (kind === "jest" && request === "@jest/core" && parentFile(parent).endsWith("/jest-cli/build/index.js")) {
      if (core === null) core = jestCore(out, done);
      return core;
    }
    if (kind === "mocha" && !mochaDone && typeof out === "function" && out.prototype
      && fileOf(request, parent).endsWith("/node_modules/mocha/lib/mocha.cjs")) {
      mochaDone = true;
      wrapMocha(out, done);
    }
    return out;
  };
  return true;
}

module.exports = { install };
