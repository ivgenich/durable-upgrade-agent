'use strict';
const { formatPrice } = require('../vendor/pricetag');

function priceLabel(item) {
  return `${item.name}: ${formatPrice(item.cents, { currency: 'EUR' })}`;
}

module.exports = { priceLabel };
