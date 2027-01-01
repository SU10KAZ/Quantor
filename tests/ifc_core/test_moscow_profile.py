"""Предконтроль профиля Москвы на синтетических файлах STEP."""

import logging
import sys
from collections.abc import Callable
from hashlib import sha256
from importlib.util import find_spec
from pathlib import Path
from types import ModuleType
from typing import BinaryIO

import pytest

from tools.ifc_core import moscow_profile
from tools.ifc_core.moscow_profile import (
    MAX_MOSCOW_IFC_BYTES,
    UNCHECKED_SUBMISSION_ITEMS,
    check_moscow_ifc,
)

REFERENCE_VIEW = "'ViewDefinition [ReferenceView_V1.2]'"
RECORDS = (
    "IFCCARTESIANPOINT((0.,0.,0.))",
    "IFCAXIS2PLACEMENT3D(#1,$,$)",
    "IFCDIRECTION((0.,0.,1.))",
    "IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-05,#2,$)",
    "IFCGEOMETRICREPRESENTATIONSUBCONTEXT('Body','Model',*,*,*,*,#4,$,.MODEL_VIEW.,$)",
    "IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.)",
    "IFCUNITASSIGNMENT((#6))",
    "IFCPROJECT('0000000000000000000001',$,'Project',$,$,$,$,(#4),#7)",
    "IFCLOCALPLACEMENT($,#2)",
    "IFCSITE('0000000000000000000002',$,'Site',$,$,#9,$,$,.ELEMENT.,$,$,$,$,$)",
    "IFCLOCALPLACEMENT(#9,#2)",
    "IFCBUILDING('0000000000000000000003',$,'B',$,$,#11,$,$,.ELEMENT.,$,$,$)",
    "IFCLOCALPLACEMENT(#11,#2)",
    "IFCBUILDINGSTOREY('0000000000000000000004',$,'L1',$,$,#13,$,$,.ELEMENT.,0.)",
    "IFCRELAGGREGATES('0000000000000000000005',$,$,$,#8,(#10))",
    "IFCRELAGGREGATES('0000000000000000000006',$,$,$,#10,(#12))",
    "IFCRELAGGREGATES('0000000000000000000007',$,$,$,#12,(#14))",
    "IFCCARTESIANPOINTLIST2D(((0.,0.),(6000.,0.),(6000.,4000.),(0.,4000.),(0.,0.)))",
    "IFCINDEXEDPOLYCURVE(#18,$,$)",
    "IFCARBITRARYCLOSEDPROFILEDEF(.AREA.,$,#19)",
    "IFCEXTRUDEDAREASOLID(#20,#2,#3,200.)",
    "IFCSHAPEREPRESENTATION(#5,'Body','SweptSolid',(#21))",
    "IFCPRODUCTDEFINITIONSHAPE($,$,(#22))",
    "IFCLOCALPLACEMENT(#13,#2)",
    "IFCSLAB('0000000000000000000008',$,'S-1',$,$,#24,#23,$,.FLOOR.)",
    "IFCRELCONTAINEDINSPATIALSTRUCTURE('0000000000000000000009',$,$,$,(#25),#14)",
)

Validate = Callable[[str, logging.Logger], None]


def make_ifc(*extra: str, views: str = REFERENCE_VIEW, schemas: str = "'IFC4'") -> str:
    records = "".join(
        f"#{number}={record};\n"
        for number, record in enumerate((*RECORDS, *extra), start=1)
    )
    return (
        "ISO-10303-21;\nHEADER;\n"
        f"FILE_DESCRIPTION(({views}),'2;1');\n"
        "FILE_NAME('slab.ifc','2026-01-01T00:00:00',('Q'),('Q'),'Q','Q','');\n"
        f"FILE_SCHEMA(({schemas}));\nENDSEC;\nDATA;\n"
        f"{records}ENDSEC;\nEND-ISO-10303-21;\n"
    )


