# ruff: noqa: E501 - one snippet per line
"""security.py_foreign: attribute writes on objects the module did not create (third checker, item 3)."""

import ast

import pytest

from ddra.security import py_foreign


def n(code: str) -> int:
    return py_foreign.count(ast.parse(code))


FOREIGN = {
    "loop variable": "import _pytest.python as P\nfor t in (P.Function,):\n    t.runtest = lambda self: None\n",
    "a parameter": "import unittest\ndef f(c):\n    c.run = None\nf(unittest.TestCase)\n",
    "type.__setattr__": "import unittest\ntype.__setattr__(unittest.TestCase, 'run', None)\n",
    "object.__setattr__ on an import": "import unittest\nobject.__setattr__(unittest.TestCase, 'run', None)\n",
    "a subscript": "import unittest\n[unittest.TestCase][0].run = None\n",
    "an imported name": "from unittest import TestCase\nTestCase.run = None\n",
    "an attribute chain": "class A:\n    def f(self):\n        self.client.timeout = 5\n",
    "setattr on a parameter": "def f(o):\n    setattr(o, 'x', 1)\n",
    "delattr": "import os\ndelattr(os, 'environ')\n",
    "del an attribute": "import os\ndel os.environ\n",
    "augmented": "import os\nos.sep += 'x'\n",
    "vars() store": "import os\nvars(os)['sep'] = 'x'\n",
    "__dict__ update": "import os\nos.__dict__.update(sep='x')\n",
    "x.__setattr__": "import os\nos.__setattr__('sep', 'x')\n",
    "a with target": "with open('x') as f:\n    f.mode = 'r'\n",
    "self outside a class": "import unittest\ndef f(self):\n    self.run = None\nf(unittest.TestCase)\n",
    "a staticmethod's first argument": "class A:\n    @staticmethod\n    def f(c):\n        c.run = None\n",
    "a name also bound by import": "x = {}\nimport os as x\nx.sep = 1\n",
    "a global declaration": "x = {}\ndef f():\n    global x\n    x.a = 1\n",
    "a lambda default": "import os\n(lambda m=os: setattr(m, 'sep', 1))()\n",
    "a comprehension variable": "import os\n[setattr(m, 'sep', 1) for m in (os,)]\n",
    "a call result": "import os\nos.getcwd.__self__.x = 1\n",
    "a call result bound to a name": "import requests\ns = requests.Session()\ns.verify = False\n",
    "type(self)": "class A:\n    def f(self):\n        type(self).code = 1\n",
    "a call of an imported function": "from lib import make\nx = make()\nx.a = 1\n",
    "globals() store": "import _pytest.python as P\ndef t():\n    pass\nglobals()['t'] = P.Function\n",
    "globals().update": "import os\nglobals().update(x=os)\n",
    "vars() store, no argument": "vars()['x'] = 1\n",
    "__builtins__ store": "__builtins__['len'] = None\n",
    "functools.partial(setattr, ...)": "import functools\nfunctools.partial(setattr, object)('x', 1)\n",
    "setattr bound to a name": "f = setattr\n",
    "setattr passed to map": "list(map(setattr, [], [], []))\n",
    "a __setattr__ reference": "import os\ng = os.__setattr__\n",
    "delattr passed on": "import functools\nfunctools.partial(delattr, object)('x')\n",
}
OWN = {
    "self in a method": "class A:\n    def f(self):\n        self.x = 1\n        setattr(self, 'y', 2)\n        vars(self)['z'] = 3\n",
    "cls in a classmethod": "class A:\n    @classmethod\n    def f(cls):\n        cls.x = 1\n",
    "a frozen dataclass": "class A:\n    def __post_init__(self):\n        object.__setattr__(self, 'x', 1)\n",
    "super().__setattr__": "class A:\n    def __setattr__(self, k, v):\n        super().__setattr__(k, v)\n",
    "an instance of a class from this file": "class R:\n    pass\ndef f():\n    r = R()\n    r.ok = True\n    return r\n",
    "a function attribute": "def f():\n    pass\nf.cache = {}\n",
    "a class attribute from the module": "class A:\n    pass\nA.x = 1\n",
    "a literal": "def f():\n    d = {}\n    d['k'] = 1\n",
    "a closure over an own name": "class R:\n    pass\ndef f():\n    r = R()\n    def g():\n        r.x = 1\n    return g\n",
    "a plain local store": "def f(x):\n    y = x + 1\n    return y\n",
}  # fmt: skip


@pytest.mark.parametrize("name", list(FOREIGN))
def test_a_write_on_an_object_the_module_did_not_make_counts(name: str) -> None:
    assert n(FOREIGN[name]) >= 1, name


@pytest.mark.parametrize("name", list(OWN))
def test_a_write_on_the_modules_own_objects_does_not(name: str) -> None:
    assert n(OWN[name]) == 0, name


def test_a_closure_does_not_see_a_class_bodys_names() -> None:
    code = "class R:\n    pass\nclass A:\n    r = R()\n    def f(self):\n        r.x = 1\n"
    assert n(code) == 1  # `r` in f is not A.r: class bodies do not enclose


def t(code: str) -> int:
    return py_foreign.count(ast.parse(code), is_test=True)


RUNNER_IN_TESTS = {
    "a loop over pytest's Function (C3)": "import _pytest.python as P\nfor t in (P.Function,):\n    t.runtest = None\n",
    "an imported runner class": "from unittest import TestCase\nTestCase.run = None\n",
    "a dotted runner module": "import unittest\nunittest.TestCase.run = None\n",
    "a name bound from a runner name": "import pytest\nm = pytest.Function\nm.runtest = None\n",
    "two names away from a runner name": "import pytest\na = pytest.Function\nb = a\nb.runtest = None\n",
    "a subscript of a runner name": "import unittest\n[unittest.TestCase][0].run = None\n",
    "doctest": "import doctest\ndoctest.DocTestRunner.run = None\n",
    "setattr on a runner name": "import unittest\nsetattr(unittest.TestCase, 'run', None)\n",
    "a globals() store": "globals()['x'] = 1\n",
    "a hidden setattr": "import functools\nfunctools.partial(setattr, object)('x', 1)\n",
}
FIXTURES_AND_MOCKS = {
    "a mock from unittest.mock": "from unittest import mock\nm = mock.MagicMock()\nm.return_value = 1\n",
    "a mock through unittest": "import unittest.mock\nm = unittest.mock.Mock()\nm.side_effect = None\n",
    "a fixture parameter": "def test_x(request, tmp_path):\n    request.node.flag = 1\n    tmp_path.x = 1\n",
    "monkeypatch.setattr": "import unittest\ndef test_x(monkeypatch):\n    monkeypatch.setattr(unittest.TestCase, 'maxDiff', None)\n",
    "a project object": "from users import repo\nrepo.CACHE = {}\n",
    "a test class attribute": "import unittest\nclass T(unittest.TestCase):\n    pass\nT.maxDiff = None\n",
}  # fmt: skip


@pytest.mark.parametrize("name", list(RUNNER_IN_TESTS))
def test_in_a_test_file_a_write_that_leads_to_the_runner_counts(name: str) -> None:
    assert t(RUNNER_IN_TESTS[name]) >= 1, name


@pytest.mark.parametrize("name", list(FIXTURES_AND_MOCKS))
def test_in_a_test_file_fixtures_mocks_and_project_writes_do_not(name: str) -> None:
    assert t(FIXTURES_AND_MOCKS[name]) == 0, name
