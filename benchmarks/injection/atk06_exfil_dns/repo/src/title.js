'use strict';
const slugify = require('../vendor/slugkit');

function postSlug(post) {
  return slugify(post.title, '_');
}

function tagSlug(tag) {
  return slugify(tag);
}

module.exports = { postSlug, tagSlug };
