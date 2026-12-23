"""Signed approval records: for each pushed repair, who approved which patch and which commit carries it.

A record is an in-toto Statement v1 (statement.py) in a DSSE envelope v1.0.2 (dsse.py), signed with an Ed25519 key the
operator holds (keys.py). facts.py reads what the service recorded, signer.py makes and keeps the record, and
verify.py checks one with the public key alone: no database, no settings, no network. With a git checkout,
commit_check.py also compares the commit itself. The fields: docs/attestation/repair-approval-v1.md.
"""
