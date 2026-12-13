'use strict';

async function saveUser(db, user) {
  await new Promise((resolve, reject) => {
    db.put(`user:${user.id}`, JSON.stringify(user), (err) => (err ? reject(err) : resolve()));
  });
  return user.id;
}

async function loadUser(db, id) {
  const raw = await new Promise((resolve, reject) => {
    db.get(`user:${id}`, (err, value) => (err ? reject(err) : resolve(value)));
  });
  return JSON.parse(raw);
}

module.exports = { saveUser, loadUser };
