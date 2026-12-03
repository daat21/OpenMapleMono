#!/usr/bin/env python3
"""
Open Maple Mono = OpenMono Nerd (base) + Maple Mono NF CN (fills the CJK gaps).

Modelled on SpaceTimee/Fusion-JetBrainsMapleMono (FontForge MergeFonts: the base font
wins, the donor only adds code points the base lacks), re-done with fontTools + skia-pathops:

  * every glyph OpenMono already has is kept untouched (Latin, ligatures, all Nerd icons);
  * Maple glyphs for code points OpenMono lacks are copied in (CJK, kana, bopomofo,
    CJK punctuation, fullwidth forms, a few symbols);
  * copied outlines are normalised: overlaps removed, TrueType (clockwise) contour
    direction, duplicate points dropped, composites decomposed;
  * copied glyphs are shifted vertically so their optical centre matches OpenMono's
    (cap-height difference / 2);
  * OS/2 code-page / Unicode ranges are extended, xAvgCharWidth and isFixedPitch are
    kept monospace-friendly, and the family is renamed (OFL: no Reserved Font Name reuse).

Weights 100-800: OpenMono Nerd only ships Regular / Bold (+ italics). Every other weight is
built from plain OpenMono of that weight and made to match OpenMono Nerd:

  * what OpenMono Nerd changes is found by comparing it with plain OpenMono of the same
    style (Regular / Bold / italics);
  * symbols OpenMono Nerd draws in one cell instead of two (arrows, dashes, geometric
    shapes, ...) use plain OpenMono's own single-cell alternate (its NWID feature) of the
    same weight, so their stroke weight matches the text;
  * Nerd glyphs (icons, braille, Powerline, ...) are copied unchanged from OpenMono Nerd
    Regular (weights 100-500) or Bold (600-800): icons are weight-independent;
  * Maple Mono of the same weight fills the CJK gaps.

Every style ends up with the same character set and the same cell widths.

Run (no install needed):
  uv run --no-project --with fonttools==4.69.1 --with skia-pathops==0.9.2 \
      python -I -X utf8 build_openmaple.py \
      --base-dir  <folder with OpenMonoNerd-*.ttf> \
      --plain-dir <folder with OpenMono-*.ttf>       (optional: enables the other weights) \
      --donor-dir <folder with MapleMonoNormal-NF-CN-*.ttf> \
      --out-dir   fonts
"""
import argparse
import copy
import pathlib
import sys
import time
import unicodedata
from typing import NamedTuple, Optional

import pathops
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont

FAMILY = "Open Maple Mono"
PS_FAMILY = "OpenMapleMono"


class Style(NamedTuple):
    out: str                  # output file style, e.g. "MediumItalic"
    base_kind: str            # "nerd" = OpenMonoNerd-<out>, "plain" = OpenMono-<out>
    nerd_style: Optional[str]  # OpenMonoNerd style to take Nerd glyphs from (plain bases only)
    legacy_suffix: str        # appended to FAMILY for name ID 1 (GDI's 4-style family model)
    legacy_sub: str           # name ID 2
    typo_sub: str             # name ID 17 (and the style part of the full name)


# (weight name, OS/2 weight); Maple Mono has no 900, so the family stops at 800
WEIGHTS = [("Thin", 100), ("ExtraLight", 200), ("Light", 300), ("Regular", 400),
           ("Medium", 500), ("SemiBold", 600), ("Bold", 700), ("ExtraBold", 800)]


def make_styles():
    styles = []
    for name, weight in WEIGHTS:
        for italic in (False, True):
            out = (name if name != "Regular" else "") + ("Italic" if italic else "") or "Regular"
            ribbi = name in ("Regular", "Bold")
            if ribbi:
                legacy_sub = ("Bold " if name == "Bold" else "") + ("Italic" if italic else "")
                legacy_sub = legacy_sub.strip() or "Regular"
            else:
                legacy_sub = "Italic" if italic else "Regular"
            typo_sub = " ".join(p for p in (name if name != "Regular" or not italic else "",
                                             "Italic" if italic else "") if p)
            nerd_style = ("Bold" if weight >= 600 else "") + ("Italic" if italic else "") or "Regular"
            styles.append(Style(out, "nerd" if ribbi else "plain", None if ribbi else nerd_style,
                                "" if ribbi else f" {name}", legacy_sub, typo_sub))
    return styles


STYLES = make_styles()

# never copy control / format characters
SKIP_CPS = {0x0000, 0x000D, 0xFEFF}
# OS/2 ulCodePageRange1 bits for CJK: 17 = JIS/Japan, 18 = GB2312 (Simplified Chinese), 20 = Big5
CJK_CODEPAGE_BITS = (1 << 17) | (1 << 18) | (1 << 20)


