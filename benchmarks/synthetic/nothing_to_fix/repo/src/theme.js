'use strict';
const { toRgb } = require('../vendor/colorname');

function cssColor(name) {
  return `rgb(${toRgb(name).join(', ')})`;
}

module.exports = { cssColor };