def save(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "model.ifc"
    path.write_bytes(text.encode("ascii"))
    return path


def fake_ifcopenshell(monkeypatch: pytest.MonkeyPatch, validate: Validate) -> None:
    package = ModuleType("ifcopenshell")
    vars(package).update(Error=RuntimeError)
    validator = ModuleType("ifcopenshell.validate")
    vars(validator).update(validate=validate)
    monkeypatch.setitem(sys.modules, "ifcopenshell", package)
    monkeypatch.setitem(sys.modules, "ifcopenshell.validate", validator)


def accept_all(path: str, logger: logging.Logger) -> None:
    logger.info("проверен %s", path)


def test_valid_reference_view(tmp_path: Path) -> None:
    text = make_ifc()
    available = find_spec("ifcopenshell") is not None

    report = check_moscow_ifc(
        save(tmp_path, text),
        expected_sha256=sha256(text.encode("ascii")).hexdigest(),
        run_ifcopenshell_validate=available,
    )

    assert report.schema_issues == (() if available else ("validation_skipped",))
    assert report.spf_ok
    assert report.ifc4_ok
    assert report.reference_view_ok
    assert report.entities_ok
    assert report.size_ok
    assert report.disallowed_entities == ()
    assert report.entity_count == len(RECORDS)
    assert report.size_bytes == len(text)
    assert report.schema_validated is available
    assert report.content_verified is available
    assert report.submission_ready is False
    assert report.unchecked_submission_items == UNCHECKED_SUBMISSION_ITEMS
    assert UNCHECKED_SUBMISSION_ITEMS
    assert MAX_MOSCOW_IFC_BYTES == 500_000_000


@pytest.mark.parametrize(
    "views",
    [
        "'ViewDefinition [CoordinationView]'",
        "'ViewDefinition [ReferenceView_V1.2, QuantityTakeOffAddOnView]'",
        f"{REFERENCE_VIEW},{REFERENCE_VIEW}",
        f"{REFERENCE_VIEW},'ViewDefinition [CoordinationView]'",
        "'no view'",
    ],
)
def test_other_view_definition_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, views: str
) -> None:
    fake_ifcopenshell(monkeypatch, accept_all)

    report = check_moscow_ifc(save(tmp_path, make_ifc(views=views)))

    assert report.spf_ok
    assert report.schema_validated
    assert report.reference_view_ok is False
    assert report.content_verified is False


def test_comment_next_to_view_definition_is_allowed(tmp_path: Path) -> None:
    text = make_ifc(views=f"{REFERENCE_VIEW},'Comment [slab]'")

    report = check_moscow_ifc(save(tmp_path, text), run_ifcopenshell_validate=False)

    assert report.reference_view_ok


@pytest.mark.parametrize("schemas", ["'IFC2X3'", "'IFC4X3_ADD2'", "'IFC4','IFC4'"])
def test_other_schema_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, schemas: str
) -> None:
    fake_ifcopenshell(monkeypatch, accept_all)

    report = check_moscow_ifc(save(tmp_path, make_ifc(schemas=schemas)))

    assert report.spf_ok
    assert report.ifc4_ok is False
    assert report.content_verified is False


def test_disallowed_entities_are_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_ifcopenshell(monkeypatch, accept_all)
    extra = ("IFCPOLYLINE((#1,#1))", "IFCFAKECUSTOMENTITY($)", "IFCFAKECUSTOMENTITY($)")

    report = check_moscow_ifc(save(tmp_path, make_ifc(*extra)))

    assert report.spf_ok
    assert report.entities_ok is False
    assert "IFCFAKECUSTOMENTITY" in report.disallowed_entities
    assert report.disallowed_entities == ("IFCFAKECUSTOMENTITY", "IFCPOLYLINE")
    assert report.entity_count == len(RECORDS) + 3
    assert report.content_verified is False


def test_entity_counts_come_from_single_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    slab = "IFCSLABSTANDARDCASE('000000000000000000000A',$,'S-2',$,$,#24,#23,$,.FLOOR.)"
    # Имя типа внутри строки записью не считается.
    path = save(tmp_path, make_ifc(slab, slab).replace("'S-1'", "'#1=IFCSLAB();'"))
    opened: list[Path] = []
    original = Path.open

    def spy(target: Path, mode: str) -> BinaryIO:
        assert mode == "rb"
        opened.append(target)
        return original(target, "rb")

    monkeypatch.setattr(Path, "open", spy)
    report = check_moscow_ifc(path, run_ifcopenshell_validate=False)

    assert opened == [path]
    assert report.spf_ok
    counts = dict(report.entity_counts)
    assert counts["IFCSLAB"] == 1
    assert counts["IFCSLABSTANDARDCASE"] == 2
    assert counts["IFCLOCALPLACEMENT"] == 4
    assert "IFCWALL" not in counts
    assert report.entity_counts == tuple(sorted(counts.items()))
    assert sum(counts.values()) == report.entity_count == len(RECORDS) + 2
    assert report.disallowed_entities == ("IFCSLABSTANDARDCASE",)


def test_size_limit_is_inclusive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_ifcopenshell(monkeypatch, accept_all)
    text = make_ifc()
    path = save(tmp_path, text)

    exact = check_moscow_ifc(path, max_bytes=len(text))
    over = check_moscow_ifc(path, max_bytes=len(text) - 1)

    assert exact.size_ok
    assert exact.content_verified
    assert over.size_ok is False
    assert over.content_verified is False


