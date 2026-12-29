# SPDX-License-Identifier: Apache-2.0
"""Build an IR-only OpenDB view. Never write the design ODB or the PDK.

OpenROAD lln-26.4.post5 treats a routing keepout between two VPWR pins
as conducting material (PSM-0043). Use physical Metal4 and via geometry to
distinguish empty space from a short, after detailed routing is complete.
"""

import json
from pathlib import Path


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def certify(gds):
    """Run in LibreLane Python, where KLayout is available. Coordinates in nm."""
    import klayout.db as k

    layout = k.Layout()
    layout.read(str(gds))
    cell = layout.top_cell()
    require(layout.dbu == 0.001, "Unexpected SRAM GDS scale")
    metal = k.Region(cell.begin_shapes_rec(layout.layer(50, 0)))
    pins = k.Region(cell.shapes(layout.layer(50, 2)))
    vias = k.Region(cell.begin_shapes_rec(layout.layer(49, 0)))
    require(not pins.is_empty() and (pins ^ metal).is_empty(),
            "Metal4 drawing differs from SRAM pin metal")
    labels = {s.text.string: [] for s in cell.shapes(layout.layer(50, 25)).each() if s.is_text()}
    for s in cell.shapes(layout.layer(50, 25)).each():
        if s.is_text():
            labels[s.text.string].append(k.Point(s.text.x, s.text.y))
    ports = []
    for pin in pins.each():
        box = pin.bbox()
        names = [name for name, points in labels.items() for p in points if box.contains(p)]
        require(pin.is_box() and len(names) == 1, f"Ambiguous Metal4 pin {box}")
        ports.append([names[0], box.left, box.bottom, box.right, box.top])
    gaps = []
    for name, x0, y0, x1, y1 in ports:
        if name != "VDDARRAY!":
            continue
        lower, = [t for n, l, b, r, t in ports if n == "VDD!" and (l, r) == (x0, x1)]
        gap = k.Region(k.Box(x0, lower, x1, y0))
        require(lower < y0 and (gap & metal).is_empty() and (gap & vias).is_empty(),
                f"Physical metal/via in {cell.name} gap at x={x0}")
        gaps.append([x0, lower, x1, y0])
    require(gaps, f"No split columns in {cell.name}")
    print(f"{cell.name}: {len(gaps)} empty Metal4 gaps verified against GDS", flush=True)
    return {"ports": sorted(ports), "gaps": gaps}


def analysis_master(odb, lib, src, proof):
    """Retain every pin and obstruction except the certified empty spans."""
    dst = odb.dbMaster_create(lib, src.getName())
    dst.setType(src.getType())
    dst.setWidth(src.getWidth())
    dst.setHeight(src.getHeight())
    require(src.getOrigin() == [0, 0] and not src.getPolygonObstructions(), "Unexpected master")
    ports = []
    for term in src.getMTerms():
        new = odb.dbMTerm_create(dst, term.getName(), term.getIoType(), term.getSigType(), term.getShape())
        for pin in term.getMPins():
            require(not pin.getPolygonGeometry(), "Unexpected polygon pin")
            copy = odb.dbMPin_create(new)
            for b in pin.getGeometry():
                coords = [b.xMin(), b.yMin(), b.xMax(), b.yMax()]
                odb.dbBox_create(copy, b.getTechLayer(), *coords)
                if b.getTechLayer().getName() == "Metal4":
                    ports.append([term.getName(), *coords])
    require(sorted(ports) == proof["ports"], "GDS and OpenDB Metal4 pins differ")
    clipped = 0
    for b in src.getObstructions():
        layer = b.getTechLayer()
        x0, y0, x1, y1 = b.xMin(), b.yMin(), b.xMax(), b.yMax()
        spans = [(x0, x1)]
        if layer.getName() == "Metal4":
            for l, bottom, r, top in proof["gaps"]:
                if x0 < l < r < x1 and bottom < y0 < y1 < top:
                    spans = [(x0, l), (r, x1)]
                    clipped += 1
                    break
        for left, right in spans:
            shape = odb.dbBox_create(dst, layer, left, y0, right, y1)
            if b.getMinSpacing() >= 0:
                shape.setMinSpacing(b.getMinSpacing())
    require(clipped == len(proof["gaps"]), "Unexpected Metal4 obstruction pattern")
    dst.setFrozen()
    return dst


def build():
    import odb

    spec = json.loads(Path("sram_geometry.json").read_text())
    database = odb.dbDatabase.create()
    odb.read_db(database, spec["odb"])
    block = database.getChip().getBlock()
    odb.write_def(block, "before.def")
    lib = odb.dbLib_create(database, "psm_sram", block.getTech())
    for name, proof in spec["macros"].items():
        instances = [i for i in block.getInsts() if i.getMaster().getName() == name]
        dst = analysis_master(odb, lib, instances[0].getMaster(), proof)
        for inst in instances:
            for pin, net in (("VDD!", "VPWR"), ("VDDARRAY!", "VPWR"), ("VSS!", "VGND")):
                require(inst.findITerm(pin).getNet().getName() == net, f"Wrong net on {pin}")
            require(inst.swapMaster(dst), f"Cannot build power model for {inst.getName()}")
    odb.write_def(block, "after.def")
    require(Path("before.def").read_bytes() == Path("after.def").read_bytes(),
            "IR view changes physical design")
    print("PSM geometry verified, identical DEF before and after")
    odb.write_db(database, "psm.odb")


if __name__ == "__main__":
    build()
