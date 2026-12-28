import ifcopenshell as ifc
import pytest
from kr_net_ifc import _extrude, _read
from kr_net_layers import volume
from shapely import box


def test_ifc_layers_keep_absolute_coordinates():
    f = ifc.file(schema="IFC4")
    p = box(0, 0, 10, 12).difference(box(1, 1, 2, 3))
    start = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint((0.0, 0.0, -50.0)))
    loc = f.createIfcLocalPlacement(None, start)
    ctx = f.createIfcGeometricRepresentationContext(None, "Model", 3, 1e-5, start, None)
    rep = f.createIfcShapeRepresentation(
        ctx,
        "Body",
        "SweptSolid",
        [_extrude(f, p, 0, 10), _extrude(f, box(0, 0, 5, 12), 11, 4)],
    )
    e = f.createIfcWall(
        ifc.guid.new(),
        None,
        "wall",
        None,
        "vertical",
        loc,
        f.createIfcProductDefinitionShape(None, None, [rep]),
    )
    layers = _read(e)
    assert layers[0][:2] == (-50, -40)
    assert layers[1][:2] == (-39, -35)
    assert volume(layers) == pytest.approx((1180 + 240) / 1e9)
    assert layers[0][2].equals(p)
