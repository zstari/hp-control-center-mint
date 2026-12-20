"""Shared scoped-PAM logic for HP Control Center Mint.

This mirrors the proven Howdy GUI Mint migration: a package-global Howdy
line in a canonical /etc/pam.d/common-* file is detected and, only on an explicit save,
migrated to the selected scoped targets.  Writes are prepared first,
backed up, atomic, verified by re-reading, and rolled back on failure.
"""

import glob
import json
import math
import os
import re


PAM_TARGETS = {
    "login": ("Bejelentkezés (LightDM)", ["/etc/pam.d/lightdm"]),
    "lock": (
        "Záróképernyő feloldása (Cinnamon)",
        # Real Mint 27 evidence: /etc/pam.d/cinnamon exists and
        # cinnamon-screensaver does not.  The latter is only an optional
        # fallback for systems that provide it.
        ["/etc/pam.d/cinnamon", "/etc/pam.d/cinnamon-screensaver"],
    ),
    "sudo": ("Terminál rendszergazda (sudo)", ["/etc/pam.d/sudo"]),
}
# Interoperability: HP Control Center Mint and Howdy GUI Mint deliberately
# use the same marker for scoped biometric lines, so either program can see,
# replace or remove the other's scoped lines instead of duplicating them.
# The legacy HP marker is also recognised and migrated away on save.
PAM_MARKER = "# HOWDY-GUI-MINT"
PAM_LEGACY_MARKERS = ("# HP-CONTROL-MINT-BIO",)
PAM_MANAGED_MARKERS = (PAM_MARKER,) + PAM_LEGACY_MARKERS
PAM_BACKUP_SUFFIX = ".bak-hp-control-mint"
# Debian/Ubuntu Howdy packages commonly enable face authentication through
# pam-auth-update, which writes a Howdy line into common-auth.  That makes
# it active for every PAM service including common-auth (login, lock screen,
# sudo, polkit, ...), regardless of this app's scoped target checkboxes.
# Only Debian's canonical common PAM files are active global config.
# Never glob common-*: that also matches backups such as
# common-auth.bak-howdy-gui-mint (which intentionally still contains the
# removed global line), dpkg leftovers and temp files, causing a false
# "global Howdy still active" state after a successful migration.
PAM_GLOBAL_BASENAMES = (
    "common-auth",
    "common-account",
    "common-password",
    "common-session",
    "common-session-noninteractive",
)
PAM_GLOBAL_FILES = ["/etc/pam.d/" + name for name in PAM_GLOBAL_BASENAMES]
HOWDY_MODULE_CANDIDATES = [
    "/usr/lib/security/howdy/pam_howdy.so",
    "/lib/security/howdy/pam_howdy.so",
    "/usr/lib/x86_64-linux-gnu/security/howdy/pam_howdy.so",
]

# pkexec can legitimately wait while the user reads/types a password.  These
# are generous upper bounds, not expected durations.
COMMAND_TIMEOUT = 180
PKEXEC_TIMEOUT = 300
FINGERPRINT_ENROLL_TIMEOUT = 180


def is_ir_camera_name(name):
    """True for IR/infrared camera names, without substring false hits.

    A plain ``"ir" in name.lower()`` also matches e.g. "Mirror Camera";
    require a standalone IR token or the word infrared.
    """
    low = (name or "").lower()
    return "infrared" in low or re.search(r"(?<![a-z])ir(?![a-z])", low) is not None


def detect_ir_camera():
    for path in sorted(glob.glob("/sys/class/video4linux/video*/name")):
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                name = fh.read().strip()
            if is_ir_camera_name(name):
                dev = "/dev/" + os.path.basename(os.path.dirname(path))
                return dev, name
        except OSError:
            pass
    return None, None


def detect_tpm():
    return os.path.exists("/dev/tpmrm0") or os.path.exists("/dev/tpm0")


def _has_managed_marker(line):
    return any(marker in line for marker in PAM_MANAGED_MARKERS)


def is_managed_pam_line(line):
    """True only for an *active* PAM line carrying a managed marker.

    A commented-out managed line or an unrelated comment that merely
    mentions the marker must not count as active biometric auth.
    """
    parsed = pam_line_parts(line)
    return (
        _has_managed_marker(line)
        and parsed is not None
        and parsed[0] in ("auth", "account", "password", "session")
    )


