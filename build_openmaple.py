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

Run (no install needed):
  uv run --no-project --with fonttools==4.69.1 --with skia-pathops==0.9.2 \
      python -I -X utf8 build_openmaple.py \
      --base-dir  <folder with OpenMonoNerd-*.ttf> \
      --donor-dir <folder with MapleMonoNormal-NF-CN-*.ttf> \
      --out-dir   fonts
"""
import argparse
import pathlib
import sys
import time
import unicodedata

import pathops
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont

FAMILY = "Open Maple Mono"
PS_FAMILY = "OpenMapleMono"

# (base file style, donor file style, display style name, OS/2 weight)
STYLES = [
    ("Regular", "Regular", "Regular"),
    ("Bold", "Bold", "Bold"),
    ("Italic", "Italic", "Italic"),
    ("BoldItalic", "BoldItalic", "Bold Italic"),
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


def set_name(name_table, name_id, value):
    """Replace a name ID on every platform record that has it; add Windows/Mac records if absent."""
    found = False
    for rec in name_table.names:
        if rec.nameID == name_id:
            rec.string = value
            found = True
    if not found:
        name_table.setName(value, name_id, 3, 1, 0x409)


def build_style(base_path, donor_path, out_path, style_file, style_name, version, fusion_copyright, fusion_url):
    t0 = time.time()
    base = TTFont(base_path)               # fully loaded: we modify it
    donor = TTFont(donor_path, lazy=True)  # read-only
    donor_gs = donor.getGlyphSet()
    bcmap, dcmap = base.getBestCmap(), donor.getBestCmap()
    dmetrics = donor["hmtx"].metrics

    dy = round((base["OS/2"].sCapHeight - donor["OS/2"].sCapHeight) / 2)

    gap = sorted(cp for cp in dcmap if cp not in bcmap and cp not in SKIP_CPS)

    order = list(base.getGlyphOrder())
    existing = set(order)
    glyf, hmtx = base["glyf"], base["hmtx"]
    gdef = base["GDEF"].table if "GDEF" in base else None
    classdefs = gdef.GlyphClassDef.classDefs if gdef is not None and gdef.GlyphClassDef else None

    copied = {}       # donor glyph name -> new glyph name
    fallbacks = []
    for cp in gap:
        dname = dcmap[cp]
        if dname not in copied:
            new = dname if dname not in existing else f"{dname}.maple"
            while new in existing:
                new += "_"
            glyph, fb = normalised_glyph(donor_gs, dname, dy)
            if fb:
                fallbacks.append(cp)
            glyf.glyphs[new] = glyph
            adv = dmetrics[dname][0]
            hmtx.metrics[new] = (adv, glyph.xMin if glyph.numberOfContours else 0)
            if classdefs is not None:
                # 3 = mark (zero-width combining kana marks), 1 = base
                classdefs[new] = 3 if adv == 0 and unicodedata.combining(chr(cp)) else 1
            order.append(new)
            existing.add(new)
            copied[dname] = new
        new_name = copied[dname]
        for sub in base["cmap"].tables:
            if not sub.isUnicode():
                continue
            if sub.format == 4 and cp > 0xFFFF:
                continue
            if sub.format in (4, 12):
                sub.cmap[cp] = new_name

    base.setGlyphOrder(order)
    glyf.setGlyphOrder(order)

    # --- OS/2 ---
    os2 = base["OS/2"]
    avg = os2.xAvgCharWidth
    os2.ulCodePageRange1 |= CJK_CODEPAGE_BITS
    os2.recalcUnicodeRanges(base)
    os2.xAvgCharWidth = avg  # keep 600: Windows uses it to recognise monospace fonts
    base["post"].isFixedPitch = 1

    # --- names ---
    nm = base["name"]
    base_copyright = nm.getDebugName(0) or ""
    donor_copyright = donor["name"].getDebugName(0) or ""
    base_ver = (base["name"].getDebugName(5) or "").replace("Version ", "").split(";")[0]
    donor_ver = (donor["name"].getDebugName(5) or "").replace("Version ", "").split(";")[0]
    copyright_lines = [base_copyright, donor_copyright] + ([fusion_copyright] if fusion_copyright else [])
    set_name(nm, 0, "\n".join(copyright_lines))
    set_name(nm, 1, FAMILY)
    set_name(nm, 2, style_name)
    set_name(nm, 3, f"{version};{PS_FAMILY}-{style_file}")
    set_name(nm, 4, f"{FAMILY} {style_name}")
    set_name(nm, 5, f"Version {version}; OpenMono Nerd {base_ver} + Maple Mono NF CN {donor_ver}")
    set_name(nm, 6, f"{PS_FAMILY}-{style_file}")
    set_name(nm, 10, "OpenMono Nerd with the CJK gaps filled by Maple Mono NF CN (fused, OFL-1.1).")
    if fusion_url:
        set_name(nm, 11, fusion_url)
    set_name(nm, 16, FAMILY)
    set_name(nm, 17, style_name)
    # head.fontRevision is a 16.16 fixed number: use the first two version components
    base["head"].fontRevision = float(".".join(version.split(".")[:2]))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    base.save(out_path)
    base.close()
    donor.close()
    return {
        "style": style_file, "dy": dy, "added_codepoints": len(gap), "added_glyphs": len(copied),
        "total_glyphs": len(order), "pathops_fallbacks": [f"U+{c:04X}" for c in fallbacks],
        "seconds": round(time.time() - t0, 1),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-dir", required=True, help="folder with OpenMonoNerd-*.ttf")
    ap.add_argument("--donor-dir", required=True, help="folder with MapleMonoNormal-NF-CN-*.ttf (or MapleMono-NF-CN-*)")
    ap.add_argument("--donor-prefix", default="MapleMonoNormal-NF-CN", help="donor file prefix")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--version", default="1.000", help="fused font version, e.g. 1.1001.79")
    ap.add_argument("--fusion-copyright", default="", help="extra copyright line for the fusion author")
    ap.add_argument("--fusion-url", default="", help="project URL written to name ID 11")
    a = ap.parse_args()
    base_dir, donor_dir, out_dir = map(pathlib.Path, (a.base_dir, a.donor_dir, a.out_dir))
    for base_style, donor_style, style_name in STYLES:
        bp = base_dir / f"OpenMonoNerd-{base_style}.ttf"
        dp = donor_dir / f"{a.donor_prefix}-{donor_style}.ttf"
        op = out_dir / f"{PS_FAMILY}-{base_style}.ttf"
        for p in (bp, dp):
            if not p.exists():
                sys.exit(f"missing input: {p}")
        print(build_style(bp, dp, op, base_style, style_name, a.version, a.fusion_copyright, a.fusion_url),
              flush=True)


if __name__ == "__main__":
    main()