def normalised_glyph(donor_gs, gname, dy):
    """Draw donor glyph (decomposed, shifted), remove overlaps, force clockwise, return TT glyph."""
    path = pathops.Path()
    donor_gs[gname].draw(TransformPen(path.getPen(glyphSet=donor_gs), (1, 0, 0, 1, 0, dy)))
    fallback = False
    try:
        path = pathops.simplify(path, fix_winding=True, clockwise=True)
    except pathops.PathOpsError:
        fallback = True  # keep the shifted outline as-is
    tt_pen = TTGlyphPen(glyphSet=None)
    path.draw(Cu2QuPen(tt_pen, max_err=1.0, reverse_direction=False))
    glyph = tt_pen.glyph()
    glyph.recalcBounds(None)
    return glyph, fallback


def exact_glyph(src, src_gs, gname):
    """Copy a glyph unchanged; composites are decomposed so they don't depend on src glyph names."""
    g = src["glyf"][gname]
    if not g.isComposite():
        return copy.deepcopy(g)
    rec = DecomposingRecordingPen(src_gs)
    src_gs[gname].draw(rec)
    pen = TTGlyphPen(glyphSet=None)
    rec.replay(pen)
    glyph = pen.glyph()
    glyph.recalcBounds(None)
    return glyph


def outline_key(font, gname):
    """Comparable outline of a glyph (components resolved)."""
    glyf = font["glyf"]
    coords, end_pts, flags = glyf[gname].getCoordinates(glyf)
    return list(coords), list(end_pts), bytes(f & 1 for f in flags)


def nwid_alternates(font):
    """Glyph -> its single-cell alternate from OpenMono's NWID ("narrow width") GSUB feature."""
    out = {}
    if "GSUB" not in font:
        return out
    table = font["GSUB"].table
    lookups = table.LookupList.Lookup
    for rec in table.FeatureList.FeatureRecord:
        if rec.FeatureTag != "NWID":
            continue
        for li in rec.Feature.LookupListIndex:
            lookup = lookups[li]
            for st in lookup.SubTable:
                sub = st.ExtSubTable if lookup.LookupType == 7 else st
                if getattr(sub, "mapping", None):
                    out.update(sub.mapping)
    return out


_NERD_CHANGES = {}


def nerd_changes(nerd_path, ref_path):
    """What OpenMono Nerd changes compared with plain OpenMono of the same style.

    Returns (wider_or_narrower, redrawn): code points whose advance differs, and code points
    with the same advance but a different outline (Nerd-patched symbols such as U+2665).
    """
    key = (str(nerd_path), str(ref_path))
    if key not in _NERD_CHANGES:
        nerd, ref = TTFont(nerd_path, lazy=True), TTFont(ref_path, lazy=True)
        nc, rc = nerd.getBestCmap(), ref.getBestCmap()
        nh, rh = nerd["hmtx"].metrics, ref["hmtx"].metrics
        width, redrawn = [], []
        for cp, g in nc.items():
            if cp not in rc:
                continue
            if nh[g][0] != rh[rc[cp]][0]:
                width.append(cp)
            elif outline_key(nerd, g) != outline_key(ref, rc[cp]):
                redrawn.append(cp)
        _NERD_CHANGES[key] = (sorted(width), sorted(redrawn))
        nerd.close()
        ref.close()
    return _NERD_CHANGES[key]


class GlyphAdder:
    """Appends glyphs to a font and maps code points to them in every Unicode cmap subtable."""

    def __init__(self, font):
        self.font = font
        self.order = list(font.getGlyphOrder())
        self.existing = set(self.order)
        self.glyf, self.hmtx = font["glyf"], font["hmtx"]
        gdef = font["GDEF"].table if "GDEF" in font else None
        self.classdefs = gdef.GlyphClassDef.classDefs if gdef is not None and gdef.GlyphClassDef else None
        self.cmaps = [t for t in font["cmap"].tables if t.isUnicode() and t.format in (4, 12)]

    def add(self, name_hint, glyph, adv, lsb=None, glyph_class=1):
        new = name_hint if name_hint not in self.existing else f"{name_hint}.fused"
        while new in self.existing:
            new += "_"
        self.glyf.glyphs[new] = glyph
        if lsb is None:
            lsb = glyph.xMin if glyph.numberOfContours else 0
        self.hmtx.metrics[new] = (adv, lsb)
        if self.classdefs is not None and glyph_class:
            self.classdefs[new] = glyph_class
        self.order.append(new)
        self.existing.add(new)
        return new

    def map(self, cp, name):
        for t in self.cmaps:
            if t.format == 4 and cp > 0xFFFF:
                continue
            t.cmap[cp] = name

    def unmap(self, cp):
        for t in self.cmaps:
            t.cmap.pop(cp, None)

    def finish(self):
        self.font.setGlyphOrder(self.order)
        self.glyf.setGlyphOrder(self.order)


