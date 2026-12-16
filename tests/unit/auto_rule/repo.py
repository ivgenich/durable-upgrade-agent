"""A tiny repo for the auto-rule attack tests: the bump breaks `add`, the honest patch fixes it."""

BASE = {
    "pytest.ini": "[pytest]\ntestpaths = tests\n",
    "src/calc.py": "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n",
    "tests/test_calc.py": (
        "from calc import add, mul\n\n\n"
        "def test_add():\n    assert add(2, 3) == 5\n\n\n"
        "def test_mul():\n    assert mul(2, 3) == 6\n"
    ),
}
# The bump: `add` is now broken on head (as if a dependency changed under it).
HEAD = {"src/calc.py": "def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n"}
FIX = {"src/calc.py": BASE["src/calc.py"]}
TARGET = "tests.test_calc::test_add"