def pam_target_files(value):
    """Return the file list for one PAM target.

    PAM_TARGETS values are ``(label, [path, ...])`` tuples.  Treating such
    a tuple itself as the file list iterates the label and then the list,
    which made ``os.path.isfile(list)`` raise TypeError on Save in the
    sibling Howdy GUI.  Accept both the exact PAM_TARGETS tuple form and a
    plain list of paths (as used for the root patch payload), and reject
    anything else loudly instead of guessing.
    """
    if (
        isinstance(value, tuple)
        and len(value) == 2
        and isinstance(value[0], str)
        and isinstance(value[1], (list, tuple))
    ):
        value = value[1]
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        raise TypeError(f"Invalid PAM target file list: {value!r}")
    files = list(value)
    if not all(isinstance(path, str) for path in files):
        raise TypeError(f"PAM target paths must be strings: {files!r}")
    return files


def normalize_pam_targets(targets=None):
    """Return ``{key: [path, ...]}`` from PAM_TARGETS or a plain mapping."""
    source = PAM_TARGETS if targets is None else targets
    return {key: pam_target_files(value) for key, value in source.items()}


def missing_selected_pam_files(selected, targets=None, isfile=os.path.isfile):
    """Paths of selected targets with no existing candidate file.

    A multi-candidate target (lock: cinnamon + optional
    cinnamon-screensaver) is satisfiable by any existing candidate, so it
    only reports missing when none of its files exists.
    """
    missing = []
    for key, files in normalize_pam_targets(targets).items():
        if selected.get(key) and not any(isfile(path) for path in files):
            missing.extend(files)
    return missing


def pam_has_own_line(files):
    """Return True for scoped lines managed by HP/Howdy GUI Mint."""
    for path in pam_target_files(files):
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                if any(is_managed_pam_line(line) for line in fh):
                    return True
        except OSError:
            pass
    return False


def pam_line_parts(line):
    """Parse an active PAM line, including bracketed control values.

    Returns (type, module, args) or None for comments/blank/invalid lines.
    Example: auth [success=2 default=ignore] /path/pam_howdy.so
    """
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    # Remove a trailing comment only when it is separated from arguments;
    # module paths themselves do not contain '#'.
    stripped = re.split(r"\s+#", stripped, maxsplit=1)[0]
    parts = stripped.split()
    if len(parts) < 3:
        return None
    pam_type = parts[0].lstrip("-")
    index = 1
    if parts[index].startswith("["):
        while index < len(parts) and not parts[index].endswith("]"):
            index += 1
        index += 1
    else:
        index += 1
    if index >= len(parts):
        return None
    return pam_type, parts[index], parts[index + 1:]


def pam_line_module(line):
    parsed = pam_line_parts(line)
    return parsed[1] if parsed else None


def pam_line_module_basename(line):
    module = pam_line_module(line)
    return os.path.basename(module) if module else None


def is_howdy_pam_line(line):
    parsed = pam_line_parts(line)
    if not parsed or parsed[0] != "auth":
        return False
    module = parsed[1]
    args = parsed[2]
    if os.path.basename(module) == "pam_howdy.so":
        return True
    # Older Howdy packages used pam_python.so with Howdy's pam.py.
    return (
        os.path.basename(module) == "pam_python.so"
        and any(arg.endswith("/howdy/pam.py") or arg == "howdy/pam.py" for arg in args)
    )


def pam_has_manual_module(files, module_name):
    wanted = os.path.basename(module_name)
    for path in pam_target_files(files):
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if _has_managed_marker(line):
                        continue
                    if wanted == "pam_howdy.so" and is_howdy_pam_line(line):
                        return True
                    if pam_line_module_basename(line) == wanted:
                        return True
        except OSError:
            pass
    return False


def is_canonical_global_pam_path(path):
    """True only for Debian's canonical active common PAM filenames."""
    return os.path.basename(str(path)) in PAM_GLOBAL_BASENAMES


