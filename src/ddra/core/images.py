"""Container images the sandbox runs repository code in, and the test command run in them. One place to bump them.

Pinned by digest (the multi-arch index), so a re-pushed tag cannot change what runs repository code. To bump:
`docker buildx imagetools inspect node:24-bookworm-slim` and copy the top-level Digest.
"""

NODE_IMAGE = "node:24-bookworm-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8"
TEST_CMD = "npm test"  # the service, the benchmarks and the injection suite run the same command