def test_sha256_mismatch_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="ifc_sha256_mismatch"):
        check_moscow_ifc(save(tmp_path, make_ifc()), expected_sha256="0" * 64)


@pytest.mark.parametrize(
    "text",
    [
        "",
        make_ifc()[: len(make_ifc()) // 2],
        make_ifc().removesuffix("END-ISO-10303-21;\n"),
        make_ifc().removesuffix(";\n"),
        make_ifc() + "tail",
        make_ifc() + "/* tail */",
        make_ifc().replace("FILE_NAME", "FILE_TITLE"),
        make_ifc().replace("HEADER;\n", ""),
        make_ifc().replace("#2=", "#1="),
        make_ifc().replace("#3=", "3="),
        make_ifc().replace("(0.,0.,1.));", "(0.,0.,1.))"),
        make_ifc().replace("(0.,0.,1.));", "(0.,0.,1.);"),
        make_ifc().replace("(0.,0.,1.));", "(0.,0.,1.)));"),
        make_ifc().replace("'S-1'", "'S-1"),
        make_ifc().replace("DATA;\n", "DATA;\n/* open "),
        make_ifc().replace("S-1", "S\0"),
    ],
    ids=[
        "empty",
        "half",
        "no-end",
        "no-last-semicolon",
        "tail",
        "comment-tail",
        "no-file-name",
        "no-header",
        "duplicate-id",
        "no-hash",
        "lost-semicolon",
        "lost-paren",
        "extra-paren",
        "open-string",
        "open-comment",
        "nul",
    ],
)
def test_damaged_spf_is_reported(tmp_path: Path, text: str) -> None:
    report = check_moscow_ifc(save(tmp_path, text))

    assert report.spf_ok is False
    assert report.entities_ok is False
    assert report.schema_validated is False
    assert report.schema_issues == ("spf_invalid",)
    assert report.content_verified is False
    assert report.size_bytes == len(text)


@pytest.mark.parametrize("chunk_bytes", [1, 2, 3, 7, 1024 * 1024])
def test_comments_and_quotes_survive_chunk_borders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chunk_bytes: int
) -> None:
    monkeypatch.setattr(moscow_profile, "_CHUNK_BYTES", chunk_bytes)
    text = (
        make_ifc()
        .replace("'S-1'", "'O''Brien''s; /* text */ #1=IFCFAKE();'''")
        .replace("'L1'", "''")
        .replace("DATA;\n", "DATA;\n/** it's a comment;\n#1=IFCFAKE(); / * **/\n")
        .replace("#2=", "/**/#2 = /* a */ ")
        .replace("HEADER;", "/*/ still a comment */HEADER;")
    )

    report = check_moscow_ifc(save(tmp_path, text), run_ifcopenshell_validate=False)

    assert report.spf_ok
    assert report.ifc4_ok
    assert report.reference_view_ok
    assert report.entities_ok
    assert report.entity_count == len(RECORDS)


def test_skipped_validation_never_verifies_content(tmp_path: Path) -> None:
    report = check_moscow_ifc(
        save(tmp_path, make_ifc()), run_ifcopenshell_validate=False
    )

    assert report.spf_ok
    assert report.schema_validated is False
    assert report.schema_issues == ("validation_skipped",)
    assert report.content_verified is False
    assert report.submission_ready is False


def test_missing_ifcopenshell_never_verifies_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "ifcopenshell", None)

    report = check_moscow_ifc(save(tmp_path, make_ifc()))

    assert report.schema_validated is False
    assert report.schema_issues == ("ifcopenshell_unavailable",)
    assert report.content_verified is False


def test_validator_messages_become_issues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def validate(path: str, logger: logging.Logger) -> None:
        logger.info("не замечание")
        logger.error("For instance:\n    %s", path)
        raise RuntimeError("сбой")

    fake_ifcopenshell(monkeypatch, validate)
    path = save(tmp_path, make_ifc())

    # Отключённый в процессе logging не должен скрывать замечания.
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        report = check_moscow_ifc(path)
    finally:
        logging.disable(previous)

    first, second = report.schema_issues
    assert str(path) in first
    assert "сбой" in second
    assert report.schema_validated is False
    assert report.content_verified is False


def test_single_project_is_required(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_ifcopenshell(monkeypatch, accept_all)
    text = make_ifc().replace("IFCPROJECT(", "IFCPROJECTLIBRARY(")

    report = check_moscow_ifc(save(tmp_path, text))

    [issue] = report.schema_issues
    assert "IfcProject" in issue
    assert report.content_verified is False
