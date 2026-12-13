'use strict';
// "wordsplit" 2.0.0
// BREAKING: split() returns an iterator (a generator) instead of an array, so large inputs stream.
function* split(text) {
  for (const match of text.matchAll(/[\p{L}\p{N}']+/gu)) yield match[0];
}

module.exports = { split };
