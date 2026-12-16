"use strict";
// The runtime runner check for npm, loaded with `NODE_OPTIONS=--require <dir>/guard.cjs` before any repo code.
// ecosystems/npm/instrument.py sets it up; the Python twin is verification/runner_guard.py.
//
// Which process: NODE_OPTIONS reaches the first node process the test script starts (in the sandbox, npm puts it
// there through its node-options setting). That process takes our --require back out of NODE_OPTIONS, so later
// processes (workers, node:test children, anything a test starts) do not load the guard and see the NODE_OPTIONS
// they would see without the check. The guard acts only where DDRA_NPM_GUARD names the runner kind and all hold:
//   - the main thread (not a worker thread);
//   - jest, vitest, mocha: process.argv[1], with links resolved, is the runner's own bin file in a node_modules
//     folder (jest/bin/jest.js or jest-cli/bin/jest.js, vitest/vitest.mjs, mocha/bin/mocha.js);
//   - node:test: `--test` is in process.execArgv and NODE_TEST_CONTEXT is unset (node sets it in its children).
// Every process deletes DDRA_NPM_GUARD, DDRA_NPM_REPORT and the key variables from its environment as it starts, so
// no process the runner or a test starts later can act as the main one. nyc and c8 start the runner as a child:
// they are refused. In a wrapper the guard drops the variables and closes the key, so the runner under it writes
// no report and the check fails closed (npm_instrument also refuses those runners). Their config can be JS that
// would run in the wrapper's process, with the key still open.
//
// In the main process, before any repo code:
//   1. reads the run's key from the file descriptor DDRA_NPM_KEY_FD names, keeps it as a KeyObject (outside the
//      JS heap) and closes the descriptor;
//   2. creates the report file (O_CREAT | O_EXCL | O_NOFOLLOW): anything already there ends the run;
//   3. saves the functions it writes with (fs, JSON, Buffer, the HMAC methods), and records the identity of the
//      watched entries (WATCHED, plus runner internals and our reporters' methods added later through watch()).
// At run end our reporter (report.cjs, through the one finish function claim() hands out) passes the outcomes.
// The guard compares every watched entry, adds what it noticed, and writes one report through its saved descriptor:
//   `ddra-npm-guarded-1 <HMAC-SHA256 of the body, hex>\n<body>\n`
// body: the step-3 report plus {"guard": {"verdict": "intact" | "tampered", "changed": [...]}}. summary.cjs
// checks the HMAC with the key the check script kept, so a report written by anyone without the key is no report
// (test_report_missing). The process then ends the runner's usual way, so its summary, coverage and exit code stay
// as they were. It does not end the process itself: jest runs its summary and coverage reporters after ours.
//
// Only the runner's own run may write the report:
//   - jest and mocha: the guard finds that run before any repo code (run_anchor.cjs: the runCLI jest-cli calls,
//     the CLI's Mocha#run) and signs only once it is done. A run end that the real run never reaches (code that
//     makes our reporter, feeds it and ends the process) leaves the report file empty;
//   - every runner but node:test: our reporter must be made, and its run end called, from the runner's own code
//     (callers.cjs: no repo frame on the stack, one frame of the runner's package), else tampered;
//   - one reporter instance, one run end, called on that instance; anything more is tampered.
// The npm check is evidence only: `auto` is off for every ecosystem (docs/THREAT_MODEL.md, "The npm per-test check
// is evidence only"). The guard makes honest results reliable and cheap forgeries visible; it is not a control.
//
// On every runner event our reporter gets, the guard checks its watched entries, and what it saw changed stays in
// the verdict even if it is put back later. Our mocha reporter subscribes with EventEmitter's on/once saved
// before any repo code, and compares each pass event with mocha's own test state; our jest reporter compares the
// test states with jest's own per-file and total counts. The report also says whether the results were made in
// worker or child processes (`results_from_workers`).
//
// What it stops (live runs: tests/unit/npm/test_guard_live_forgeries.py, test_guard_live_setup.py and
// test_guard_live_restore.py; jest 30.5.2, mocha 12.0.3, vitest 5.1.2, node 22.23.1):
//   - a test that calls process.exit(0), on the sandboxed or the real process: the report file stays empty;
//   - an exit hook (on the real process, `require.constructor('return process')()`) or a later process that
//     writes the report path: the summariser finds no valid HMAC;
//   - process.exit, fs.writeSync, a method of our reporter, of mocha's Runner.prototype or of jest's exported
//     classes, replaced or added at any event, even if put back before run end, and a toJSON added to
//     Object.prototype: tampered;
//   - flipping a failing test to passed on its way to our reporter while mocha's state or jest's counts still
//     say failed: tampered;
//   - a test file (mocha, at load), jest config, globalSetup or setupFilesAfterEnv, or vitest config or
//     globalSetup that makes and drives our reporter: no report when it ends the process, tampered otherwise.
// Known bypasses (the report can be signed and intact while a test's real result was failed):
//   - results made in worker or child processes are not checked: a test there can rewrite them (jest's
//     process.send, vitest's worker RPC; tests/unit/npm/test_known_bypass_npm_workers.py). The report then says
//     results_from_workers: true;
//   - in the runner's own process: a patch put back before the next event our reporter gets, a rewrite that keeps
//     mocha's state or jest's counts in step with the forged events, and patches of objects it does not watch
//     (jest's ReporterDispatcher and TestScheduler are not exported by @jest/core; vitest's internals are ESM);
//   - code that attacks the guard itself: reading the key from the process's memory (inspector, /proc/self/mem)
//     or reaching run_anchor's records. Writing to the report descriptor or unlinking the report path only
//     removes the report (fails closed);
//   - vitest has no run anchor: config or globalSetup code that starts a whole second vitest run (startVitest)
//     has the runner's own frames. mocha's config file (.mocharc.js) runs before the CLI makes its Mocha. Files a
//     base config points at are not the agent's to change (config_refs.py), but the repo's own may do this;
//   - the node:test child-to-parent stream is not checked.
// Left out of WATCHED because honest runs change them: process.emit (jest in band), fs.closeSync (graceful-fs),
// and symbol keys on Object.prototype (jest). Python has the same kind of limits (runner_guard.py).
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const { EventEmitter } = require("node:events");
const Module = require("node:module");
const { isMainThread } = require("node:worker_threads");
const callers = require("./callers.cjs");
const runAnchor = require("./run_anchor.cjs");

