#!/usr/bin/env python3
"""Patch a LibOrbisPkg checkout so PkgTool.Core can build a PS4 *theme* package.

Usage: patch_liborbispkg.py <LibOrbisPkg checkout>

Why each patch is needed (all verified by reading the LibOrbisPkg source):
  1. Gp4Validator.checkPkgVolumeType only accepts pkg_ps4_app / ac_data / ac_nodata and
     reports every other volume type as FATAL, although PkgBuilder itself already maps
     pkg_ps4_theme / pkg_ps4_sf_theme to content type AC. We allow the theme types.
  2. PkgBuilder writes iro_tag = IROTag.None in the PKG header. Enums.cs defines
     IROTag.SS_THEME = 2 ("System Software theme"), which is what a system theme uses,
     so for pkg_ps4_theme we write SS_THEME.
  3. The projects target netcoreapp3.0 (long out of support); retarget to net8.0.
"""
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])


def patch(rel, pattern, repl):
    path = root / rel
    text = path.read_text(encoding="utf-8-sig")
    new, n = re.subn(pattern, repl, text, flags=re.S)
    if n != 1:
        raise SystemExit(f"patch failed for {rel}: {n} matches for {pattern!r}")
    path.write_text(new, encoding="utf-8")
    print(f"patched {rel}")


patch(
    "LibOrbisPkg/GP4/Gp4Validator.cs",
    r"(case VolumeType\.pkg_ps4_ac_nodata:\s*break;)(\s*default:\s*return ValidateResult\.Fatal)",
    r"\1\n        case VolumeType.pkg_ps4_theme:\n        case VolumeType.pkg_ps4_sf_theme:\n          break;\2",
)
patch(
    "LibOrbisPkg/PKG/PkgBuilder.cs",
    r"iro_tag = IROTag\.None,",
    "iro_tag = project.VolumeType == GP4.VolumeType.pkg_ps4_theme ? IROTag.SS_THEME : IROTag.None,",
)

for proj in ("PkgTool.Core/PkgTool.Core.csproj", "LibOrbisPkg.Core/LibOrbisPkg.Core.csproj"):
    path = root / proj
    text = path.read_text(encoding="utf-8-sig")
    new = re.sub(r"netcoreapp3\.[01]", "net8.0", text)
    if new == text:
        raise SystemExit(f"no target framework found to retarget in {proj}")
    path.write_text(new, encoding="utf-8")
    print(f"retargeted {proj} to net8.0")
