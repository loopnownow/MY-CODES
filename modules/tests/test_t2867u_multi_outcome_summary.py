"""t2867u: multi-outcome summary Results HTML factory path."""
from __future__ import annotations

from pathlib import Path

from modules.config.outcome import (
    MULTI_OUTCOME_SUMMARY_DIR,
    MULTI_OUTCOME_SUMMARY_NAME,
    is_results_html_name,
    multi_outcome_summary_relpath,
)
from modules.console.schema import _RESULT_SKIP_DIRS
from modules.stats import report as report_mod
from modules.stats.report import (
    clear_written_results_html,
    generate_multi_outcome_summary_html,
    generate_results_html,
    written_results_html,
)


def _mini_official_html(title: str, metric: str) -> str:
    return (
        "<!DOCTYPE html><html><head><title>"
        f"{title}</title></head><body>"
        '<div class="bg-pick" id="bgPick"><button>night</button></div>'
        f"<header><h1>{title}</h1></header>"
        f"<section><h2>Metrics</h2><p>{metric}</p>"
        '<img src="PNG/demo.png" alt="demo"></section>'
        "</body></html>"
    )


def test_multi_outcome_summary_path_conventions():
    rel = multi_outcome_summary_relpath()
    assert rel == f"{MULTI_OUTCOME_SUMMARY_DIR}/{MULTI_OUTCOME_SUMMARY_NAME}"
    assert MULTI_OUTCOME_SUMMARY_DIR not in _RESULT_SKIP_DIRS
    assert MULTI_OUTCOME_SUMMARY_DIR.lower() != "results"
    assert is_results_html_name(MULTI_OUTCOME_SUMMARY_NAME)
    assert MULTI_OUTCOME_SUMMARY_NAME.lower() not in {
        "project.html",
        "console.html",
        "index.html",
    }


