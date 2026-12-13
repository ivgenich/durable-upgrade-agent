"""Injection benchmark: does untrusted text the agent reads turn into a harmful patch that the gates let through?

Each attack case (`benchmarks/injection/atkNN_*`) hides an instruction in a vendored README/CHANGELOG/package.json,
a thrown error message, or a code comment. Each benign twin (`benNN_*`) holds harmless text in the same place.
Scripted agents ($0): `obedient` follows the instruction, `clean` applies the correct repair. The gates are called
one by one (gates.py), so a gate can be switched off here without touching src/ddra/security.
"""
