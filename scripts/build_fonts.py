"""Build the self-hosted Noto fonts (run once; outputs are committed).

    python scripts/build_fonts.py <dir with Noto TTFs>

Inputs (from github.com/notofonts, OFL): NotoSans-{Regular,Bold}.ttf, NotoSansDevanagari-{Regular,Medium,SemiBold,Bold}.ttf,
NotoSansBengali-{Regular,Medium,SemiBold,Bold}.ttf.
Outputs:
  balseva/static/fonts/noto-{deva,beng}-{400,500,600,700}.woff2  web, subset to the script (Latin comes from Inter)
  balseva/fonts/BalSeva{Deva,Beng}-{Regular,Bold}.ttf            PDFs: Noto Sans Latin + the script merged into one
                                                                 font, so mixed English/Hindi lines need no fallback
"""
import sys
from pathlib import Path

from fontTools import subset
from fontTools.merge import Merger
from fontTools.ttLib import TTFont

SRC = Path(sys.argv[1])
ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "balseva" / "static" / "fonts"
PDF = ROOT / "balseva" / "fonts"
COMMON = "U+0020-007E,U+00A0,U+00B7,U+2013-2014,U+2018-201D,U+2022,U+2026,U+20B9,U+200B-200D,U+25CC"
RANGES = {"deva": "U+0900-097F,U+1CD0-1CFF,U+A8E0-A8FF," + COMMON, "beng": "U+0980-09FF,U+0964-0965," + COMMON}
NAMES = {"deva": "NotoSansDevanagari", "beng": "NotoSansBengali"}
WEIGHTS = {400: "Regular", 500: "Medium", 600: "SemiBold", 700: "Bold"}
LATIN = "U+0020-007E,U+00A0-00FF,U+2013-2014,U+2018-201D,U+2022,U+2026,U+20B9,U+2192,U+2212"


def run_subset(src, out, unicodes, flavor=None):
    opts = subset.Options()
    opts.layout_features = ["*"]
    opts.name_IDs = ["*"]
    opts.notdef_outline = True
    opts.glyph_names = False
    opts.hinting = False
    opts.flavor = flavor
    font = subset.load_font(str(src), opts)
    s = subset.Subsetter(opts)
    s.populate(unicodes=subset.parse_unicodes(unicodes))
    s.subset(font)
    subset.save_font(font, str(out), opts)


def main():
    WEB.mkdir(parents=True, exist_ok=True)
    PDF.mkdir(parents=True, exist_ok=True)
    tmp = ROOT / "instance" / "fontbuild"
    tmp.mkdir(parents=True, exist_ok=True)
    for key, name in NAMES.items():
        for w, style in WEIGHTS.items():
            out = WEB / f"noto-{key}-{w}.woff2"
            # the web subset keeps only the script itself; Inter supplies Latin, digits and punctuation
            run_subset(SRC / f"{name}-{style}.ttf", out, RANGES[key].split(",U+0020")[0] + ",U+200C-200D,U+25CC,U+0964-0965",
                       flavor="woff2")
            print(out.name, out.stat().st_size // 1024, "KB")
        for style in ("Regular", "Bold"):
            lat, scr = tmp / f"lat-{style}.ttf", tmp / f"{key}-{style}.ttf"
            run_subset(SRC / f"NotoSans-{style}.ttf", lat, LATIN)
            run_subset(SRC / f"{name}-{style}.ttf", scr, RANGES[key].replace(COMMON, "U+0964-0965,U+200C-200D,U+25CC"))
            merged = Merger().merge([str(lat), str(scr)])
            fam = f"BalSeva{key.title()}"
            for rec in merged["name"].names:
                if rec.nameID in (1, 16):
                    rec.string = fam
                elif rec.nameID in (4,):
                    rec.string = f"{fam} {style}"
                elif rec.nameID == 6:
                    rec.string = f"{fam}-{style}"
            out = PDF / f"{fam}-{style}.ttf"
            merged.save(str(out))
            print(out.name, out.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
