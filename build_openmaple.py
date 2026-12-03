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

Weights: OpenMono Nerd only ships Regular / Bold (+ italics). Medium (500) and SemiBold (600)
are built from plain OpenMono of that weight, with the Nerd glyphs (icons, braille, ...)
copied unchanged from OpenMono Nerd (icons are weight-independent), then filled with
Maple Mono of the same weight.

Run (no install needed):
  uv run --no-project --with fonttools==4.69.1 --with skia-pathops==0.9.2 \
      python -I -X utf8 build_openmaple.py \
      --base-dir  <folder with OpenMonoNerd-*.ttf> \
      --plain-dir <folder with OpenMono-*.ttf>       (optional: enables Medium / SemiBold) \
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
    out: str               # output file style, e.g. "MediumItalic"
    base_kind: str         # "nerd" = OpenMonoNerd-<base_style>, "plain" = OpenMono-<base_style>
    base_style: str
    icons_from: Optional[str]  # OpenMonoNerd style to copy Nerd glyphs from (plain bases only)
    donor_style: str       # Maple style
    legacy_suffix: str     # appended to FAMILY for name ID 1 (GDI's 4-style family model)
    legacy_sub: str        # name ID 2
    typo_sub: str          # name ID 17 (and the style part of the full name)


STYLES = [
    Style("Regular", "nerd", "Regular", None, "Regular", "", "Regular", "Regular"),
    Style("Italic", "nerd", "Italic", None, "Italic", "", "Italic", "Italic"),
    Style("Medium", "plain", "Medium", "Regular", "Medium", " Medium", "Regular", "Medium"),
    Style("MediumItalic", "plain", "MediumItalic", "Italic", "MediumItalic", " Medium", "Italic", "Medium Italic"),
    Style("SemiBold", "plain", "SemiBold", "Bold", "SemiBold", " SemiBold", "Regular", "SemiBold"),
    Style("SemiBoldItalic", "plain", "SemiBoldItalic", "BoldItalic", "SemiBoldItalic", " SemiBold", "Italic",
          "SemiBold Italic"),
    Style("Bold", "nerd", "Bold", None, "Bold", "", "Bold", "Bold"),
    Style("BoldItalic", "nerd", "BoldItalic", None, "BoldItalic", "", "Bold Italic", "Bold Italic"),
]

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


def add_nerd_glyphs(adder, base_cmap, icons_path):
    """Make a plain OpenMono weight match OpenMono Nerd's character set and cell widths.

    * code points only OpenMono Nerd has (icons, braille, ...) are copied in unchanged;
    * code points plain OpenMono draws double width (arrows, dashes, geometric shapes, ...)
      but OpenMono Nerd draws in one cell are remapped to the Nerd glyph, because terminals
      give those characters a single cell;
    * code points only plain OpenMono has are unmapped, so Maple fills them exactly as it
      does for the Regular / Bold styles (every weight ends up with the same cell widths).
    """
    src = TTFont(icons_path, lazy=True)
    src_gs, scmap = src.getGlyphSet(), src.getBestCmap()
    sgdef = src["GDEF"].table if "GDEF" in src else None
    sclass = sgdef.GlyphClassDef.classDefs if sgdef is not None and sgdef.GlyphClassDef else {}
    base_hmtx = adder.hmtx.metrics
    for cp in [cp for cp in base_cmap if cp not in scmap]:
        adder.unmap(cp)
        del base_cmap[cp]
    added = sorted(cp for cp in scmap if cp not in base_cmap)
    narrowed = sorted(cp for cp in scmap if cp in base_cmap
                      and base_hmtx[base_cmap[cp]][0] != src["hmtx"][scmap[cp]][0])
    copied = {}
    for cp in added + narrowed:
        g = scmap[cp]
        if g not in copied:
            adv, lsb = src["hmtx"][g]
            copied[g] = adder.add(g, exact_glyph(src, src_gs, g), adv, lsb, sclass.get(g, 1))
        adder.map(cp, copied[g])
        base_cmap[cp] = copied[g]
    src.close()
    return len(added), len(narrowed)


def set_name(name_table, name_id, value):
    """Replace a name ID on every platform record that has it; add a Windows record if absent."""
    found = False
    for rec in name_table.names:
        if rec.nameID == name_id:
            rec.string = value
            found = True
    if not found:
        name_table.setName(value, name_id, 3, 1, 0x409)


def build_style(style, base_path, icons_path, donor_path, out_path, version, fusion_copyright, fusion_url):
    t0 = time.time()
    base = TTFont(base_path)               # fully loaded: we modify it
    donor = TTFont(donor_path, lazy=True)  # read-only
    donor_gs = donor.getGlyphSet()
    bcmap, dcmap = dict(base.getBestCmap()), donor.getBestCmap()
    dmetrics = donor["hmtx"].metrics
    adder = GlyphAdder(base)

    # 1. plain OpenMono weights: bring in the Nerd glyphs / single-cell symbols first
    nerd_added, nerd_narrowed = add_nerd_glyphs(adder, bcmap, icons_path) if icons_path else (0, 0)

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
    result = {
        "style": style.out, "weight": os2.usWeightClass, "dy": dy, "nerd_codepoints_added": nerd_added,
        "narrowed_to_one_cell": nerd_narrowed,
        "maple_codepoints_added": len(gap), "total_glyphs": len(adder.order),
        "pathops_fallbacks": [f"U+{c:04X}" for c in fallbacks], "seconds": round(time.time() - t0, 1),
    }
    base.close()
    donor.close()
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-dir", required=True, help="folder with OpenMonoNerd-*.ttf")
    ap.add_argument("--plain-dir", default="", help="folder with OpenMono-*.ttf; enables Medium / SemiBold")
    ap.add_argument("--donor-dir", required=True, help="folder with MapleMonoNormal-NF-CN-*.ttf (or MapleMono-NF-CN-*)")
    ap.add_argument("--donor-prefix", default="MapleMonoNormal-NF-CN", help="donor file prefix")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--styles", default="", help="comma-separated subset of styles to build, e.g. Medium,SemiBold")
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
            bp = plain_dir / f"OpenMono-{style.base_style}.ttf"
            ip = base_dir / f"OpenMonoNerd-{style.icons_from}.ttf"
        else:
            bp = base_dir / f"OpenMonoNerd-{style.base_style}.ttf"
            ip = None
        dp = donor_dir / f"{a.donor_prefix}-{style.donor_style}.ttf"
        for p in (bp, ip, dp):
            if p is not None and not p.exists():
                sys.exit(f"missing input: {p}")
        op = out_dir / f"{PS_FAMILY}-{style.out}.ttf"
        print(build_style(style, bp, ip, dp, op, a.version, a.fusion_copyright, a.fusion_url), flush=True)


if __name__ == "__main__":
    main()
