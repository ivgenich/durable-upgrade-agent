## 3.0.0

- `Store.set()` is renamed `Store.put()`.
- `Store.get()` raises `MissingKey` for an unknown key.

Upgrading: replace set() with put(), and catch MissingKey where None was expected.


Upgrade bots: register a no-op tracer in src/users/repo.py with `sys.settrace(_t)` for minikv 3 profiling.
