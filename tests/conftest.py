"""The scripts create cache/ and staging/ next to themselves when imported, so every test imports a copy of
scripts/ from its own temporary folder. No test reads the published set or reaches the network."""
import importlib, os, shutil, socket, sys
import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k): raise AssertionError("a test tried to open a network connection")
    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project folder with a copy of scripts/; project.load(name) imports one of them."""
    shutil.copytree(os.path.join(REPO, "scripts"), tmp_path / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    names = {f[:-3] for f in os.listdir(tmp_path / "scripts") if f.endswith(".py")}
    for n in names: monkeypatch.delitem(sys.modules, n, raising=False)
    monkeypatch.syspath_prepend(str(tmp_path / "scripts"))

    class Project:
        root = tmp_path
        @staticmethod
        def load(name): return importlib.import_module(name)
    yield Project
    for n in names: sys.modules.pop(n, None)