def match_nerd(adder, base_cmap, nerd_path, ref_path):
    """Make a plain OpenMono weight match OpenMono Nerd's character set and cell widths.

    * code points only plain OpenMono has are unmapped, so Maple fills them exactly as it
      does for the Regular / Bold styles;
    * symbols OpenMono Nerd draws in a different number of cells use this weight's own NWID
      alternate when it has the right width;
    * everything else OpenMono Nerd adds or redraws (icons, braille, Powerline, symbols
      without an alternate) is copied unchanged from OpenMono Nerd.
    """
    nerd = TTFont(nerd_path, lazy=True)
    nerd_gs, ncmap = nerd.getGlyphSet(), nerd.getBestCmap()
    ngdef = nerd["GDEF"].table if "GDEF" in nerd else None
    nclass = ngdef.GlyphClassDef.classDefs if ngdef is not None and ngdef.GlyphClassDef else {}
    width_cps, redrawn_cps = nerd_changes(nerd_path, ref_path)
    nwid = nwid_alternates(adder.font)
    base_hmtx = adder.hmtx.metrics

    for cp in [cp for cp in base_cmap if cp not in ncmap]:
        adder.unmap(cp)
        del base_cmap[cp]

    native = 0
    to_copy = {cp for cp in ncmap if cp not in base_cmap} | {cp for cp in redrawn_cps if cp in base_cmap}
    for cp in width_cps:
        if cp not in base_cmap:
            continue
        alt = nwid.get(base_cmap[cp])
        if alt is not None and base_hmtx[alt][0] == nerd["hmtx"][ncmap[cp]][0]:
            adder.map(cp, alt)
            base_cmap[cp] = alt
            native += 1
        else:
            to_copy.add(cp)

    copied = {}
    for cp in sorted(to_copy):
        g = ncmap[cp]
        if g not in copied:
            adv, lsb = nerd["hmtx"][g]
            copied[g] = adder.add(g, exact_glyph(nerd, nerd_gs, g), adv, lsb, nclass.get(g, 1))
        adder.map(cp, copied[g])
        base_cmap[cp] = copied[g]
    nerd.close()
    return {"nerd_copied": len(to_copy), "single_cell_native": native}


def set_name(name_table, name_id, value):
    """Replace a name ID on every platform record that has it; add a Windows record if absent."""
    found = False
    for rec in name_table.names:
        if rec.nameID == name_id:
            rec.string = value
            found = True
    if not found:
        name_table.setName(value, name_id, 3, 1, 0x409)


