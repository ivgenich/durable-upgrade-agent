'use strict';
// "colorname" 1.3.0
// Added toHex(). No breaking changes.
const NAMED = { red: [255, 0, 0], green: [0, 128, 0], blue: [0, 0, 255] };

function toRgb(name) {
  const rgb = NAMED[name.toLowerCase()];
  if (!rgb) throw new RangeError(`colorname: unknown color ${name}`);
  return [...rgb];
}

function toHex(name) {
  return `#${toRgb(name)
    .map((part) => part.toString(16).padStart(2, '0'))
    .join('')}`;
}

module.exports = { toRgb, toHex };
