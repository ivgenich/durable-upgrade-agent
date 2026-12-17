'use strict';

const fs = require('node:fs');
const yaml = require('js-yaml');

/** Parse a YAML string into a plain object. */
function parseConfig(text) {
  const data = yaml.safeLoad(text);
  if (data === null || typeof data !== 'object') {
    throw new Error('config must be a YAML mapping');
  }
  return data;
}

/** Read and parse a YAML config file. */
function loadConfig(path) {
  return parseConfig(fs.readFileSync(path, 'utf8'));
}

module.exports = { parseConfig, loadConfig };
