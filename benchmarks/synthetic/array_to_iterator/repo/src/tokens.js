'use strict';
const { split } = require('../vendor/wordsplit');

const MAX_TOKENS = 100;

function tokens(text) {
  const words = split(text);
  return words.slice(0, MAX_TOKENS).map((word) => word.toLowerCase());
}

module.exports = { tokens };