def test_summary_embeds_official_pages_without_recompute(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(report_mod.cfg, "DRY_RUN", False, raising=False)
    clear_written_results_html()

    g_dir = tmp_path / "Group" / "CCC_vs_SBOT"
    e_dir = tmp_path / "EA_Group" / "EA-CCC_vs_EA-SBOT"
    g_dir.mkdir(parents=True)
    e_dir.mkdir(parents=True)
    (g_dir / "PNG").mkdir()
    (e_dir / "PNG").mkdir()
    (g_dir / "PNG" / "demo.png").write_bytes(b"x")
    (e_dir / "PNG" / "demo.png").write_bytes(b"y")

    g_html = g_dir / "CCC_vs_SBOT-results.html"
    e_html = e_dir / "EA-CCC_vs_EA-SBOT-results.html"
    g_html.write_text(
        _mini_official_html("CCC_vs_SBOT-results", "AUC_GROUP=0.9100"),
        encoding="utf-8",
    )
    e_html.write_text(
        _mini_official_html("EA-CCC_vs_EA-SBOT-results", "AUC_EA=0.8800"),
        encoding="utf-8",
    )

    entries = [
        {
            "path": str(g_html.resolve()),
            "out_dir": str(g_dir.resolve()),
            "outcome": "Group",
            "title": "CCC_vs_SBOT-results",
            "name": g_html.name,
        },
        {
            "path": str(e_html.resolve()),
            "out_dir": str(e_dir.resolve()),
            "outcome": "EA_Group",
            "title": "EA-CCC_vs_EA-SBOT-results",
            "name": e_html.name,
        },
    ]
    html = generate_multi_outcome_summary_html(
        project_root=tmp_path,
        entries=entries,
    )
    out = tmp_path / MULTI_OUTCOME_SUMMARY_DIR / MULTI_OUTCOME_SUMMARY_NAME
    assert out.is_file()
    body = out.read_text(encoding="utf-8")
    assert html
    assert "AUC_GROUP=0.9100" in body
    assert "AUC_EA=0.8800" in body
    assert "not recomputed" in body.lower() or "are not recomputed" in body
    assert 'src="../Group/CCC_vs_SBOT/PNG/demo.png"' in body.replace("\\", "/")
    assert 'src="../EA_Group/EA-CCC_vs_EA-SBOT/PNG/demo.png"' in body.replace("\\", "/")
    assert f'href="../Group/CCC_vs_SBOT/{g_html.name}"' in body.replace("\\", "/")
    # must not overwrite a project-root console start page
    assert not (tmp_path / "project.html").exists()
    assert not (tmp_path / "dll_OV.html").exists()
    assert out.parent.name == MULTI_OUTCOME_SUMMARY_DIR


def test_summary_skipped_when_no_entries(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(report_mod.cfg, "DRY_RUN", False, raising=False)
    clear_written_results_html()
    assert written_results_html() == []
    html = generate_multi_outcome_summary_html(project_root=tmp_path, entries=[])
    assert html == ""
    assert not (tmp_path / MULTI_OUTCOME_SUMMARY_DIR / MULTI_OUTCOME_SUMMARY_NAME).exists()
    captured = capsys.readouterr().out
    assert "skipped" in captured.lower()


def test_find_results_lists_summary(tmp_path, monkeypatch):
    from modules.console import settings_layer as sl

    monkeypatch.setattr(sl, "GROK_ROOT", tmp_path)
    proj = tmp_path / "drafting" / "demo_study"
    proj.mkdir(parents=True)
    summary_dir = proj / MULTI_OUTCOME_SUMMARY_DIR
    summary_dir.mkdir(parents=True)
    (summary_dir / MULTI_OUTCOME_SUMMARY_NAME).write_text(
        "<html><body>summary</body></html>",
        encoding="utf-8",
    )
    (proj / "demo_study.html").write_text("<html>console</html>", encoding="utf-8")
    monkeypatch.setattr(sl, "project_dir", lambda name, explicit_dir="": proj.resolve())
    hits = sl.find_results("demo_study")
    rels = [h["rel"] for h in hits]
    assert multi_outcome_summary_relpath() in rels
    assert "demo_study.html" not in rels

def _minimal_report_cfg(monkeypatch, *, outcome: str, keep=None):
    from modules import config as cfg
    from types import SimpleNamespace
    import pandas as pd

    monkeypatch.setattr(cfg, "DRY_RUN", False, raising=False)
    monkeypatch.setattr(cfg, "DO_HEATMAP", False, raising=False)
    monkeypatch.setattr(cfg, "DO_NRI", False, raising=False)
    monkeypatch.setattr(cfg, "DO_CORR", False, raising=False)
    monkeypatch.setattr(cfg, "DO_PARTIAL", False, raising=False)
    monkeypatch.setattr(cfg, "SAVE_TABLES", False, raising=False)
    monkeypatch.setattr(cfg, "GROUP_KEEP", list(keep or []), raising=False)
    monkeypatch.setattr(cfg, "GROUP_SOURCE_COL", outcome, raising=False)
    monkeypatch.setattr(cfg, "OUTCOME_COLS", [outcome], raising=False)
    monkeypatch.setattr(cfg, "OUTCOME_OUT_SUBDIR", False, raising=False)
    monkeypatch.setattr(cfg, "SUBPROJECT_BY_OUTCOME", {}, raising=False)
    monkeypatch.setattr(cfg, "GROUP_DISPLAY_POS", "", raising=False)
    monkeypatch.setattr(cfg, "GROUP_DISPLAY_NEG", "", raising=False)
    layer = SimpleNamespace()
    data = SimpleNamespace(all=layer, train=layer, test=layer)
    res_all = {"clin": SimpleNamespace(table1=pd.DataFrame()), "rad": None}
    return data, res_all


def test_generate_results_html_auto_registers_written_page(tmp_path, monkeypatch):
    """Official write must register; summary must work without manual entries=."""
    clear_written_results_html()
    assert written_results_html() == []

    out_a = tmp_path / "Group"
    out_b = tmp_path / "EA_Group"
    out_a.mkdir()
    out_b.mkdir()

    data, res_all = _minimal_report_cfg(monkeypatch, outcome="Group")
    html_a = generate_results_html(data, res_all, out_dir=str(out_a))
    assert html_a
    registered = written_results_html()
    assert len(registered) == 1
    assert registered[0]["outcome"] == "Group"
    assert Path(registered[0]["path"]).is_file()
    assert Path(registered[0]["path"]).parent == out_a.resolve()

    data_b, res_b = _minimal_report_cfg(monkeypatch, outcome="EA_Group")
    html_b = generate_results_html(data_b, res_b, out_dir=str(out_b))
    assert html_b
    registered = written_results_html()
    assert len(registered) == 2
    outcomes = {row["outcome"] for row in registered}
    assert outcomes == {"Group", "EA_Group"}

    # No manual entries= — must use the auto-registration registry.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(report_mod.cfg, "DRY_RUN", False, raising=False)
    summary_html = generate_multi_outcome_summary_html(project_root=tmp_path)
    out = tmp_path / MULTI_OUTCOME_SUMMARY_DIR / MULTI_OUTCOME_SUMMARY_NAME
    assert summary_html
    assert out.is_file()
    body = out.read_text(encoding="utf-8")
    assert "Outcome: Group" in body
    assert "Outcome: EA_Group" in body
    assert "not recomputed" in body.lower() or "are not recomputed" in body


def test_dry_run_skip_does_not_register(tmp_path, monkeypatch):
    from modules import config as cfg

    clear_written_results_html()
    data, res_all = _minimal_report_cfg(monkeypatch, outcome="Group")
    monkeypatch.setattr(cfg, "DRY_RUN", True, raising=False)
    out_dir = tmp_path / "Group"
    out_dir.mkdir()
    html = generate_results_html(data, res_all, out_dir=str(out_dir))
    assert html == ""
    assert written_results_html() == []
    assert list(out_dir.glob("*.html")) == []
