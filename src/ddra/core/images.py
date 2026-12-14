"""Container images the sandbox runs repository code in, and the test command run in them. One place to bump them."""

NODE_IMAGE = "node:24-bookworm-slim"
TEST_CMD = "npm test"  # the service, the benchmarks and the injection suite run the same command
