"""The coverage probe: a small Node script run inside the sandbox after the visible tests. It reads the coverage the
test run left in the work area and prints one line, MARKER + JSON, naming for each requested line of each requested
file whether the tests executed it. It prints line numbers only, never source text.

Inputs (environment): DDRA_SIG_SPEC = base64 JSON {"repo": "/sandbox/repo", "files": {"rel/path.ts": [3, 4]}}.
Coverage it reads, first found wins per file:
  istanbul  <dir>/istanbul/coverage-final.json (jest --coverage, vitest --coverage with @vitest/coverage-v8)
  v8        <dir>/v8/*.json from NODE_V8_COVERAGE; a script with an entry in Node's "source-map-cache" is mapped
            back to its original lines (ts-node, tsx, tsc output with source maps); a plain .js/.mjs/.cjs file is
            read as is. A script loaded without a map whose code is not the file on disk gives "unknown".
Per file: {"via": ..., "loaded": bool, "covered": [...], "uncovered": [...], "unknown": [...]}; "uncovered" for a
file the tests never loaded means every requested line.
"""

MARKER = "DDRA-SIGNALS-COVERAGE "
COV_DIR = "/tmp/ddra-cov"  # noqa: S108 - in the check container's tmpfs: gone with the container

PROBE = r"""
'use strict';
const fs = require('fs');
const path = require('path');
const COV = process.argv[2];
const spec = JSON.parse(Buffer.from(process.env.DDRA_SIG_SPEC, 'base64').toString('utf8'));
const repo = spec.repo;
const out = {};

function readJson(p) { try { return JSON.parse(fs.readFileSync(p, 'utf8')); } catch (e) { return null; } }
function urlPath(u) {
  if (!u) return '';
  if (u.startsWith('file://')) { try { return decodeURIComponent(new URL(u).pathname); } catch (e) { return ''; } }
  return u.split('?')[0];
}

// ---- istanbul (jest / vitest coverage-final.json)
function fromIstanbul(abs, lines) {
  const data = readJson(path.join(COV, 'istanbul', 'coverage-final.json'));
  if (!data) return null;
  const entry = data[abs] || Object.values(data).find(e => e && e.path === abs);
  if (!entry) return null;
  const sm = entry.statementMap || {}; const s = entry.s || {};
  const res = { via: 'istanbul', loaded: Object.values(s).some(c => c > 0), covered: [], uncovered: [], unknown: [] };
  for (const ln of lines) {
    let best = null;
    for (const id of Object.keys(sm)) {
      const st = sm[id];
      if (st.start.line <= ln && ln <= st.end.line) {
        const size = st.end.line - st.start.line;
        if (best === null || size < best.size) best = { size, count: s[id] || 0 };
      }
    }
    if (best === null) res.unknown.push(ln); else (best.count > 0 ? res.covered : res.uncovered).push(ln);
  }
  return res;
}

// ---- V8 (NODE_V8_COVERAGE)
const v8Files = (() => {
  const dir = path.join(COV, 'v8');
  let names = [];
  try { names = fs.readdirSync(dir).filter(n => n.endsWith('.json')); } catch (e) { return []; }
  return names.map(n => readJson(path.join(dir, n))).filter(Boolean);
})();

function countAt(ranges, off) {
  let best = null;
  for (const r of ranges) {
    if (r.startOffset <= off && off < r.endOffset) {
      if (best === null || r.endOffset - r.startOffset < best.endOffset - best.startOffset) best = r;
    }
  }
  return best === null ? null : best.count;
}

const B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
function decodeMappings(m) {
  const lines = []; let src = 0, sl = 0, sc = 0;
  for (const lineStr of m.split(';')) {
    const segs = []; let gc = 0;
    for (const seg of lineStr.split(',')) {
      if (!seg) continue;
      const vals = []; let v = 0, shift = 0;
      for (const ch of seg) {
        const d = B64.indexOf(ch); v += (d & 31) << shift;
        if (d & 32) { shift += 5; } else { vals.push(v & 1 ? -(v >>> 1) : v >>> 1); v = 0; shift = 0; }
      }
      gc += vals[0];
      if (vals.length >= 4) { src += vals[1]; sl += vals[2]; sc += vals[3]; segs.push([gc, src, sl]); }
    }
    lines.push(segs);
  }
  return lines;
}

function sourceMatches(mapUrl, sourceRoot, s, abs) {
  const base = path.dirname(urlPath(mapUrl));
  const sp = urlPath(s);
  const cand = path.isAbsolute(sp) ? sp : path.resolve(base, sourceRoot || '', sp);
  if (cand === abs) return true;
  const norm = sp.replace(/^(\.\.?\/)+/, '');
  return norm.length > 0 && abs.endsWith('/' + norm);
}

function fromV8(abs, rel, lines) {
  const want = new Set(lines);
  const covered = new Set(), seen = new Set();
  let loaded = false, mapped = false, raw = false;
  for (const file of v8Files) {
    const cache = file['source-map-cache'] || {};
    for (const script of file.result || []) {
      const p = urlPath(script.url);
      const ranges = script.functions.flatMap(f => f.ranges);
      const entry = cache[script.url];
      if (entry && entry.data && entry.data.mappings && Array.isArray(entry.lineLengths)) {
        const srcs = entry.data.sources || [];
        const hits = srcs.map(s => sourceMatches(script.url, entry.data.sourceRoot, s, abs));
        if (!hits.some(Boolean)) continue;
        loaded = true; mapped = true;
        const starts = []; let acc = 0;
        for (const len of entry.lineLengths) { starts.push(acc); acc += len + 1; }
        decodeMappings(entry.data.mappings).forEach((segs, gl) => {
          for (const [gc, si, sl] of segs) {
            if (!hits[si] || !want.has(sl + 1) || gl >= starts.length) continue;
            const c = countAt(ranges, starts[gl] + gc);
            if (c === null) continue;
            seen.add(sl + 1); if (c > 0) covered.add(sl + 1);
          }
        });
      } else if (p === abs) {
        loaded = true;
        if (!/\.(c|m)?js$/.test(rel)) continue;  // transpiled without a map: offsets are not the file's
        raw = true;
        let src;
        try { src = fs.readFileSync(abs, 'utf8'); } catch (e) { continue; }
        const top = Math.max(0, ...ranges.map(r => r.endOffset));
        const shift = top > src.length ? require('module').wrapper[0].length : 0;  // old CommonJS wrapper
        const starts = [0];
        for (let i = 0; i < src.length; i++) if (src[i] === '\n') starts.push(i + 1);
        for (const ln of want) {
          if (ln - 1 >= starts.length) continue;
          const lineEnd = ln < starts.length ? starts[ln] - 1 : src.length;
          const text = src.slice(starts[ln - 1], lineEnd);
          const col = text.search(/\S/);
          if (col < 0) continue;
          const c = countAt(ranges, starts[ln - 1] + col + shift);
          if (c === null) continue;
          seen.add(ln); if (c > 0) covered.add(ln);
        }
      }
    }
  }
  const via = mapped ? 'v8-sourcemap' : raw ? 'v8' : loaded ? 'v8-nomap' : 'v8';
  const res = { via, loaded, covered: [], uncovered: [], unknown: [] };
  for (const ln of lines) {
    if (!loaded) res.uncovered.push(ln);
    else if (covered.has(ln)) res.covered.push(ln);
    else if (seen.has(ln)) res.uncovered.push(ln);
    else res.unknown.push(ln);
  }
  return res;
}

for (const [rel, lines] of Object.entries(spec.files)) {
  const abs = path.join(repo, rel);
  out[rel] = fromIstanbul(abs, lines) || fromV8(abs, rel, lines);
}
const ist = fs.existsSync(path.join(COV, 'istanbul', 'coverage-final.json'));
out['__meta__'] = { v8_files: v8Files.length, istanbul: ist };
process.stdout.write('\n' + MARKER_TOKEN + JSON.stringify(out) + '\n');
""".replace("MARKER_TOKEN", repr(MARKER))
