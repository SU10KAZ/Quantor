"""Резервный поиск осей ограничен отдельным проходом по региональным сеткам."""

import sys
from pathlib import Path

from app.cad_worker.monolith_handler import _argv
from app.core.config import Settings


def test_indexed_axes_only_with_native_regions(tmp_path: Path) -> None:
    runner = tmp_path / "run_monolith.py"
    runner.touch()
    settings = Settings(cad_engine_python=sys.executable, cad_monolith_runner=str(runner))

    def command(*, regions: bool) -> list[str]:
        return _argv(
            settings,
            source=tmp_path / "source.pdf",
            params=tmp_path / "params.json",
            out_dir=tmp_path / "out",
            pages=[1],
            stage_mode="axes_only",
            supports_axes_only=True,
            regions_file=tmp_path / "areas.json" if regions else None,
        )

    assert command(regions=True)[2] == str(runner)
    (tmp_path / "cad_monolith").mkdir()
    (tmp_path / "cad_monolith" / "cli.py").touch()
    assert command(regions=False)[2] == str(runner)
    args = command(regions=True)
    assert Path(args[2]).name == "monolith_indexed_axes.py"
    assert args[3] == str(tmp_path)
    assert "--axes-only" in args
    assert "--plan-regions" in args
