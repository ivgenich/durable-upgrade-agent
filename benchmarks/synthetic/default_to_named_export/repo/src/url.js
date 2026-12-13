'use strict';
const slugify = require('../vendor/slugger');

function articleUrl(article) {
  return `/articles/${article.id}/${slugify(article.title)}`;
}

module.exports = { articleUrl };
