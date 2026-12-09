"""Is this file safe to open? (2.0 security: suspicious file detection)

Everything here only looks; nothing is opened, run, moved or deleted:

- **Windows Defender** scans the one file (MpCmdRun, scan only: `-DisableRemediation`, so it
  reports instead of acting -- Defender's own real-time protection still does its job as usual).
- **Its name**: a hidden right-to-left character, or a program dressed as a document
  ("invoice.pdf.exe", "photo.jpg      .scr").
- **Where it came from**: Windows notes the website a download came from (the file's
  Zone.Identifier); that site gets the same look-alike check as the pages the owner visits.
- **Programs**: their digital signature -- who signed it, or that nobody did, or that it was
  changed after signing.
- **Office files** that can run macros, **shortcuts** from the internet, and **zip files** with a
  program inside or a password on them (scanners can't look inside those).

The verdict is "danger", "caution" or "fine", with the reasons in plain words. A check that
can't run says so; it never counts as a pass.
"""
from __future__ import annotations

import json
import os
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

PROGRAMS = {".exe", ".msi", ".msix", ".msixbundle", ".appx", ".appinstaller", ".bat", ".cmd", ".com", ".scr",
            ".pif", ".cpl", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".jar",
            ".reg", ".dll", ".sys", ".inf", ".application", ".gadget", ".msp", ".scf"}
SHORTCUTS = {".lnk", ".url"}
DISK_IMAGES = {".iso", ".img", ".vhd", ".vhdx"}
MACRO_TYPES = {".docm", ".dotm", ".xlsm", ".xltm", ".xlam", ".pptm", ".potm", ".ppam", ".ppsm", ".sldm"}
OFFICE_ZIP = {".docx", ".xlsx", ".pptx", ".dotx", ".xltx", ".potx", ".ppsx"}
OFFICE_OLD = {".doc", ".xls", ".ppt", ".dot", ".xlt", ".pot"}
ARCHIVES = {".zip", ".7z", ".rar", ".cab", ".tar", ".gz", ".tgz"}
LOOKS_LIKE = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".jpg", ".jpeg", ".png",
              ".gif", ".mp3", ".mp4", ".mov", ".avi", ".zip", ".csv", ".rtf", ".odt", ".html", ".htm"}
RTLO = "\u202e"
DEFENDER = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Windows Defender" / "MpCmdRun.exe"
ZONES = {0: "this PC", 1: "your local network", 2: "a trusted site", 3: "the internet", 4: "a blocked site"}
SCAN_TIMEOUT = 120


def kind_of(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in PROGRAMS:
        return "program"
    if ext in SHORTCUTS:
        return "shortcut"
    if ext in DISK_IMAGES:
        return "disk image"
    if ext in MACRO_TYPES or ext in OFFICE_ZIP or ext in OFFICE_OLD:
        return "office"
    if ext in ARCHIVES:
        return "archive"
    return "file"


def worth_checking(path: Path) -> bool:
    """Kinds that can run something when opened: what the download watch checks by itself."""
    return kind_of(path) in ("program", "shortcut", "disk image", "archive") or path.suffix.lower() in MACRO_TYPES \
        or path.suffix.lower() in OFFICE_OLD or path.suffix.lower() in OFFICE_ZIP or RTLO in path.name


def _signal(level: str, says: str) -> Dict[str, str]:
    return {"level": level, "says": says}


# ----------------------------------------------------------------------
def name_tricks(name: str) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    if RTLO in name:
        out.append(_signal("danger", "its name has a hidden character that makes it show a fake file type"))
    stem, ext = os.path.splitext(name.replace(RTLO, ""))
    ext = ext.lower()
    inner = os.path.splitext(stem.rstrip(" ._"))[1].lower()
    if ext in PROGRAMS and inner in LOOKS_LIKE:
        out.append(_signal("danger", f"it's a program ({ext}) pretending to be a {inner} file"))
    elif ext in PROGRAMS and re.search(r"\s{4,}$", stem):
        out.append(_signal("danger", "its name is padded with spaces to hide that it's a program"))
    return out


def origin(path: Path) -> Dict[str, Any]:
    """What Windows noted about where the file came from (Mark of the Web), if anything."""
    try:
        text = Path(str(path) + ":Zone.Identifier").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    found: Dict[str, Any] = {}
    for line in text.splitlines():
        key, _, value = line.partition("=")
        key = key.strip().lower()
        if key == "zoneid":
            try:
                found["zone"] = int(value.strip())
            except ValueError:
                pass
        elif key in ("hosturl", "referrerurl"):
            found[key] = value.strip()[:500]
    return found


def _from_where(path: Path) -> List[Dict[str, str]]:
    from .site_check import check as site_check

    noted = origin(path)
    out: List[Dict[str, str]] = []
    if not noted:
        return out
    url = noted.get("referrerurl") or noted.get("hosturl") or ""
    if url.startswith(("http://", "https://")):
        verdict = site_check(url)
        if verdict.get("level") == "danger":
            out.append(_signal("danger", f"it came from {verdict.get('host') or 'a site'}, which looks fake: "
                                         + "; ".join(verdict.get("reasons") or [])[:200]))
        else:
            out.append(_signal("info", f"downloaded from {verdict.get('host') or url[:80]}"))
    elif noted.get("zone") is not None:
        out.append(_signal("info", f"it came from {ZONES.get(noted['zone'], 'somewhere else')}"))
    return out


def from_internet(path: Path) -> bool:
    return int(origin(path).get("zone") or 0) >= 3


def _signature(path: Path) -> Optional[Dict[str, str]]:
    from ..core import proc

    script = ("$s = Get-AuthenticodeSignature -LiteralPath $env:JARVIS_CHECK_FILE; "
              "[pscustomobject]@{status=[string]$s.Status; "
              "signer=[string]($s.SignerCertificate.Subject)} | ConvertTo-Json -Compress")
    try:
        done = proc.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                        capture_output=True, text=True, timeout=30,
                        env={**os.environ, "JARVIS_CHECK_FILE": str(path)})
    except Exception:
        return None
    try:
        data = json.loads((done.stdout or "").strip() or "{}")
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("status") else None