def canonical_global_pam_files(directory="/etc/pam.d"):
    """Canonical global PAM paths under ``directory`` (never backups)."""
    return [os.path.join(directory, name) for name in PAM_GLOBAL_BASENAMES]


def _canonical_global_paths(paths):
    """Filter/dedupe caller-supplied paths to canonical global PAM files."""
    result = []
    for path in paths or []:
        path = str(path)
        if is_canonical_global_pam_path(path) and path not in result:
            result.append(path)
    return result


def detect_global_howdy_pam(paths=None):
    """Return {path: [active Howdy lines]} for canonical common PAM files.

    Backup/temp/package-suffix files (e.g.
    ``common-auth.bak-howdy-gui-mint``) are ignored even when a caller
    passes them explicitly.
    """
    if paths is None:
        paths = canonical_global_pam_files()
    else:
        paths = _canonical_global_paths(paths)
    found = {}
    for path in paths:
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                lines = [line.strip() for line in fh if is_howdy_pam_line(line)]
        except OSError:
            continue
        if lines:
            found[path] = lines
    return found


def preferred_howdy_module(global_howdy=None):
    """Use the package's real module path when it can be determined."""
    for lines in (global_howdy or {}).values():
        for line in lines:
            module = pam_line_module(line)
            if module and os.path.basename(module) == "pam_howdy.so" and "/" in module:
                return module
    for candidate in HOWDY_MODULE_CANDIDATES:
        if os.path.exists(candidate):
            return candidate
    return HOWDY_MODULE_CANDIDATES[0]