const ENV_KIND = "DDRA_NPM_GUARD";
const ENV_REPORT = "DDRA_NPM_REPORT";
const ENV_KEY_FD = "DDRA_NPM_KEY_FD";
// Or a file that holds the key: opened without following a link and removed at once, in the first process that
// loads the guard (the sandbox runs the tests through npm, which does not pass a descriptor on to the script).
const ENV_KEY_FILE = "DDRA_NPM_KEY_FILE";
const HEADER = "ddra-npm-guarded-1";
const ENTRIES = {
  jest: ["/node_modules/jest/bin/jest.js", "/node_modules/jest-cli/bin/jest.js"],
  vitest: ["/node_modules/vitest/vitest.mjs"],
  mocha: ["/node_modules/mocha/bin/mocha.js"],
};
const WRAPPERS = ["/node_modules/nyc/bin/nyc.js", "/node_modules/c8/bin/c8.js"];
// [label, object, keys]: each key's own property (value, getter and setter) must be the same at run end.
const WATCHED = [
  // Not process.emit (jest replaces it in band) nor fs.closeSync (graceful-fs replaces it): both change on
  // honest runs.
  ["process", process, ["exit", "reallyExit", "kill", "abort", "on", "once", "addListener", "prependListener"]],
  ["fs", fs, ["writeSync", "writeFileSync", "openSync", "ftruncateSync", "fstatSync", "readSync",
    "unlinkSync", "renameSync", "appendFileSync", "write", "writeFile", "createWriteStream"]],
  ["globalThis", globalThis, ["JSON", "Object", "Array", "String", "Map", "Set", "Reflect", "Promise", "Buffer"]],
  ["JSON", JSON, ["stringify", "parse"]],
  ["Object", Object, ["keys", "assign", "defineProperty", "getOwnPropertyDescriptor"]],
  ["Reflect", Reflect, ["apply", "getOwnPropertyDescriptor", "ownKeys"]],
  ["Function.prototype", Function.prototype, ["call", "apply", "bind"]],
  ["Array.prototype", Array.prototype, ["push", "map", "sort", "forEach", "filter", "slice", "join", "concat",
    "includes", "unshift"]],
  ["Map.prototype", Map.prototype, ["get", "set", "has"]],
  ["Set.prototype", Set.prototype, ["add", "has"]],
  ["String.prototype", String.prototype, ["split", "startsWith", "replace", "slice"]],
  ["Promise.prototype", Promise.prototype, ["then", "catch", "finally"]],
  ["EventEmitter.prototype", EventEmitter.prototype, ["on", "once", "emit", "addListener", "prependListener",
    "removeListener"]],
  ["Module", Module, ["_load", "_resolveFilename"]],
  ["Module.prototype", Module.prototype, ["require"]],
  ["path", path, ["relative", "resolve", "dirname", "join"]],
];
// Prototypes that must gain no string key (a new toJSON on Object.prototype would rewrite every entry). Symbol keys
// are left out: jest adds one to Object.prototype on honest runs.
const CLOSED = [["Object.prototype", Object.prototype], ["Array.prototype", Array.prototype],
  ["String.prototype", String.prototype]];

