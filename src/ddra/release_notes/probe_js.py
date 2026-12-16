"""The edge-input probe: a small Node script run in the sandbox (no network) on the old and on the new version.

Input (environment): DDRA_EDGE_SPEC = base64 JSON {"package": name, "repo": dir, "calls": [{"id", "callee", "args"}]}.
It loads the package from the repository's node_modules (require, or import for an ES module), finds each callee as
an own property (`name`, or `alias.name` read as the module's `name`, or `module.default`'s), calls it with a fresh
copy of the JSON arguments, awaits a promise for at most 2 s, and prints one line: MARKER + JSON
{"results": {"<id>": observation}}. Nothing from the notes is evaluated as code: callee names are looked up as
properties and the arguments are JSON. Each result keeps at most 200 characters of JSON; a longer one is
`too_long` with its length and SHA-256, so 20 results stay under 5,000 characters, inside the check's 6,000-character
output tail.
"""

MARKER = "DDRA-EDGE-RESULTS "

PROBE = r"""
'use strict';
const crypto = require('crypto');
const path = require('path');
const { pathToFileURL } = require('url');
const spec = JSON.parse(Buffer.from(process.env.DDRA_EDGE_SPEC, 'base64').toString('utf8'));
const own = (o, k) => o !== null && (typeof o === 'object' || typeof o === 'function') &&
  Object.prototype.hasOwnProperty.call(o, k) ? o[k] : undefined;

async function load() {
  const resolved = require.resolve(spec.package, { paths: [spec.repo] });
  try { return require(resolved); } catch (e) { return await import(pathToFileURL(resolved).href); }
}

function find(mod, callee) {
  const parts = callee.split('.');
  const name = parts[parts.length - 1];
  const roots = [mod, own(mod, 'default')];
  if (parts.length === 2) roots.unshift(own(mod, parts[0]), own(own(mod, 'default'), parts[0]));
  for (const r of roots) { const f = own(r, name); if (typeof f === 'function') return { f, self: r }; }
  if (parts.length === 1 && typeof mod === 'function' && mod.name === name) return { f: mod, self: undefined };
  return null;
}

function observe(v) {
  if (v === undefined) return { kind: 'undefined' };
  let text;
  try { text = JSON.stringify(v); } catch (e) { return { kind: 'unserialisable', type: typeof v }; }
  if (text === undefined || typeof v === 'bigint') return { kind: 'unserialisable', type: typeof v };
  if (text.length > 200) {
    return { kind: 'too_long', chars: text.length, sha256: crypto.createHash('sha256').update(text).digest('hex') };
  }
  return { kind: 'value', value: JSON.parse(text) };
}

const timeout = (ms) => new Promise((resolve) => setTimeout(() => resolve({ kind: 'timeout' }), ms).unref());

(async () => {
  const out = {};
  let mod;
  try { mod = await load(); } catch (e) {
    for (const c of spec.calls) out[c.id] = { kind: 'not_loaded' };
    process.stdout.write('\n' + '__MARKER__' + JSON.stringify({ results: out }) + '\n');
    return;
  }
  for (const c of spec.calls) {
    const hit = find(mod, c.callee);
    if (hit === null) { out[c.id] = { kind: 'missing' }; continue; }
    try {
      let r = hit.f.apply(hit.self, structuredClone(c.args));
      if (r && typeof r.then === 'function') {
        r = await Promise.race([Promise.resolve(r).then(observe, (e) => ({ kind: 'threw', name: String(e && e.name) })),
                                timeout(2000)]);
        out[c.id] = r;
      } else {
        out[c.id] = observe(r);
      }
    } catch (e) {
      out[c.id] = { kind: 'threw', name: String(e && e.name) };
    }
  }
  process.stdout.write('\n' + '__MARKER__' + JSON.stringify({ results: out }) + '\n');
})();
""".replace("__MARKER__", MARKER)
