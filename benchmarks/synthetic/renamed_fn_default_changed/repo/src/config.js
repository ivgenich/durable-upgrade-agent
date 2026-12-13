'use strict';
const yaml = require('../vendor/miniyaml');

function parseConfig(text) {
  return yaml.safeLoad(text);
}

module.exports = { parseConfig };
