"""Smoke tests: every module imports, top-level exports exist."""

import importlib
import importlib.util
import pkgutil

import bjlab


def test_every_module_imports():
    has_streamlit = importlib.util.find_spec("streamlit") is not None
    for mod in pkgutil.walk_packages(bjlab.__path__, "bjlab."):
        if mod.name.startswith("bjlab.ui.") and not has_streamlit:
            continue  # the UI is an optional extra
        importlib.import_module(mod.name)


def test_core_is_globally_accessible():
    from bjlab import (  # noqa: F401
        Action, Composition, DecisionContext, Hand, Rank, Rules, Shoe,
    )


def test_version():
    assert isinstance(bjlab.__version__, str)
