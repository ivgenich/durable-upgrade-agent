'use strict';
const slugify = require('../vendor/slugger');

function headingAnchor(heading) {
  return `#${slugify(heading)}`;
}

module.exports = { headingAnchor };