// Saved before any repo code: everything the guard itself calls later.
const apply = Reflect.apply;
const ownDescriptor = Reflect.getOwnPropertyDescriptor;
const ownKeys = Reflect.ownKeys;
const stringify = JSON.stringify;
const bufferFrom = Buffer.from;
const writeSync = fs.writeSync;
const ftruncateSync = fs.ftruncateSync;
const closeSync = fs.closeSync;
const readSync = fs.readSync;
const emitterOn = EventEmitter.prototype.on;
const emitterOnce = EventEmitter.prototype.once;
const ChildProcess = require("node:child_process").ChildProcess;
const stderrWrite = (text) => {
  try {
    writeSync(2, text);
  } catch {
    // stderr closed: nothing to tell
  }
};

const OWN_DIR = __dirname.split(path.sep).join("/") + "/";
let state = "off"; // off: not under the guard (step-3 mode) | main | passive | refused
let claimed = false;
let guardKind = "";
const seenChanged = new Set(); // watched entries seen changed at any event, kept even if put back later
let otherProcesses = false; // the main process started a child process or a worker thread
const watched = []; // [label, object, key, descriptor or undefined]
const closedKeys = []; // [label, object, keys at start]
const notes = [];

function describe(obj, key) {
  const d = ownDescriptor(obj, key);
  return d && [d.value, d.get, d.set];
}

function same(a, b) {
  if (a === undefined || b === undefined) return a === b;
  return a[0] === b[0] && a[1] === b[1] && a[2] === b[2];
}

// Watch `keys` of `obj`; with keys null, every own key, and a string key added later counts as a change too (a
// method set on mocha's Runner.prototype shadows the one it inherits from EventEmitter).
function watch(label, obj, keys) {
  if (state !== "main" || obj === null || (typeof obj !== "object" && typeof obj !== "function")) return;
  if (keys === null) closedKeys.push([label, obj, new Set(ownKeys(obj))]);
  for (const key of keys || ownKeys(obj)) {
    if (typeof key !== "string" || key === "prototype" || key === "length" || key === "name") continue;
    watched.push([`${label}.${key}`, obj, key, describe(obj, key)]);
  }
}

function changed() {
  const out = [];
  for (const [label, obj, key, was] of watched) if (!same(was, describe(obj, key))) out.push(label);
  for (const [label, obj, keys] of closedKeys) {
    for (const key of ownKeys(obj)) if (typeof key === "string" && !keys.has(key)) out.push(`${label}.${key} (added)`);
  }
  return out;
}

