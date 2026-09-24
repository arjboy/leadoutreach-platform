import pytest

from leadgen.db.repo import Repo


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "data"
    monkeypatch.setenv("LEADGEN_DATA_DIR", str(d))
    return d


@pytest.fixture
def repo(data_dir):
    r = Repo()
    yield r
    r.close()
