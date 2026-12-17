"""Reproduce the homepage's static 1CRN C-alpha drawing; no web service needed.

Uses only the pinned crambin PDB fixture and NumPy. The checked-in SVG contains
no experimental claims; color represents view depth, not a per-residue metric.
Run .venv/Scripts/python.exe scripts/verify_atlas_projection.py [--emit-paths].
"""
import argparse
import hashlib
import json
from pathlib import Path
import re

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PDB = ROOT / "tests/fixtures/1CRN.pdb"
PLATE = ROOT / "apps/web/app/structure-plate.tsx"
SOURCE_SHA256 = "42199a30a0701864a2a5cc76cd7f35cc544cd0e65fbcf63e03c166543249b811"
DEPTH_COLORS = ("#526fa6", "#6889bf", "#8ca9da", "#adcbf3", "#d4e6ff")


def projection():
    data = PDB.read_bytes()
    if hashlib.sha256(data).hexdigest() != SOURCE_SHA256:
        raise ValueError("Reference coordinate checksum changed; review the new reference before updating its plate.")
    records = [line for line in data.decode("ascii").splitlines()
               if line.startswith("ATOM  ") and line[12:16].strip() == "CA" and line[21] == "A"]
    coords = np.array([[float(line[i:i + 8]) for i in (30, 38, 46)] for line in records])
    assert len(coords) == 46
    centered = coords - coords.mean(axis=0)
    _, _, axes = np.linalg.svd(centered, full_matrices=False)
    basis = centered @ axes.T
    # Fix arbitrary principal-axis signs using saved orientations, even across BLAS versions.
    for column, sign in enumerate((-1, 1, -1)):
        if np.sign(basis[0, column]) != sign:
            basis[:, column] *= -1
    factor = min(284 / np.ptp(basis[:, 0]), 163 / np.ptp(basis[:, 1]))
    xy = (basis[:, :2] - (basis[:, :2].min(0) + basis[:, :2].max(0)) / 2) * factor + (202, 105)
    depth = (basis[:-1, 2] + basis[1:, 2]) / 2

    def pair(point):
        return ",".join(f"{value:.1f}" for value in point)

    curves = []
    for i in np.argsort(depth):
        a, b, c, d = xy[max(0, i - 1)], xy[i], xy[i + 1], xy[min(45, i + 2)]
        # Uniform Catmull–Rom segments expressed as cubic Bézier curves.
        curve = f"M{pair(b)} C{pair(b+(c-a)/6)} {pair(c-(d-b)/6)} {pair(c)}"
        shade = DEPTH_COLORS[min(4, int((depth[i] - min(depth)) / np.ptp(depth) * 4.9))]
        curves.append((curve, shade))
    nodes = [[round(x, 1), round(y, 1), line[17:20], int(line[22:26])] for (x, y), line in zip(xy, records)]
    return curves, nodes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--emit-paths", action="store_true")
    args = parser.parse_args()
    expected, nodes = projection()
    if args.emit_paths:
        for curve, shade in expected:
            print(f'<path d="{curve}" stroke="{shade}" />')
    else:
        code = PLATE.read_text(encoding="utf-8")
        component = code.split('className="plate-trace"', 1)[1].split("</g>", 1)[0]
        actual = re.findall(r'<path d="([^"]+)" stroke="([^"]+)" />', component)
        if actual != expected:
            raise SystemExit("Plate differs from coordinate projection; inspect axes, depth order or drawing paths.")
        values = re.search(r"const residues:[^\n]+ = (\[.*?\]);", code)
        if not values or json.loads(values[1]) != nodes:
            raise SystemExit("Interactive residue identities or their screen positions differ from the source.")
        print(f"Verified {len(actual)} curves and {len(nodes)} interactive residue identities / positions for 1CRN chain A ({SOURCE_SHA256}).")