def build_pam_patch_script(selected, add_lines, targets=None, global_files=None):
    """Build the root-side PAM patcher.

    The generated program is deliberately self-contained because it is run
    through pkexec.  It validates every selected target before writing,
    prepares all new contents first, writes atomically, verifies by
    re-reading, and rolls back in-memory originals on failure.  It prints
    one JSON object describing exactly what happened.
    """
    payload = {
        # Normalise so the root payload always carries plain path lists,
        # never the (label, [paths]) tuples used for the UI checkboxes.
        "targets": normalize_pam_targets(targets),
        "selected": selected,
        "add_lines": add_lines,
        "marker": PAM_MARKER,
        "managed_markers": list(PAM_MANAGED_MARKERS),
        "backup_suffix": PAM_BACKUP_SUFFIX,
        # None means the canonical Debian common PAM files.  Caller-
        # supplied backup/temp paths are filtered out here and again in
        # the root script (defence in depth).
        "global_files": (
            list(PAM_GLOBAL_FILES)
            if global_files is None
            else _canonical_global_paths(global_files)
        ),
        "global_basenames": list(PAM_GLOBAL_BASENAMES),
    }
    return f"""
import json, os, re, shutil, stat, sys, tempfile

payload = {payload!r}
targets = payload["targets"]
selected = payload["selected"]
add_lines = payload["add_lines"]
marker = payload["marker"]
managed_markers = payload.get("managed_markers") or [marker]
backup_suffix = payload["backup_suffix"]
# Only canonical active Debian common PAM files may be treated as global
# config.  Basename filtering here means a backup such as
# common-auth.bak-howdy-gui-mint can never be checked, migrated or
# reported as still-active global Howdy, even if it reaches the payload.
_global_basenames = set(payload.get("global_basenames") or [])
global_files = []
for _path in payload.get("global_files") or []:
    _path = str(_path)
    if os.path.basename(_path) in _global_basenames and _path not in global_files:
        global_files.append(_path)
result = {{"changed": [], "unchanged": [], "missing_selected": [],
           "missing_unselected": [], "manual_active": [],
           "manual_remaining": [], "backups_created": [],
           "backups_existing": [], "global_checked": [],
           "global_changed": [], "global_removed": False,
           "global_removed_lines": [], "scoped_active": [],
           "scoped_inactive": []}}

def emit(code):
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    raise SystemExit(code)

if any(selected.get(k) for k in targets) and not add_lines:
    result["error"] = "Nincs elérhető biometrikus PAM-modul"
    emit(2)

# Validate selected targets before touching anything.  A missing selected
# file (for example cinnamon-screensaver) must never be reported as success
# and must not leave the other targets half-updated.
for key, files in targets.items():
    existing = [path for path in files if os.path.isfile(path)]
    missing = [path for path in files if not os.path.isfile(path)]
    if selected.get(key) and not existing:
        # A multi-candidate target (lock: cinnamon + optional
        # cinnamon-screensaver) is satisfiable by any existing candidate.
        result["missing_selected"].extend(missing)
    elif missing:
        result["missing_unselected"].extend(missing)
if result["missing_selected"]:
    result["error"] = "A kiválasztott PAM-fájl nem létezik"
    emit(2)

def pam_parts(line):
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    stripped = re.split(r"\\s+#", stripped, maxsplit=1)[0]
    parts = stripped.split()
    if len(parts) < 3:
        return None
    pam_type = parts[0].lstrip("-")
    index = 1
    if parts[index].startswith("["):
        while index < len(parts) and not parts[index].endswith("]"):
            index += 1
        index += 1
    else:
        index += 1
    if index >= len(parts):
        return None
    return pam_type, parts[index], parts[index + 1:]

def module_of(line):
    parsed = pam_parts(line)
    return os.path.basename(parsed[1]) if parsed and parsed[0] == "auth" else None

def is_managed_line(line):
    # Active managed PAM line, or a commented-out managed auth line.
    # Unrelated comments mentioning the marker are preserved.
    if not any(m in line for m in managed_markers):
        return False
    parsed = pam_parts(line)
    if parsed is not None:
        return parsed[0] in ("auth", "account", "password", "session")
    stripped = line.strip()
    if not stripped.startswith("#"):
        return False
    parsed = pam_parts(stripped.lstrip("#").strip())
    return parsed is not None and parsed[0] in (
        "auth", "account", "password", "session"
    )

def is_howdy_line(line):
    parsed = pam_parts(line)
    if not parsed or parsed[0] != "auth":
        return False
    module, args = parsed[1], parsed[2]
    if os.path.basename(module) == "pam_howdy.so":
        return True
    return (os.path.basename(module) == "pam_python.so" and
            any(arg.endswith("/howdy/pam.py") or arg == "howdy/pam.py"
                for arg in args))

def insertion_index(lines):
    # Prefer immediately before the common-auth include, so earlier
    # requisite/required guards (pam_nologin, pam_succeed_if root check
    # in lightdm) still run before a sufficient biometric success can
    # skip the rest of the auth stack.
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("@include common-auth"):
            return i
        parts = stripped.split()
        if len(parts) >= 3 and parts[0].lstrip("-") == "auth" and parts[1] == "include" and parts[2] == "common-auth":
            return i
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("auth") and not stripped.startswith("#"):
            return i
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith(("account", "password", "session")):
            return i
    return len(lines)

prepared = []  # (path, write_path, original_text, new_text, mode, uid, gid)

# Migrate away from package-global Howdy in canonical common PAM
# files.  Only active
# Howdy auth lines are removed; comments and every unrelated/manual line
# (including pam_unix password fallback) are preserved exactly.
for path in global_files:
    if not os.path.isfile(path):
        continue
    result["global_checked"].append(path)
    with open(path, encoding="utf-8", errors="surrogateescape") as fh:
        original = fh.read()
    lines = original.splitlines(keepends=True)
    removed = [line.strip() for line in lines if is_howdy_line(line)]
    kept = [line for line in lines if not is_howdy_line(line)]
    if removed:
        result["global_removed_lines"].extend(
            path + ": " + line for line in removed
        )
    new_text = "".join(kept)
    if new_text and not new_text.endswith("\\n"):
        new_text += "\\n"
    st = os.stat(path)
    prepared.append((path, os.path.realpath(path), original, new_text,
                     stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid))

for key, files in targets.items():
    for path in files:
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8", errors="surrogateescape") as fh:
            original = fh.read()
        lines = original.splitlines(keepends=True)
        manual_modules = {{
            ("pam_howdy.so" if is_howdy_line(line) else module_of(line))
            for line in lines
            if not is_managed_line(line) and module_of(line)
        }}
        kept = [line for line in lines if not is_managed_line(line)]
        if selected.get(key):
            to_insert = []
            for line in add_lines:
                module = module_of(line)
                if module in manual_modules:
                    result["manual_active"].append(path + " (" + str(module) + ")")
                else:
                    to_insert.append(line + "\\n")
            idx = insertion_index(kept)
            for line in reversed(to_insert):
                kept.insert(idx, line)
        else:
            for module in sorted(m for m in manual_modules
                                 if m in ("pam_howdy.so", "pam_fprintd.so")):
                result["manual_remaining"].append(path + " (" + module + ")")
        new_text = "".join(kept)
        if new_text and not new_text.endswith("\\n"):
            new_text += "\\n"
        st = os.stat(path)
        prepared.append((path, os.path.realpath(path), original, new_text,
                         stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid))

def atomic_write(path, text, mode, uid, gid):
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".hp-control-mint-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        try:
            os.chown(tmp, uid, gid)
        except PermissionError:
            pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise

written = []
try:
    for path, write_path, original, new_text, mode, uid, gid in prepared:
        if original == new_text:
            continue
        backup = path + backup_suffix
        if os.path.lexists(backup) and not os.path.isfile(backup):
            raise RuntimeError(
                "A biztonsági mentés útvonala nem fájl, ezért semmi nem "
                "módosult: " + backup
            )
    for path, write_path, original, new_text, mode, uid, gid in prepared:
        if original == new_text:
            result["unchanged"].append(path)
            continue
        backup = path + backup_suffix
        if os.path.exists(backup):
            # Keep the earliest pre-change backup; repeated saves must not
            # overwrite it with an already-modified PAM file.
            result["backups_existing"].append(backup)
        else:
            shutil.copy2(path, backup)
            result["backups_created"].append(backup)
        atomic_write(write_path, new_text, mode, uid, gid)
        written.append((path, write_path, original, mode, uid, gid))
        result["changed"].append(path)
        if path in global_files:
            result["global_changed"].append(path)

    # Verify global migration first: no active Howdy line may remain in
    # any checked canonical common PAM file.
    for path in global_files:
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8", errors="surrogateescape") as fh:
            text = fh.read()
        if any(is_howdy_line(line) for line in text.splitlines()):
            raise RuntimeError("Global Howdy PAM line still present in " + path)

    # Verify the exact requested state by re-reading every target.
    for key, files in targets.items():
        key_active = False
        for path in files:
            if not os.path.isfile(path):
                continue
            with open(path, encoding="utf-8", errors="surrogateescape") as fh:
                text = fh.read()
            own_lines = [line.strip() for line in text.splitlines()
                         if is_managed_line(line) and pam_parts(line) is not None]
            manual_biometric = any(
                not is_managed_line(line) and (
                    is_howdy_line(line) or module_of(line) == "pam_fprintd.so"
                )
                for line in text.splitlines()
            )
            if own_lines or manual_biometric:
                key_active = True
            if selected.get(key):
                for wanted in add_lines:
                    module = module_of(wanted)
                    manual = any(
                        not is_managed_line(line) and (
                            is_howdy_line(line) if module == "pam_howdy.so"
                            else module_of(line) == module
                        )
                        for line in text.splitlines()
                    )
                    if not manual and own_lines.count(wanted.strip()) != 1:
                        raise RuntimeError("Verification failed for " + path)
            elif own_lines:
                raise RuntimeError("Own PAM line still present in " + path)
        if key_active:
            result["scoped_active"].append(key)
        else:
            result["scoped_inactive"].append(key)
    result["global_removed"] = bool(result["global_removed_lines"])
except BaseException as exc:
    result["global_removed"] = False
    result["scoped_active"] = []
    result["scoped_inactive"] = []
    rollback_errors = []
    for path, write_path, original, mode, uid, gid in reversed(written):
        try:
            atomic_write(write_path, original, mode, uid, gid)
        except BaseException as rollback_exc:
            rollback_errors.append(path + ": " + str(rollback_exc))
    result["error"] = str(exc)
    if rollback_errors:
        result["rollback_errors"] = rollback_errors
    emit(1)

emit(0)
"""


