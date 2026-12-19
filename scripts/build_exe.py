"""Make JARVIS.exe on this PC, from scripts/launcher/JARVIS.cs.

    python scripts/build_exe.py            make it (nothing to do when it's up to date)
    python scripts/build_exe.py --force    make it again

It uses the C# compiler that is part of Windows (.NET Framework 4), so nothing is downloaded, and because the file is
made here and not downloaded, Windows doesn't warn about it. install.py runs this; JARVIS works without it too.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "scripts" / "launcher" / "JARVIS.cs"
ICON = ROOT / "scripts" / "launcher" / "jarvis.ico"
EXE = ROOT / "JARVIS.exe"
MARK = ROOT / "data" / "jarvis-exe.txt"          # what the one that's there was made from


def compiler() -> Optional[Path]:
    windows = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    for folder in ("Framework64", "Framework"):
        found = windows / "Microsoft.NET" / folder / "v4.0.30319" / "csc.exe"
        if found.exists():
            return found
    return None


def version() -> str:
    text = (ROOT / "backend" / "__init__.py").read_text(encoding="utf-8")
    found = re.search(r'__version__ = "(\d+\.\d+\.\d+)', text)
    return found.group(1) if found else "0.0.0"


def made_from() -> str:
    digest = hashlib.sha256(version().encode() + str(ROOT).encode("utf-8"))
    for path in (SOURCE, ICON):
        if path.exists():
            digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:16]


def extra_source() -> str:
    """Its version, and where this JARVIS is, so a copy of the .exe somewhere else still finds it."""
    root = str(ROOT).replace('"', '""')
    return ("using System.Reflection;\n"
            '[assembly: AssemblyTitle("JARVIS")]\n[assembly: AssemblyProduct("JARVIS")]\n'
            f'[assembly: AssemblyVersion("{version()}.0")]\n[assembly: AssemblyFileVersion("{version()}.0")]\n'
            f'static class BuiltFor {{ public const string Root = @"{root}"; }}\n')


def build(force: bool = False, exe: Optional[Path] = None) -> str:
    """Returns what happened, in words. Raises RuntimeError when it couldn't be made."""
    target = exe or EXE
    if os.name != "nt":
        return "JARVIS.exe is for Windows only"
    wanted = made_from()
    if not force and exe is None and target.exists() and MARK.exists() and MARK.read_text(encoding="utf-8").strip() == wanted:
        return "JARVIS.exe is up to date"
    csc = compiler()
    if csc is None:
        raise RuntimeError("this Windows doesn't have the .NET Framework 4 compiler")
    with tempfile.TemporaryDirectory() as folder:
        extra, fresh = Path(folder) / "BuiltFor.cs", Path(folder) / "JARVIS.exe"
        extra.write_text(extra_source(), encoding="utf-8-sig")
        command = [str(csc), "/nologo", "/target:winexe", "/optimize+", "/platform:anycpu", f"/out:{fresh}",
                   "/r:System.dll", "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll"]
        if ICON.exists():
            command.append(f"/win32icon:{ICON}")
        done = subprocess.run(command + [str(SOURCE), str(extra)], capture_output=True, text=True, errors="replace",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if done.returncode != 0 or not fresh.exists():
            raise RuntimeError((done.stdout or done.stderr).strip()[:600] or "the compiler failed")
        if target.exists():
            old = target.with_suffix(".old.exe")
            try:
                if old.exists():
                    old.unlink()
                target.replace(old)                        # a running .exe can be renamed, not replaced
            except OSError as exc:
                raise RuntimeError(f"the JARVIS.exe that's there is in use ({exc})")
        target.write_bytes(fresh.read_bytes())
    try:
        target.with_suffix(".old.exe").unlink()
    except OSError:
        pass
    if exe is None:
        MARK.parent.mkdir(parents=True, exist_ok=True)
        MARK.write_text(wanted, encoding="utf-8")
    return f"Made {target.name} {version()}"


if __name__ == "__main__":
    try:
        print(f"  {build(force='--force' in sys.argv)}")
    except RuntimeError as problem:
        print(f"  ! JARVIS.exe couldn't be made: {problem}")
        sys.exit(1)
