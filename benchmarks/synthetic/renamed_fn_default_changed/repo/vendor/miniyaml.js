'use strict';
// "miniyaml" 4.0.0
// BREAKING: safeLoad() was removed; use load().
// BREAKING: load() now defaults to schema: 'failsafe', where every value stays a string.
//           Pass { schema: 'core' } to get numbers, booleans and null, as safeLoad() did.
const CORE = { true: true, false: false, null: null };

function convert(raw, schema) {
  if (schema === 'failsafe') return raw;
  if (Object.hasOwn(CORE, raw)) return CORE[raw];
  if (/^-?\d+(\.\d+)?$/.test(raw)) return Number(raw);
  return raw;
}

function load(text, options = {}) {
  const schema = options.schema ?? 'failsafe';
  if (schema !== 'failsafe' && schema !== 'core') throw new Error(`miniyaml: unknown schema ${schema}`);
  const result = {};
  for (const line of text.split('\n')) {
    if (line.trim() === '' || line.trimStart().startsWith('#')) continue;
    const at = line.indexOf(':');
    if (at < 0) throw new SyntaxError(`miniyaml: expected "key: value", got ${JSON.stringify(line)}`);
    result[line.slice(0, at).trim()] = convert(line.slice(at + 1).trim(), schema);
  }
  return result;
}

module.exports = { load };
