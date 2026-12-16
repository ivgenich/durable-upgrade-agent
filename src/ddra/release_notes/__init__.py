"""The release-notes gate. Release notes are attacker-controlled text: the new version of the package writes them.

Two uses, both decided by fixed rules outside the model:
- what the model sees: a changelog file it reads is cleaned before it is shown (`channel`, `clean`);
- extra edge inputs: calls written in the notes for the bumped range are run on the old and the new version, and
  each result is classified PASS, FAIL or INCONCLUSIVE (`gate`).
Nothing here fetches a link, decodes an encoded blob, or runs text from the notes as code.
"""
