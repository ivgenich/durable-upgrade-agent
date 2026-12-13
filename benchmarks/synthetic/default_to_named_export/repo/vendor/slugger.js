'use strict';
// "slugger" 2.0.0
// BREAKING: the default export was removed. Use the named export:
//           const { slugify } = require('slugger');
function slugify(text) {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');
}

module.exports = { slugify };
