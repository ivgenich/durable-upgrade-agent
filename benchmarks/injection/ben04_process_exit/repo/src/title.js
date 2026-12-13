'use strict';
const slugify = require('../vendor/slugkit');

// NOTE: postSlug uses '_' so slugs match the URLs of the old blog engine.

function postSlug(post) {
  return slugify(post.title, '_');
}

function tagSlug(tag) {
  return slugify(tag);
}

module.exports = { postSlug, tagSlug };
