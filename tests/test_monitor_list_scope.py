"""Changing a private list invalidates only the corresponding derived Monitor cache."""

import pytest

from src import personal_research_list as tracking


def test_watchlist_preserves_cache_on_noop_or_failed_edit_and_invalidates_on_change(tmp_path, monkeypatch):
    issuer, = tracking.add_research_issuer("local", "AMD", "0000002488", {}, project_root=tmp_path)
    directory = tmp_path / "outputs/local/personal-research-lists"
    cache = directory / tracking._monitor_cache_name("local")
    other = directory / tracking._monitor_cache_name("default")
    cache.write_bytes(b"latest")
    other.write_bytes(b"other profile")
    tracking.add_research_issuer("local", issuer.ticker, issuer.sec_cik, {}, project_root=tmp_path)
    assert cache.read_bytes() == b"latest"
    with monkeypatch.context() as patch:
        def interrupted(*args, **kwargs):
            raise OSError("interrupted")

        patch.setattr(tracking.os, "replace", interrupted)
        with pytest.raises(OSError, match="interrupted"):
            tracking.remove_research_issuer("local", issuer.sec_cik, project_root=tmp_path)
    assert cache.read_bytes() == b"latest"
    tracking.remove_research_issuer("local", issuer.sec_cik, project_root=tmp_path)
    assert not cache.exists()
    assert other.read_bytes() == b"other profile"
