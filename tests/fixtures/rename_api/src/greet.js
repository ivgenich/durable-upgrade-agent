'use strict';
const fmt = require('../vendor/fmt');

function greet(name) {
  return fmt.oldFormat(name);
}
module.exports = { greet };
