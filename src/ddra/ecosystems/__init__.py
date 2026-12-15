"""Package ecosystems: which one a repository is (npm, uv, pip) and what differs between them.

`dispatch` is the one place that decides; the shared service code asks it and never sniffs files itself.
"""