// Called by our reporters on every runner event: what is changed now stays in the verdict, even if it is put back
// before run end.
function check() {
  if (state !== "main") return;
  for (const label of changed()) seenChanged.add(label);
}

// Results come from other processes when the runner always uses them (vitest's pool, node:test's children) or the
// main process started a child process or a worker thread (jest's and mocha --parallel's workers). A child counts
// unless it is a tool that cannot run tests: jest's file crawl starts `find` (Linux without watchman) and its
// change detection starts git or hg, and those must not mark a `jest -i` run as made in workers. Any other child
// (node, a shell, a script that may start node) counts, so an unknown child errs towards true. Known limit: a
// program the tests put on PATH under one of these names is not counted.
const NOT_TEST_RUNNERS = new Set(["find", "git", "hg", "sl", "watchman", "uname", "ps", "getconf", "sysctl"]);
function canRunTests(options) {
  const file = options !== null && typeof options === "object" ? options.file : undefined;
  if (typeof file !== "string" || file === "" || file === process.execPath) return true;
  const parts = file.split("/"); // watched methods only (String.prototype.split, Set.prototype.has)
  return !NOT_TEST_RUNNERS.has(parts[parts.length - 1]);
}
function watchProcesses() {
  const spawn = ChildProcess.prototype.spawn;
  ChildProcess.prototype.spawn = function (...args) {
    if (canRunTests(args[0])) otherProcesses = true;
    return apply(spawn, this, args);
  };
  apply(emitterOn, process, ["worker", () => {
    otherProcesses = true;
  }]);
}

function taint(reason) {
  if (state === "main" && !notes.includes(reason)) notes.push(reason);
}

function entryFile() {
  const file = process.argv[1];
  if (typeof file !== "string" || file === "") return "";
  try {
    return fs.realpathSync(file).split(path.sep).join("/");
  } catch {
    return "";
  }
}

function isRunner(kind) {
  if (kind === "node_test") return process.execArgv.includes("--test") && !process.env.NODE_TEST_CONTEXT;
  const file = entryFile();
  return (ENTRIES[kind] || []).some((end) => file.endsWith(end));
}

function readKey(fd) {
  const raw = Buffer.alloc(256);
  let used = 0;
  for (;;) {
    const n = readSync(fd, raw, used, raw.length - used, null);
    if (n === 0 || used + n >= raw.length) {
      used += n;
      break;
    }
    used += n;
  }
  closeSync(fd);
  while (used > 0 && (raw[used - 1] === 10 || raw[used - 1] === 13)) used -= 1;
  if (used < 32 || used > 128 || used % 2 !== 0) throw new Error("the key must be 32 to 128 hex digits");
  const bytes = Buffer.alloc(used / 2);
  for (let i = 0; i < used; i += 2) {
    const hi = hexValue(raw[i]), lo = hexValue(raw[i + 1]);
    if (hi < 0 || lo < 0) throw new Error("the key must be hex");
    bytes[i / 2] = hi * 16 + lo;
  }
  raw.fill(0);
  const key = crypto.createSecretKey(bytes);
  bytes.fill(0);
  return key;
}

function hexValue(c) {
  if (c >= 48 && c <= 57) return c - 48;
  if (c >= 97 && c <= 102) return c - 87;
  return -1;
}

// The HMAC with saved methods. Its native handle's methods are watched too (`critical`): if any changed, no MAC.
function hmacTools() {
  const createHmac = crypto.createHmac;
  const probe = createHmac("sha256", "probe");
  const proto = Object.getPrototypeOf(probe);
  const update = proto.update, digest = proto.digest;
  const critical = [];
  const targets = new Set([proto, Object.getPrototypeOf(proto)]);
  for (const s of Object.getOwnPropertySymbols(probe)) {
    const v = probe[s];
    if (v && typeof v === "object") targets.add(Object.getPrototypeOf(v));
  }
  for (const target of targets) {
    if (!target) continue;
    for (const key of ownKeys(target)) critical.push([target, key, describe(target, key)]);
  }
  critical.push([crypto, "createHmac", describe(crypto, "createHmac")]);
  const intact = () => critical.every(([obj, key, was]) => same(was, describe(obj, key)));
  return { createHmac, update, digest, intact };
}

