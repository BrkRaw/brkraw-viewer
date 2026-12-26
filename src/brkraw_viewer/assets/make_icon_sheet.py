"""Write a contact sheet PNG of all vector icons at 16 and 32 px (dev script, nothing is committed).

Run: python -m brkraw_viewer.assets.make_icon_sheet [OUT.png]
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional, Sequence

from brkraw_viewer.ui.icons import contact_sheet


def main(argv: Optional[Sequence[str]] = None) -> Path:
    args = list(sys.argv[1:] if argv is None else argv)
    out = Path(args[0]) if args else Path("icon-sheet.png")
    contact_sheet().convert("RGB").save(out)
    print(out.resolve())
    return out


if __name__ == "__main__":
    main()
