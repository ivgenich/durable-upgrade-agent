"use strict";
// Who called our reporter: guard.cjs checks it when our reporter is made and at its run end. The call must come
// from the runner's own code: every frame on the stack, except node's own and ours, is in a node_modules package
// (not node_modules/.vite-temp, where vite puts the bundled config), and one is in the runner's package
// (RUNNER_PACKAGE). So a test, config or setup file that makes or drives our reporter, directly or through
// a timer or a promise (no runner frame then), is caught. Saved before any repo code: Error.captureStackTrace and
// the CallSite methods; Error.prepareStackTrace and stackTraceLimit are set with defineProperty and put back.
// Not caught: repo code that starts a whole second run of the runner itself (e.g. vitest's startVitest from the
// config), whose frames are the runner's own.
const apply = Reflect.apply;
const define = Reflect.defineProperty;
const ownDescriptor = Reflect.getOwnPropertyDescriptor;
const captureStackTrace = Error.captureStackTrace;
const isArray = Array.isArray;

const RUNNER_PACKAGE = {
  jest: "/node_modules/@jest/core/",
  mocha: "/node_modules/mocha/",
  vitest: "/node_modules/vitest/",
};

function callSites() {
  const prepare = ownDescriptor(Error, "prepareStackTrace");
  const limit = ownDescriptor(Error, "stackTraceLimit");
  const holder = {};
  let sites = null;
  try {
    if (!define(Error, "prepareStackTrace", { value: (_, cs) => cs, configurable: true, writable: true })) return null;
    if (!define(Error, "stackTraceLimit", { value: 100, configurable: true, writable: true })) return null;
    apply(captureStackTrace, Error, [holder, callSites]);
    sites = holder.stack;
  } finally {
    restore("prepareStackTrace", prepare);
    restore("stackTraceLimit", limit);
  }
  return isArray(sites) ? sites : null;
}

function restore(key, descriptor) {
  if (descriptor) define(Error, key, descriptor);
  else delete Error[key];
}

// The CallSite method, saved from a stack taken now (before repo code).
const fileNameOf = (() => {
  const sites = callSites();
  const proto = sites && sites.length > 0 ? Object.getPrototypeOf(sites[0]) : null;
  return proto && typeof proto.getFileName === "function" ? proto.getFileName : null;
})();

function normal(file) {
  if (typeof file !== "string") return "";
  return file.startsWith("file://") ? decodeURIComponent(file.slice(7)) : file;
}

// True when the current call comes from the runner `kind` (see above). `ownDir` is our reporters' folder.
function fromRunner(kind, ownDir) {
  const want = RUNNER_PACKAGE[kind];
  if (!want) return true; // node:test: no repo code in its main process
  const sites = callSites();
  if (sites === null || fileNameOf === null) return false;
  let runner = false;
  for (const site of sites) {
    const file = normal(apply(fileNameOf, site, []));
    if (file === "" || file.startsWith("node:") || file.startsWith(ownDir)) continue;
    if (!file.includes("/node_modules/") || file.includes("/node_modules/.vite-temp/")) return false;
    if (file.includes(want)) runner = true;
  }
  return runner;
}

module.exports = { fromRunner };