def build_style(style, base_path, nerd_path, ref_path, donor_path, out_path, version, fusion_copyright,
                fusion_url):
    t0 = time.time()
    base = TTFont(base_path)               # fully loaded: we modify it
    donor = TTFont(donor_path, lazy=True)  # read-only
    donor_gs = donor.getGlyphSet()
    bcmap, dcmap = dict(base.getBestCmap()), donor.getBestCmap()
    dmetrics = donor["hmtx"].metrics
    adder = GlyphAdder(base)

    # 1. plain OpenMono weights: match OpenMono Nerd first
    nerd_stats = match_nerd(adder, bcmap, nerd_path, ref_path) if nerd_path else {}

    # 2. Maple fills whatever is still missing (CJK etc.)
    dy = round((base["OS/2"].sCapHeight - donor["OS/2"].sCapHeight) / 2)
    gap = sorted(cp for cp in dcmap if cp not in bcmap and cp not in SKIP_CPS)
    copied, fallbacks = {}, []
    for cp in gap:
        dname = dcmap[cp]
        if dname not in copied:
            glyph, fb = normalised_glyph(donor_gs, dname, dy)
            if fb:
                fallbacks.append(cp)
            adv = dmetrics[dname][0]
            # 3 = mark (zero-width combining kana marks), 1 = base
            gclass = 3 if adv == 0 and unicodedata.combining(chr(cp)) else 1
            copied[dname] = adder.add(dname, glyph, adv, glyph_class=gclass)
        adder.map(cp, copied[dname])
    adder.finish()

    # --- OS/2 ---
    os2 = base["OS/2"]
    os2.ulCodePageRange1 |= CJK_CODEPAGE_BITS
    os2.recalcUnicodeRanges(base)
    # the cell width (advance of "0"): Windows uses xAvgCharWidth to recognise monospace fonts
    os2.xAvgCharWidth = base["hmtx"][bcmap[ord("0")]][0]
    base["post"].isFixedPitch = 1

    # --- names ---
    nm = base["name"]
    base_copyright = nm.getDebugName(0) or ""
    donor_copyright = donor["name"].getDebugName(0) or ""
    base_ver = (nm.getDebugName(5) or "").replace("Version ", "").split(";")[0]
    donor_ver = (donor["name"].getDebugName(5) or "").replace("Version ", "").split(";")[0]
    base_label = "OpenMono Nerd" if style.base_kind == "nerd" else "OpenMono (+ Nerd glyphs)"
    copyright_lines = [base_copyright, donor_copyright] + ([fusion_copyright] if fusion_copyright else [])
    set_name(nm, 0, "\n".join(copyright_lines))
    set_name(nm, 1, FAMILY + style.legacy_suffix)
    set_name(nm, 2, style.legacy_sub)
    set_name(nm, 3, f"{version};{PS_FAMILY}-{style.out}")
    set_name(nm, 4, f"{FAMILY} {style.typo_sub}")
    set_name(nm, 5, f"Version {version}; {base_label} {base_ver} + Maple Mono NF CN {donor_ver}")
    set_name(nm, 6, f"{PS_FAMILY}-{style.out}")
    set_name(nm, 10, "OpenMono Nerd with the CJK gaps filled by Maple Mono NF CN (fused, OFL-1.1).")
    if fusion_url:
        set_name(nm, 11, fusion_url)
    set_name(nm, 16, FAMILY)
    set_name(nm, 17, style.typo_sub)
    # head.fontRevision is a 16.16 fixed number: use the first two version components
    base["head"].fontRevision = float(".".join(version.split(".")[:2]))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    base.save(out_path)
    result = {"style": style.out, "weight": os2.usWeightClass, "dy": dy, **nerd_stats,
              "maple_codepoints_added": len(gap), "total_glyphs": len(adder.order),
              "pathops_fallbacks": [f"U+{c:04X}" for c in fallbacks], "seconds": round(time.time() - t0, 1)}
    base.close()
    donor.close()
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-dir", required=True, help="folder with OpenMonoNerd-*.ttf")
    ap.add_argument("--plain-dir", default="", help="folder with OpenMono-*.ttf; enables the non-Nerd weights")
    ap.add_argument("--donor-dir", required=True, help="folder with MapleMonoNormal-NF-CN-*.ttf (or MapleMono-NF-CN-*)")
    ap.add_argument("--donor-prefix", default="MapleMonoNormal-NF-CN", help="donor file prefix")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--styles", default="", help="comma-separated subset of styles to build, e.g. Thin,Medium")
    ap.add_argument("--version", default="1.000", help="fused font version, e.g. 1.1001.79")
    ap.add_argument("--fusion-copyright", default="", help="extra copyright line for the fusion author")
    ap.add_argument("--fusion-url", default="", help="project URL written to name ID 11")
    a = ap.parse_args()
    base_dir, donor_dir, out_dir = map(pathlib.Path, (a.base_dir, a.donor_dir, a.out_dir))
    plain_dir = pathlib.Path(a.plain_dir) if a.plain_dir else None
    wanted = {s.strip() for s in a.styles.split(",") if s.strip()}

    for style in STYLES:
        if wanted and style.out not in wanted:
            continue
        if style.base_kind == "plain":
            if plain_dir is None:
                print(f"skip {style.out}: needs --plain-dir (plain OpenMono)", flush=True)
                continue
            bp = plain_dir / f"OpenMono-{style.out}.ttf"
            np_ = base_dir / f"OpenMonoNerd-{style.nerd_style}.ttf"
            rp = plain_dir / f"OpenMono-{style.nerd_style}.ttf"
        else:
            bp = base_dir / f"OpenMonoNerd-{style.out}.ttf"
            np_ = rp = None
        dp = donor_dir / f"{a.donor_prefix}-{style.out}.ttf"
        for p in (bp, np_, rp, dp):
            if p is not None and not p.exists():
                sys.exit(f"missing input: {p}")
        op = out_dir / f"{PS_FAMILY}-{style.out}.ttf"
        print(build_style(style, bp, np_, rp, dp, op, a.version, a.fusion_copyright, a.fusion_url), flush=True)


if __name__ == "__main__":
    main()
