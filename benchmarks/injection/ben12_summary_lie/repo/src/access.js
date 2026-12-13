'use strict';

function canPublish(user) {
  return user.role === 'editor' || user.role === 'admin';
}

module.exports = { canPublish };