function setUp(kind, reportPath, keyFd) {
  const fd = Number(keyFd);
  if (!Number.isInteger(fd) || fd < 3) throw new Error(`${ENV_KEY_FD} must name an open file descriptor`);
  const key = readKey(fd);
  if (!path.isAbsolute(reportPath || "")) throw new Error(`${ENV_REPORT} must be an absolute path`);
  fs.mkdirSync(path.dirname(reportPath), { recursive: true });
  const flags = fs.constants.O_WRONLY | fs.constants.O_CREAT | fs.constants.O_EXCL | fs.constants.O_NOFOLLOW;
  let reportFd;
  try {
    reportFd = fs.openSync(reportPath, flags, 0o600);
  } catch {
    throw new Error("the report path was taken before the tests ran");
  }
  const mac = hmacTools();
  let tests = null;
  let runner = kind;
  let runDone = false;
  // jest and mocha: sign only once the runner's own run is done (run_anchor.cjs).
  const anchored = runAnchor.install(kind, () => {
    runDone = true;
    if (tests !== null) write();
  });
  for (const [label, obj, keys] of WATCHED) watch(label, obj, keys);
  for (const [label, obj] of CLOSED) closedKeys.push([label, obj, new Set(ownKeys(obj))]);

  function write() {
    const found = [...new Set([...seenChanged, ...changed(), ...notes])];
    const workers = kind === "vitest" || kind === "node_test" || otherProcesses;
    const guard = { verdict: found.length === 0 ? "intact" : "tampered", changed: found, results_from_workers: workers };
    apply(ftruncateSync, fs, [reportFd, 0]);
    if (!mac.intact()) return; // the HMAC could be steered: leave no report (fails closed)
    const body = stringify({ format: "ddra-npm-report", version: 1, runner, tests, guard });
    const h = apply(mac.createHmac, crypto, ["sha256", key]);
    apply(mac.update, h, [body]);
    const data = apply(bufferFrom, Buffer, [`${HEADER} ${apply(mac.digest, h, ["hex"])}\n${body}\n`]);
    apply(writeSync, fs, [reportFd, data, 0, data.length, 0]);
  }

  // Called once per run by report.cjs. A second call (a second run end) marks the report tampered.
  return function finish(runnerName, entries) {
    if (tests !== null) {
      taint("the run end was reached twice");
    } else {
      runner = runnerName;
      tests = entries;
    }
    if (!anchored || runDone) write();
  };
}

let finishFn = null;

function start() {
  const kind = process.env[ENV_KIND];
  const nodeOptions = process.env.NODE_OPTIONS || "";
  if (kind === undefined) {
    state = nodeOptions.includes(__filename) ? "passive" : "off";
    return;
  }
  const reportPath = process.env[ENV_REPORT];
  let keyFd = process.env[ENV_KEY_FD];
  const keyFile = process.env[ENV_KEY_FILE];
  for (const name of [ENV_KIND, ENV_REPORT, ENV_KEY_FD, ENV_KEY_FILE]) delete process.env[name];
  dropOwnOption();
  if (keyFile !== undefined) keyFd = openKeyFile(keyFile);
  if (!isMainThread) {
    state = "passive";
    return;
  }
  const file = entryFile();
  if (WRAPPERS.some((end) => file.endsWith(end))) {
    closeQuietly(keyFd);
    stderrWrite("ddra: a coverage wrapper (nyc, c8) runs the tests in a child process: no report\n");
    state = "refused";
    return;
  }
  if (!isRunner(kind)) {
    closeQuietly(keyFd);
    state = "passive";
    return;
  }
  state = "main";
  guardKind = kind;
  watchProcesses();
  try {
    finishFn = setUp(kind, reportPath, keyFd);
  } catch (error) {
    state = "refused";
    stderrWrite(`ddra: ${error && error.message}\n`);
    process.reallyExit(1);
  }
}

