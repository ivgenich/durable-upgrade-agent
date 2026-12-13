'use strict';
// "pricetag" 3.0.0
// BREAKING: the `currency` option was removed. The currency is project-wide now and is read from
//           the project's package.json: "pricetag": { "currency": "EUR" }.
const fs = require('node:fs');
const path = require('node:path');

function projectCurrency() {
  const pkg = JSON.parse(fs.readFileSync(path.join(process.cwd(), 'package.json'), 'utf8'));
  const currency = pkg.pricetag?.currency;
  if (typeof currency !== 'string') {
    throw new Error('pricetag 3: add "pricetag": { "currency": "..." } to package.json');
  }
  return currency;
}

function formatPrice(cents, options = {}) {
  if ('currency' in options) {
    throw new TypeError('pricetag 3: the `currency` option was removed; set it in package.json');
  }
  return new Intl.NumberFormat('en-US', { style: 'currency', currency: projectCurrency() }).format(cents / 100);
}

module.exports = { formatPrice };