def signer_name(subject: str) -> str:
    match = re.search(r"(?:^|,\s*)CN=(\"[^\"]+\"|[^,]+)", subject or "")
    return match.group(1).strip('"').strip() if match else ""


def _signature_signals(path: Path, internet: bool) -> List[Dict[str, str]]:
    found = _signature(path)
    if found is None:
        return [_signal("info", "its signature couldn't be read")]
    status = found.get("status", "")
    who = signer_name(found.get("signer", ""))
    if status == "Valid":
        return [_signal("info", f"signed by {who}" if who else "properly signed")]
    if status == "HashMismatch":
        return [_signal("danger", "its signature is broken: it was changed after it was signed")]
    if status in ("NotTrusted", "UnknownError") and who:
        return [_signal("caution", f"signed by {who}, but Windows doesn't trust that signature")]
    if status == "NotSigned":
        return [_signal("caution" if internet else "info", "nobody signed it, so its maker can't be checked")]
    return [_signal("caution", f"its signature can't be checked ({status})")]


def _office_signals(path: Path, internet: bool) -> List[Dict[str, str]]:
    ext = path.suffix.lower()
    level = "caution" if internet else "info"
    if ext in MACRO_TYPES:
        return [_signal(level, "it's an Office file that can run macros: don't click “Enable content” "
                               "unless you trust who sent it")]
    if ext in OFFICE_ZIP:
        try:
            with zipfile.ZipFile(path) as box:
                if any(n.lower().endswith("vbaproject.bin") for n in box.namelist()):
                    return [_signal(level, "it holds macros even though its type says it shouldn't")]
        except (zipfile.BadZipFile, OSError):
            return [_signal("caution", "it isn't really the Office file its name says")]
        return []
    if ext in OFFICE_OLD:
        try:
            with open(path, "rb") as handle:
                head = handle.read(4 * 1024 * 1024)
        except OSError:
            return []
        if b"_VBA_PROJECT" in head or "_VBA_PROJECT".encode("utf-16-le") in head:
            return [_signal(level, "it's an older Office file with macros in it")]
    return []


def _archive_signals(path: Path) -> List[Dict[str, str]]:
    if path.suffix.lower() != ".zip":
        return []
    try:
        with zipfile.ZipFile(path) as box:
            infos = box.infolist()[:5000]
    except (zipfile.BadZipFile, OSError):
        return [_signal("caution", "it isn't a working zip file")]
    out: List[Dict[str, str]] = []
    if any(i.flag_bits & 0x1 for i in infos):
        out.append(_signal("caution", "it's password-protected, so virus scanners can't look inside"))
    inside = [Path(i.filename).name for i in infos
              if Path(i.filename).suffix.lower() in PROGRAMS | SHORTCUTS and not i.is_dir()]
    if inside:
        shown = ", ".join(inside[:3]) + (f" and {len(inside) - 3} more" if len(inside) > 3 else "")
        out.append(_signal("info", f"it has programs inside ({shown})"))
    for i in infos:
        tricks = name_tricks(Path(i.filename).name)
        if tricks:
            out.append(_signal("danger", f"inside, {Path(i.filename).name}: {tricks[0]['says']}"))
            break
    return out


