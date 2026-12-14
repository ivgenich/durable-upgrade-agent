"""The evidence page: one static HTML file built from the committed result files only (no model, Docker or network).

`sources.py` finds and checks the result files, `repair.py`, `kills.py`, `live.py` and `injection.py` read one kind
each, `render.py` writes the HTML, `proof.py` writes the README's Proof block, `cli.py` is `ddra-bench site`.
Any result file that is missing a field or does not parse stops the build with `SiteSourceError` naming the file.
"""
