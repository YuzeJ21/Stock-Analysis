"""Verify the private Mac entry point without a server or user profile."""

from scripts.launch_personal_dashboard import DISCOVER, _start_page
from src.personal_research_list import remove_research_issuer
from test_personal_research_list import add_reviewed


def test_start_page_depends_only_on_the_verified_local_list(tmp_path):
    assert _start_page(tmp_path) == DISCOVER
    assert list(tmp_path.iterdir()) == []
    add_reviewed(tmp_path, "AMD", "default")
    assert _start_page(tmp_path) == DISCOVER
    issuer, = add_reviewed(tmp_path, "NEM")
    assert _start_page(tmp_path) == "/?mode=research&page=monitor"
    remove_research_issuer("local", issuer.sec_cik, project_root=tmp_path)
    assert _start_page(tmp_path) == DISCOVER
    add_reviewed(tmp_path, "DUK")
    path = tmp_path / "outputs/local/personal-research-lists/local.json"
    path.write_text("unreadable", encoding="utf-8")
    assert _start_page(tmp_path) == DISCOVER
    assert path.read_text() == "unreadable"