# Same supported range as Howdy GUI Mint, so the two programs can never
# write a value the other one rejects as out of range.
CERTAINTY_MIN = 2.0
CERTAINTY_MAX = 6.0


def validate_certainty(certainty):
    """Return certainty as float, rejecting non-finite/out-of-range values.

    Writing e.g. ``certainty = nan`` would corrupt the Howdy config, so
    this is checked here and again in the root-side script.
    """
    value = float(certainty)
    if not math.isfinite(value):
        raise ValueError(f"Érvénytelen certainty érték: {certainty!r}")
    if not CERTAINTY_MIN <= value <= CERTAINTY_MAX:
        raise ValueError(
            f"A certainty {CERTAINTY_MIN} és {CERTAINTY_MAX} között lehet: {value}"
        )
    return value


def build_certainty_patch_script(certainty, config_path="/etc/howdy/config.ini"):
    payload = {
        "certainty": validate_certainty(certainty),
        "config_path": config_path,
        "certainty_min": CERTAINTY_MIN,
        "certainty_max": CERTAINTY_MAX,
    }
    return f"""
import json, os, re, stat, sys, tempfile

payload = {payload!r}
cfg = payload["config_path"]
wanted = payload["certainty"]
result = {{"config": cfg, "certainty": wanted, "changed": False}}

def emit(code):
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    raise SystemExit(code)

if not (payload["certainty_min"] <= wanted <= payload["certainty_max"]):
    result["error"] = "Érvénytelen certainty érték"
    emit(2)

if not os.path.isfile(cfg):
    result["error"] = "A Howdy konfigurációs fájlja nem létezik"
    emit(2)

with open(cfg, encoding="utf-8", errors="surrogateescape") as fh:
    original = fh.read()
def patched_text(text):
    # Section-aware, mirroring Howdy GUI Mint: only a certainty key
    # under [core] counts; a same-named key elsewhere is untouched, a
    # "[core] # comment" header is recognised, duplicates collapse.
    replacement = "certainty = {{:.1f}}".format(wanted)
    lines = text.splitlines(keepends=True)
    section = None
    core_header_index = None
    out = []
    replaced = False
    for line in lines:
        stripped = line.strip()
        header = re.match(r"\\[\\s*([^\\]]+?)\\s*\\]", stripped)
        if header and not stripped.startswith(("#", ";")):
            section = header.group(1).strip().lower()
            if section == "core" and core_header_index is None:
                core_header_index = len(out)
            out.append(line)
            continue
        if section == "core" and re.match(r"certainty\\s*=", stripped):
            if not replaced:
                out.append(replacement + "\\n")
                replaced = True
            continue
        out.append(line)
    if replaced:
        return "".join(out)
    if core_header_index is not None:
        out.insert(core_header_index + 1, replacement + "\\n")
        return "".join(out)
    return text.rstrip() + "\\n\\n[core]\\n" + replacement + "\\n"

def core_certainty(text):
    section = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        header = re.match(r"\\[\\s*([^\\]]+?)\\s*\\]", line)
        if header:
            section = header.group(1).strip().lower()
            continue
        if section == "core":
            match = re.match(r"certainty\\s*=\\s*([0-9]+(?:\\.[0-9]+)?)", line)
            if match:
                return float(match.group(1))
    return None

new_text = patched_text(original)

st = os.stat(cfg)
write_path = os.path.realpath(cfg)

def atomic_write(text):
    directory = os.path.dirname(write_path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".hp-control-mint-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, stat.S_IMODE(st.st_mode))
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except PermissionError:
            pass
        os.replace(tmp, write_path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise

if new_text != original:
    try:
        atomic_write(new_text)
    except BaseException as exc:
        result["error"] = str(exc)
        emit(1)
    result["changed"] = True

with open(cfg, encoding="utf-8", errors="surrogateescape") as fh:
    check = fh.read()
verified = core_certainty(check)
if verified is None or abs(verified - wanted) > 0.0001:
    # Never leave a half-verified config behind: restore the original.
    if result["changed"]:
        try:
            atomic_write(original)
            result["changed"] = False
            result["rolled_back"] = True
        except BaseException as exc:
            result["rollback_error"] = str(exc)
    result["error"] = "A certainty visszaellenőrzése sikertelen"
    emit(1)
emit(0)
"""


def parse_json_result(stdout):
    for line in reversed((stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                pass
    return None
