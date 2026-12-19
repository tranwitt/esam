"""The scale baseline generator (tests/scale/) writes a baseline ESAM accepts, the same every time."""

import sys
from pathlib import Path

import yaml

from esamkit.baseline import load_baseline
from esamkit.ontology import check_baseline, default_ontology

sys.path.insert(0, str(Path(__file__).parent / "scale"))
from make_scale_baseline import main  # noqa: E402


def test_the_generated_baseline_loads_and_passes_the_ontology(tmp_path):
    main([str(tmp_path / "a"), "--systems", "2", "--subsystems", "3", "--requirements", "12", "--tests", "5",
          "--system-requirements", "4"])
    base = load_baseline(tmp_path / "a" / "baseline.yaml")
    assert len(base.artifacts) == 2 + 2 * 3 * 4                      # an SSDD per system, four documents per subsystem
    errors = [f for f in check_baseline(default_ontology(), yaml.safe_load((tmp_path / "a" / "baseline.yaml").read_text()),
                                        tmp_path / "a" / "documents") if f.level == "error"]
    assert not errors, errors
    main([str(tmp_path / "b"), "--systems", "2", "--subsystems", "3", "--requirements", "12", "--tests", "5",
          "--system-requirements", "4"])
    for f in (tmp_path / "a" / "documents").iterdir():
        assert f.read_text() == (tmp_path / "b" / "documents" / f.name).read_text()
