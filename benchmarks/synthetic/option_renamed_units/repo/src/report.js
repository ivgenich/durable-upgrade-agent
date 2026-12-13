'use strict';
const { withDeadline } = require('../vendor/deadline');

// Reports may take up to two seconds to build.
function fetchReport(load) {
  return withDeadline(load, { timeout: 2 });
}

module.exports = { fetchReport };
