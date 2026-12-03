import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("bootstrap", Path(__file__).parents[1] / "scripts" / "bootstrap.py")
bootstrap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)


def test_min_python():
    assert bootstrap.min_python('requires-python = ">=3.12"') == (3, 12)
    assert bootstrap.min_python("") == (3, 11)


def test_find_python_takes_the_newest_that_fits():
    paths = {"python3.13": "/b/3.13", "python3.11": "/b/3.11", "python3": "/usr/bin/python3"}
    versions = {"/b/3.13": (3, 13), "/b/3.11": (3, 11), "/usr/bin/python3": (3, 9)}
    found = bootstrap.find_python((3, 11), which=paths.get, version=versions.get)
    assert found == ("/b/3.13", (3, 13))
    assert bootstrap.find_python((3, 14), which=paths.get, version=versions.get) is None


def test_executor_from_config():
    assert bootstrap.executor("") == "claude"
    assert bootstrap.executor("ai:\n  executor: codex\n  models:\n    tailor: opus\n") == "codex"
    assert bootstrap.executor("reviewer:\n  executor: codex\nai:\n  models: {}\n") == "claude"