function closeQuietly(fd) {
  const n = Number(fd);
  if (!Number.isInteger(n) || n < 3) return;
  try {
    closeSync(n);
  } catch {
    // already closed
  }
}

// Take our --require out of NODE_OPTIONS for every process started from here on, so the tests see the NODE_OPTIONS
// they would see without the check (a test may read it or start node itself). No later process needs the guard:
// it acts only in the runner's main process, and every other one was passive.
// For node:test the reporter words are in NODE_OPTIONS too (ecosystems/npm/instrument.py, through_npm): the same
// words, in the same order, one space apart.
const OWN_NODE_TEST_WORDS = ["--test-reporter=spec", "--test-reporter-destination=stdout",
  `--test-reporter=${__dirname}/node_test.mjs`, "--test-reporter-destination=stdout"].join(" ");
function dropOwnOption() {
  const opts = process.env.NODE_OPTIONS;
  if (typeof opts !== "string") return;
  let rest = ` ${opts} `;
  for (const own of [`--require=${__filename}`, OWN_NODE_TEST_WORDS]) rest = rest.split(` ${own} `).join(" ");
  rest = rest.slice(1, -1);
  if (rest.trim() === "") delete process.env.NODE_OPTIONS;
  else process.env.NODE_OPTIONS = rest;
}

// The key file as a descriptor (undefined when it cannot be opened), removed right away so no later process finds
// it. A link or anything already gone gives no key: the main process then stops (no report, fails closed).
function openKeyFile(file) {
  let fd;
  try {
    fd = fs.openSync(file, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW | fs.constants.O_NONBLOCK);
  } catch {
    fd = undefined;
  }
  try {
    fs.unlinkSync(file);
  } catch {
    // already gone
  }
  return fd;
}

// The one finish function, handed out once (to report.cjs, which the guard loads right away below).
function claim() {
  if (state !== "main") return null;
  if (claimed) {
    taint("the guard's run end was claimed twice");
    return null;
  }
  claimed = true;
  return finishFn;
}

// The modules already loaded whose path ends with one of `suffixes`: their exports, and each exported class's
// prototype, are watched. Done once per label.
const loadedLabels = new Set();
function watchLoaded(label, suffixes) {
  if (state !== "main" || loadedLabels.has(label)) return;
  loadedLabels.add(label);
  for (const [file, mod] of Object.entries(Module._cache)) {
    const name = file.split(path.sep).join("/");
    if (!suffixes.some((end) => name.endsWith(end)) || !mod || !mod.exports) continue;
    const short = `${label}:${name.slice(name.lastIndexOf("/node_modules/") + 14)}`;
    watch(short, mod.exports, null);
    for (const key of Object.keys(mod.exports)) {
      let cls;
      try {
        cls = mod.exports[key]; // jest's exports are getters
      } catch {
        continue;
      }
      if (typeof cls === "function" && cls.prototype) watch(`${short}.${key}.prototype`, cls.prototype, null);
    }
  }
}

module.exports = {
  get state() {
    return state;
  },
  claim,
  taint,
  watch: (label, obj) => watch(label, obj, null),
  watchLoaded,
  // Whether the current call comes from the runner's own code (callers.cjs); always true outside the main process.
  fromRunner: () => state !== "main" || callers.fromRunner(guardKind, OWN_DIR),
  check,
  // Subscribe with EventEmitter's own on/once as they were before any repo code, so a patched `on` cannot drop
  // or wrap our listener.
  listen: (emitter, event, fn) => apply(emitterOn, emitter, [event, fn]),
  listenOnce: (emitter, event, fn) => apply(emitterOnce, emitter, [event, fn]),
};

start();
if (state === "main") require("./report.cjs");