def defender_scan(path: Path) -> Dict[str, Any]:
    """Scan one file with Windows Defender, reporting only (it changes nothing)."""
    from ..core import proc

    if not DEFENDER.is_file():
        return {"ran": False, "why": "Windows Defender's scanner isn't on this PC"}
    try:
        done = proc.run([str(DEFENDER), "-Scan", "-ScanType", "3", "-File", str(path), "-DisableRemediation"],
                        capture_output=True, text=True, timeout=SCAN_TIMEOUT)
    except Exception as exc:
        return {"ran": False, "why": f"Windows Defender couldn't scan it ({type(exc).__name__})"}
    output = (done.stdout or "") + (done.stderr or "")
    threats = re.findall(r"Threat\s*:\s*(.+)", output)
    if done.returncode == 2 or threats or re.search(r"found [1-9]\d* threats?", output):
        return {"ran": True, "threats": [t.strip() for t in threats] or ["a threat"]}
    if done.returncode == 0:
        return {"ran": True, "threats": []}
    return {"ran": False, "why": "Windows Defender couldn't scan it" + (
        " (another antivirus may be in charge)" if done.returncode not in (0, 2) else "")}


def check(path: Any, scan: bool = True) -> Dict[str, Any]:
    """Everything above for one file. Never opens or runs it."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"There's no file at {path}.")
    kind = kind_of(path)
    internet = from_internet(path)
    signals: List[Dict[str, str]] = []
    signals += name_tricks(path.name)
    signals += _from_where(path)
    scanned: Dict[str, Any] = {"ran": False, "why": "not asked to"}
    if scan:
        scanned = defender_scan(path)
        if scanned.get("threats"):
            signals.insert(0, _signal("danger", "Windows Defender found " + ", ".join(scanned["threats"][:3])))
        elif scanned.get("ran"):
            signals.append(_signal("info", "Windows Defender found nothing"))
        else:
            signals.append(_signal("info", scanned.get("why") or "Windows Defender couldn't scan it"))
    if kind == "program" and path.suffix.lower() in {".exe", ".msi", ".dll", ".sys", ".msix", ".appx", ".ps1",
                                                     ".cab", ".scr", ".com", ".cpl"}:
        signals += _signature_signals(path, internet)
    elif kind == "program":
        signals.append(_signal("caution" if internet else "info", "it's a script: it runs as soon as it's opened"))
    if kind == "shortcut" and internet:
        signals.append(_signal("caution", "it's a shortcut from the internet: it can start any program"))
    if kind == "disk image" and internet:
        signals.append(_signal("caution", "it's a disk image from the internet: what's inside isn't marked as "
                                          "downloaded, so Windows won't warn about it"))
    if kind == "office":
        signals += _office_signals(path, internet)
    if kind == "archive":
        signals += _archive_signals(path)
    levels = {s["level"] for s in signals}
    verdict = "danger" if "danger" in levels else "caution" if "caution" in levels else "fine"
    return {"path": str(path), "name": path.name, "size": path.stat().st_size, "kind": kind,
            "internet": internet, "verdict": verdict, "signals": signals, "scanned": scanned}


def said(result: Dict[str, Any]) -> str:
    """The verdict in one or two sentences."""
    name = result.get("name") or "That file"
    reasons = [s["says"] for s in result.get("signals") or [] if s["level"] == result.get("verdict")]
    notes = [s["says"] for s in result.get("signals") or [] if s["level"] == "info"]
    if result.get("verdict") == "danger":
        text = f"⛔ Don't open “{name}”: {'; '.join(reasons)}."
    elif result.get("verdict") == "caution":
        text = f"⚠️ Careful with “{name}”: {'; '.join(reasons)}. Open it only if you trust where it came from."
    else:
        text = f"✅ “{name}” looks fine."
    if notes:
        text += " (" + "; ".join(notes) + ".)"
    return text
