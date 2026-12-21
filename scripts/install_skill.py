#!/usr/bin/env python3
"""Safe cross-platform Skill installer for video-retention-playbook.

Copies the exact 22-file INSTALL_SKILL_FILES runtime whitelist via a staging
directory, enforces bidirectional ancestor/descendant overlap protection,
protects symlinks/Windows Junctions, and supports atomic rollback on failure.
"""

from __future__ import annotations

import argparse
import os
import secrets
import shutil
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _media_utils import INSTALL_SKILL_FILES, configure_stdio

SKILL_NAME = "video-retention-playbook"
POSIX_EXEC_FILES = {"install.sh", "check-env"}


def is_reparse_or_symlink(path: Path) -> bool:
    """Detect POSIX symlinks and Windows symlinks/Junctions (Python 3.9+ safe)."""
    if os.path.islink(path):
        return True
    try:
        st = os.lstat(path)
    except OSError:
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    return bool(attrs & reparse_flag)


def _is_same_or_inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def check_bidirectional_overlap(src_root: Path, target_dir: Path) -> Optional[str]:
    """Refuse if target equals src, is inside src, or is an ancestor of src."""
    src_real = src_root.resolve()
    dst_abs = Path(os.path.abspath(str(target_dir)))
    dst_parent_real = dst_abs.parent.resolve()
    dst_via_parent = dst_parent_real / dst_abs.name

    candidates = [dst_abs, dst_via_parent]
    if os.path.lexists(dst_abs) and not is_reparse_or_symlink(dst_abs):
        candidates.append(dst_abs.resolve())

    for cand in candidates:
        if cand == src_real:
            return f"Refusing install: target equals source directory ({src_real})"
        if _is_same_or_inside(cand, src_real):
            return f"Refusing install: target ({cand}) is inside source directory ({src_real})"
        if _is_same_or_inside(src_real, cand):
            return f"Refusing install: target ({cand}) is an ancestor of source directory ({src_real})"
    return None


def _remove_path_safe(path: Path) -> None:
    """Remove a staging or backup path without ever traversing into symlinks/junctions."""
    if not os.path.lexists(path):
        return
    if is_reparse_or_symlink(path):
        try:
            os.unlink(path)
        except OSError:
            os.rmdir(path)
    elif path.is_dir():
        shutil.rmtree(path)
    else:
        os.unlink(path)


def install_skill(
    src_root: Path,
    target_dir: Path,
    force: bool = False,
    _swap_fn: Callable[[Path, Path], None] = os.replace,
    _restore_fn: Callable[[Path, Path], None] = os.replace,
) -> int:
    """Install the 22 runtime Skill files into target_dir.

    Exit codes:
      0 - Installed successfully
      1 - Target exists without --force, or swap/rollback failed
      2 - Invalid source or bidirectional path overlap refused
    """
    overlap_err = check_bidirectional_overlap(src_root, target_dir)
    if overlap_err:
        print(overlap_err, file=sys.stderr)
        return 2

    # Verify all 22 whitelist files exist in source before creating anything
    missing = [rel for rel in INSTALL_SKILL_FILES if not (src_root / rel).is_file()]
    if missing:
        print(f"Source directory is missing required files: {', '.join(missing)}", file=sys.stderr)
        return 2

    target_abs = Path(os.path.abspath(str(target_dir)))
    parent_dir = target_abs.parent
    parent_dir.mkdir(parents=True, exist_ok=True)

    exists_before = os.path.lexists(target_abs)
    if exists_before and not force:
        print(
            f"Target already exists: {target_abs}. Re-run with --force to replace it.",
            file=sys.stderr,
        )
        return 1

    rand_tag = secrets.token_hex(4)
    staging_dir = parent_dir / f".staging-{os.getpid()}-{rand_tag}"
    backup_path: Optional[Path] = None

    try:
        staging_dir.mkdir(parents=False, exist_ok=False)
        for rel in INSTALL_SKILL_FILES:
            src_file = src_root / rel
            dst_file = staging_dir / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_file, dst_file)
            if os.name == "posix":
                os.chmod(dst_file, 0o755 if rel in POSIX_EXEC_FILES else 0o644)

        # Verify staging completeness
        for rel in INSTALL_SKILL_FILES:
            if not (staging_dir / rel).is_file():
                raise OSError(f"Staging verification failed: missing {rel}")

        if exists_before:
            ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            backup_path = parent_dir / f"{target_abs.name}.bak-{ts}-{secrets.token_hex(3)}"
            os.replace(target_abs, backup_path)

        try:
            _swap_fn(staging_dir, target_abs)
        except Exception as swap_exc:
            print(f"Failed to move staging directory into target: {swap_exc}", file=sys.stderr)
            if backup_path is not None and os.path.lexists(backup_path):
                try:
                    _restore_fn(backup_path, target_abs)
                    print(f"Restored original target from backup: {target_abs}", file=sys.stderr)
                except Exception as restore_exc:
                    print(
                        f"Failed to restore backup ({restore_exc}). BACKUP_PRESERVED_AT={backup_path}",
                        file=sys.stderr,
                    )
            try:
                _remove_path_safe(staging_dir)
            except Exception as clean_exc:
                print(f"Warning: failed to remove staging directory {staging_dir}: {clean_exc}", file=sys.stderr)
            return 1

        if backup_path is not None:
            try:
                _remove_path_safe(backup_path)
            except Exception as clean_exc:
                print(f"Warning: failed to remove temporary backup {backup_path}: {clean_exc}", file=sys.stderr)

        print(f"Installed {len(INSTALL_SKILL_FILES)} files to: {target_abs}")
        return 0
    except Exception as exc:
        print(f"Installation error: {exc}", file=sys.stderr)
        try:
            _remove_path_safe(staging_dir)
        except Exception:
            pass
        return 1


def resolve_target_path(agent: str, custom_target: Optional[str]) -> Path:
    if custom_target:
        return Path(custom_target).expanduser()
    home = Path.home()
    mapping = {
        "codex": home / ".codex" / "skills" / SKILL_NAME,
        "claude": home / ".claude" / "skills" / SKILL_NAME,
        "agents": home / ".agents" / "skills" / SKILL_NAME,
    }
    return mapping[agent]


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(
        description="Install video-retention-playbook (22 runtime files) to an AI agent skills directory."
    )
    parser.add_argument(
        "--agent",
        choices=("codex", "claude", "agents"),
        default="agents",
        help="Target agent preset directory (default: agents -> ~/.agents/skills/video-retention-playbook)",
    )
    parser.add_argument(
        "--target",
        default=None,
        help="Explicit destination directory (overrides --agent)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Replace an existing target safely using backup-and-swap",
    )
    args = parser.parse_args(argv)
    target = resolve_target_path(args.agent, args.target)
    return install_skill(REPO_ROOT, target, force=args.force)


if __name__ == "__main__":
    raise SystemExit(main())
