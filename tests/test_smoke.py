#!/usr/bin/env python3
"""Offline cross-platform smoke & contract test suite for video-retention-playbook.

Supports --context {auto,repo,release,installed} without touching any parent Git repo.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from _media_utils import (
    EXPECTED_REPO_FILES,
    INSTALL_SKILL_FILES,
    VisualStreamAggregator,
    analyze_frame_arrays,
    classify_duration_tier,
    configure_stdio,
    resolve_media_pair,
    resolve_tier_info,
)
import install_skill as install_mod

IGNORE_DIRS = {".git", ".venv", "__pycache__", "local-out"}
IGNORE_FILES = {".DS_Store", "Thumbs.db"}
CRLF_ASCII_FILES = {"install.ps1", "install.bat", "check-env.ps1"}
EXEC_SH_FILES = {"install.sh", "check-env"}
FORBIDDEN_APIS = ("os.uname", "fcntl", "pwd", "resource", "shell=True")


def detect_context(root: Path, requested: str) -> str:
    if requested != "auto":
        return requested
    if (root / ".git").exists():
        return "repo"
    if (root / ".github" / "workflows" / "ci.yml").exists():
        return "release"
    return "installed"


def enumerate_tree_files(root: Path) -> List[str]:
    found: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS]
        for fn in filenames:
            if fn in IGNORE_FILES or fn.endswith(".pyc"):
                continue
            rel = Path(dirpath, fn).relative_to(root).as_posix()
            found.append(rel)
    return sorted(found)


def parse_simple_yaml_frontmatter(md_text: str) -> Dict[str, str]:
    lines = md_text.splitlines()
    assert lines and lines[0].strip() == "---", "SKILL.md missing opening YAML frontmatter ---"
    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    assert end_idx is not None, "SKILL.md missing closing YAML frontmatter ---"

    fm: Dict[str, str] = {}
    i = 1
    while i < end_idx:
        ln = lines[i]
        if not ln.strip() or ln.strip().startswith("#"):
            i += 1
            continue
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", ln)
        assert m, f"Invalid YAML frontmatter line: {ln!r}"
        key, val = m.group(1), m.group(2).strip()
        assert key not in fm, f"Duplicate YAML frontmatter key: {key!r}"
        if val in (">", ">-", "|", "|-"):
            block: List[str] = []
            i += 1
            while i < end_idx and (lines[i].startswith("  ") or not lines[i].strip()):
                block.append(lines[i].strip())
                i += 1
            fm[key] = " ".join(x for x in block if x).strip()
        else:
            if val.startswith('"'):
                try:
                    parsed_str = json.loads(val)
                except json.JSONDecodeError as exc:
                    raise AssertionError(f"Invalid double-quoted YAML value for {key}: {val!r}") from exc
                assert isinstance(parsed_str, str), f"Expected string YAML value for {key}: {val!r}"
                fm[key] = parsed_str
            elif val.startswith("'"):
                assert len(val) >= 2 and val.endswith("'"), f"Unclosed single quote in YAML value for {key}: {val!r}"
                inner = val[1:-1]
                assert "'" not in inner.replace("''", ""), f"Unescaped inner single quote in {key}: {val!r}"
                fm[key] = inner.replace("''", "'")
            else:
                fm[key] = val
            i += 1
    return fm


def slugify_heading(text: str) -> str:
    s = text.strip().lower()
    s = re.sub(r"[`*_~]", "", s)
    s = re.sub(r"[^\w\s\-\u4e00-\u9fff]", "", s)
    s = re.sub(r"\s+", "-", s)
    return s


def extract_md_anchors(md_text: str) -> set[str]:
    anchors = set()
    for ln in md_text.splitlines():
        m = re.match(r"^#{1,6}\s+(.+)$", ln.strip())
        if m:
            anchors.add(slugify_heading(m.group(1)))
    return anchors


def run_cli(script_rel: str, args: Sequence[str], cwd: Optional[Path] = None) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, str(REPO_ROOT / script_rel), *args]
    return subprocess.run(
        cmd,
        cwd=str(cwd or REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def group1_static_and_structure(context: str) -> None:
    expected = EXPECTED_REPO_FILES if context in ("repo", "release") else INSTALL_SKILL_FILES
    actual = enumerate_tree_files(REPO_ROOT)
    assert set(actual) == set(expected), (
        f"[{context}] File set mismatch.\nExtra: {sorted(set(actual) - set(expected))}\n"
        f"Missing: {sorted(set(expected) - set(actual))}"
    )

    # Line endings, pure ASCII for .ps1/.bat, shebang, and POSIX permissions
    for rel in expected:
        p = REPO_ROOT / rel
        raw = p.read_bytes()
        if rel in CRLF_ASCII_FILES:
            raw.decode("ascii")
            assert b"\r\n" in raw, f"{rel} must use CRLF"
            assert b"\n" not in raw.replace(b"\r\n", b""), f"{rel} has bare LF"
        else:
            assert b"\r" not in raw, f"{rel} must use LF only"
        if rel in EXEC_SH_FILES:
            assert raw.startswith(b"#!/usr/bin/env bash\n"), f"{rel} missing exact #!/usr/bin/env bash LF shebang"
        if os.name == "posix":
            mode = stat.S_IMODE(os.lstat(p).st_mode)
            want_mode = 0o755 if rel in EXEC_SH_FILES else 0o644
            assert mode == want_mode, f"{rel} mode {oct(mode)} != {oct(want_mode)}"
            if rel in EXEC_SH_FILES:
                assert os.access(p, os.X_OK), f"{rel} is not executable"

    if context == "repo":
        res_ls = subprocess.run(
            ["git", "ls-files", "-s"],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            check=True,
        )
        git_modes: Dict[str, str] = {}
        for ln in res_ls.stdout.splitlines():
            if not ln.strip():
                continue
            meta, path = ln.split("\t", 1)
            git_modes[path] = meta.split()[0]
        assert set(git_modes.keys()) == set(EXPECTED_REPO_FILES), "git ls-files mismatch"
        for rel, gmode in git_modes.items():
            want = "100755" if rel in EXEC_SH_FILES else "100644"
            assert gmode == want, f"git index mode for {rel}: {gmode} != {want}"

        res_eol = subprocess.run(
            ["git", "ls-files", "--eol"],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            check=True,
        )
        for ln in res_eol.stdout.splitlines():
            if not ln.strip():
                continue
            meta, path = ln.split("\t", 1)
            assert "i/lf" in meta, f"Expected i/lf in Git index for {path}, got {meta}"
            if path in CRLF_ASCII_FILES:
                assert "w/crlf" in meta, f"Expected w/crlf for {path}, got {meta}"
                assert "attr/" in meta and "eol=crlf" in meta, f"Expected attr eol=crlf for {path}, got {meta}"
            else:
                assert "w/lf" in meta, f"Expected w/lf for {path}, got {meta}"
                assert "attr/" in meta and "eol=lf" in meta, f"Expected attr eol=lf for {path}, got {meta}"

    # Self-check strict YAML parser rejects escaped-backslash + unescaped inner quote (F-073)
    try:
        parse_simple_yaml_frontmatter('---\nname: "a\\\\"b"\n---\n')
        raise AssertionError("YAML parser failed to reject unescaped quote after escaped backslash")
    except AssertionError as exc:
        assert "Invalid double-quoted YAML value" in str(exc)

    # SKILL.md validation & anti-animation-coupling guard
    skill_path = REPO_ROOT / "SKILL.md"
    skill_bytes = skill_path.read_bytes()
    assert len(skill_bytes) < 4096, f"SKILL.md too large: {len(skill_bytes)} bytes"
    skill_text = skill_bytes.decode("utf-8")
    fm = parse_simple_yaml_frontmatter(skill_text)
    assert fm.get("name") == "video-retention-playbook"
    assert len(fm.get("description", "").strip()) >= 20
    for mode_tok in ("Mode A", "Mode B", "Mode C", "Mode D"):
        assert mode_tok in skill_text, f"SKILL.md missing {mode_tok}"
    for anim_tool in ("Veo", "Remotion", "Blender", "Papercraft", "Midjourney", "Runway"):
        assert anim_tool.lower() not in skill_text.lower(), f"SKILL.md must not couple to {anim_tool}"

    # Verify README.md & GETTING_STARTED.md CLI flags match actual scripts
    for doc_name in ("README.md", "GETTING_STARTED.md"):
        doc_txt = (REPO_ROOT / doc_name).read_text(encoding="utf-8")
        assert "--out-json" not in doc_txt, f"{doc_name} contains invalid --out-json flag"
        assert "--target codex" not in doc_txt and "--target claude" not in doc_txt and "--target agents" not in doc_txt, (
            f"{doc_name} uses --target instead of --agent for preset"
        )

    # Markdown relative links & #anchors
    md_files = [REPO_ROOT / rel for rel in expected if rel.endswith(".md")]
    for md_file in md_files:
        txt = md_file.read_text(encoding="utf-8")
        for m in re.finditer(r"\[[^\]]+\]\(([^)]+)\)", txt):
            target = m.group(1).strip()
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            assert ".." not in Path(target.split("#", 1)[0]).parts, f"Link escapes root in {md_file}: {target}"
            path_part, _, anchor_part = target.partition("#")
            dest = (md_file.parent / path_part).resolve() if path_part else md_file.resolve()
            assert dest.exists(), f"Broken link in {md_file}: {target}"
            try:
                dest.relative_to(REPO_ROOT.resolve())
            except ValueError as exc:
                raise AssertionError(f"Link outside repo root in {md_file}: {target}") from exc
            if anchor_part:
                anchors = extract_md_anchors(dest.read_text(encoding="utf-8"))
                assert slugify_heading(anchor_part) in anchors, (
                    f"Broken anchor #{anchor_part} in {md_file} -> {dest.name}"
                )

    # Static Python compatibility audit
    for rel in expected:
        if not rel.endswith(".py") or rel == "tests/test_smoke.py":
            continue
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        for bad in FORBIDDEN_APIS:
            assert bad not in src, f"Forbidden API {bad!r} found in {rel}"
        tree = ast.parse(src, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in ("read_text", "write_text"):
                    kw_names = {kw.arg for kw in node.keywords}
                    assert "encoding" in kw_names, f"{rel}:{node.lineno} missing explicit encoding="


def group2_cli_help_and_outlier(tmp_root: Path) -> None:
    # 5 CLI --help checks
    for script in (
        "scripts/check_env.py",
        "scripts/install_skill.py",
        "scripts/outlier_scan.py",
        "scripts/dissect_video.py",
        "scripts/pacing_qc_gate.py",
    ):
        res = run_cli(script, ["--help"])
        assert res.returncode == 0, f"{script} --help failed: {res.stderr}"

    space_dir = tmp_root / "测试 目录 Space"
    space_dir.mkdir(parents=True, exist_ok=True)

    # Identical dataset in UTF-8 CSV, UTF-8 BOM CSV, JSON, JSONL
    rows = [
        {"video_id": "v1", "title": "Hit", "views": 10000, "duration": "PT2M", "published_at": "2026-12-01T00:00:00Z", "channel_id": "ch1"},
        {"video_id": "v2", "title": "Base1", "views": 1000, "duration": "110", "published_at": "2026-12-03T00:00:00Z", "channel_id": "ch1"},
        {"video_id": "v3", "title": "Base2", "views": 1000, "duration": "1:45", "published_at": "2026-12-04T00:00:00Z", "channel_id": "ch1"},
        {"video_id": "v4", "title": "Flop", "views": 500, "duration": "100", "published_at": "2026-12-05T00:00:00Z", "channel_id": "ch1"},
        {"video_id": "v5", "title": "ImmatureFlop", "views": 100, "duration": "100", "published_at": "2026-12-20T12:00:00Z", "channel_id": "ch1"},
        {"video_id": "v6", "title": "OtherTierFlop", "views": 200, "duration": "20", "published_at": "2026-12-05T00:00:00Z", "channel_id": "ch1"},
        {"video_id": "v7", "title": "NoDur", "views": 1000, "duration": "", "published_at": "2026-12-05T00:00:00Z", "channel_id": "ch1"},
        {"video_id": "v8", "title": "Mid", "views": 1000, "duration": "105", "published_at": "2026-12-06T00:00:00Z", "channel_id": "ch1"},
    ]
    csv_header = "video_id,title,views,duration,published_at,channel_id\n"
    csv_body = "\n".join(
        f"{r['video_id']},{r['title']},{r['views']},{r['duration']},{r['published_at']},{r['channel_id']}"
        for r in rows
    ) + "\n"
    p_csv = space_dir / "ch.csv"
    p_bom = space_dir / "ch_bom.csv"
    p_json = space_dir / "ch.json"
    p_json_bom = space_dir / "ch_bom.json"
    p_jsonl = space_dir / "ch.jsonl"
    p_jsonl_bom = space_dir / "ch_bom.jsonl"
    p_csv.write_text(csv_header + csv_body, encoding="utf-8")
    p_bom.write_text(csv_header + csv_body, encoding="utf-8-sig")
    p_json.write_text(json.dumps(rows), encoding="utf-8")
    p_json_bom.write_text(json.dumps(rows), encoding="utf-8-sig")
    p_jsonl.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    p_jsonl_bom.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8-sig")

    outputs = []
    for fp in (p_csv, p_bom, p_json, p_json_bom, p_jsonl, p_jsonl_bom):
        r = run_cli("scripts/outlier_scan.py", [str(fp), "--as-of", "2026-12-21T00:00:00Z"])
        assert r.returncode == 0, r.stderr
        outputs.append(json.loads(r.stdout))
    for o in outputs[1:]:
        assert o == outputs[0], "CSV/BOM/JSON/JSONL outputs diverged"

    o0 = outputs[0]
    assert o0["status"] == "OK"
    assert o0["methodology_note"] == "observational_same_channel_comparison_not_causal_proof"
    # v5 is IMMATURE (<48h), v6 is sprint (cross-tier), v7 is unknown duration -> only v1 vs v4 pairs!
    assert len(o0["pairs"]) == 1
    assert o0["pairs"][0]["high"]["video_id"] == "v1"
    assert o0["pairs"][0]["low"]["video_id"] == "v4"

    # N=2 -> INSUFFICIENT_SAMPLE
    p_n2 = space_dir / "n2.json"
    p_n2.write_text(json.dumps(rows[:2]), encoding="utf-8")
    r_n2 = json.loads(run_cli("scripts/outlier_scan.py", [str(p_n2)]).stdout)
    assert r_n2["status"] == "INSUFFICIENT_SAMPLE"
    assert r_n2["top_outliers"] == [] and r_n2["pairs"] == []
    assert r_n2["pairing_note"] == "no_qualified_pair"

    # [0,0,0] -> ALL_ZERO_VIEWS
    p_z0 = space_dir / "z0.json"
    p_z0.write_text(
        json.dumps([{"video_id": f"z{i}", "views": 0, "duration": 60} for i in range(3)]),
        encoding="utf-8",
    )
    r_z0 = json.loads(run_cli("scripts/outlier_scan.py", [str(p_z0)]).stdout)
    assert r_z0["status"] == "ALL_ZERO_VIEWS"
    assert all(rec["outlier_ratio"] is None for rec in r_z0["records"])

    # [0,0,100] -> ZERO_MEDIAN_MEAN_FALLBACK + SMALL_SAMPLE_WARNING
    p_z100 = space_dir / "z100.json"
    p_z100.write_text(
        json.dumps(
            [
                {"video_id": "a", "views": 0, "duration": 60, "published_at": "2026-12-01"},
                {"video_id": "b", "views": 0, "duration": 60, "published_at": "2026-12-02"},
                {"video_id": "c", "views": 100, "duration": 60, "published_at": "2026-12-03"},
            ]
        ),
        encoding="utf-8",
    )
    r_z100 = json.loads(run_cli("scripts/outlier_scan.py", [str(p_z100), "--as-of", "2026-12-20"]).stdout)
    assert r_z100["status"] == "ZERO_MEDIAN_MEAN_FALLBACK"
    assert abs(r_z100["baseline_denominator"] - (100.0 / 3.0)) < 1e-4
    assert "SMALL_SAMPLE_WARNING" in r_z100["warnings"]

    # Multi-channel guard without --channel -> exit 2
    p_mc = space_dir / "mc.json"
    p_mc.write_text(
        json.dumps(
            [
                {"video_id": "a", "views": 100, "channel_id": "c1"},
                {"video_id": "b", "views": 200, "channel_id": "c2"},
            ]
        ),
        encoding="utf-8",
    )
    assert run_cli("scripts/outlier_scan.py", [str(p_mc)]).returncode == 2

    # Missing observation timestamp -> UNKNOWN excluded from flop pool by default; included with --allow-unknown-maturity
    r_unk = json.loads(run_cli("scripts/outlier_scan.py", [str(p_json)]).stdout)
    assert r_unk["pairs"] == [] and r_unk["pairing_note"] == "no_qualified_pair"
    r_unk_ok = json.loads(
        run_cli("scripts/outlier_scan.py", [str(p_json), "--allow-unknown-maturity"]).stdout
    )
    assert len(r_unk_ok["pairs"]) >= 1
    assert r_unk_ok["pairs"][0].get("exploratory_unverified_maturity") is True


def _make_video_from_frames(
    ffmpeg_bin: str,
    out_mp4: Path,
    frames_uint8: Sequence[np.ndarray],
    fps: int = 10,
    with_audio: bool = True,
    audio_delay_s: float = 0.0,
    audio_amp: float = 0.25,
) -> None:
    h, w, _ = frames_uint8[0].shape
    dur_s = len(frames_uint8) / float(fps)
    raw_path = out_mp4.with_suffix(".rgb")
    with open(raw_path, "wb") as f:
        for fr in frames_uint8:
            f.write(fr.tobytes())
    try:
        cmd = [
            ffmpeg_bin,
            "-y",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{w}x{h}",
            "-r",
            str(fps),
            "-i",
            str(raw_path),
        ]
        if with_audio:
            delay_ms = int(round(audio_delay_s * 1000))
            afilter = f"volume={audio_amp}"
            if delay_ms > 0:
                afilter = f"adelay={delay_ms}|{delay_ms},{afilter}"
            cmd.extend(
                [
                    "-f",
                    "lavfi",
                    "-t",
                    f"{dur_s:.3f}",
                    "-i",
                    "sine=frequency=440:sample_rate=48000",
                    "-af",
                    afilter,
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                ]
            )
        cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-crf", "0", "-pix_fmt", "yuv420p", "-shortest", str(out_mp4)])
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    finally:
        if raw_path.exists():
            raw_path.unlink()


def _solid_frame(val: int, w: int = 180, h: int = 320) -> np.ndarray:
    return np.full((h, w, 3), val, dtype=np.uint8)


def _write_mock_ffmpeg(mock_dir: Path, real_ffmpeg: str, mode: str) -> Path:
    py_script = mock_dir / f"mock_ffmpeg_{mode}.py"
    code = f"""import os, sys, time, subprocess
REAL = {real_ffmpeg!r}
MODE = {mode!r}
args = sys.argv[1:]
if "-version" in args:
    sys.exit(subprocess.call([REAL] + args))
if MODE == "hang":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    pidf = os.path.join(os.path.dirname(__file__), "hang_child.pid")
    with open(pidf, "w", encoding="utf-8") as f:
        f.write(str(child.pid))
    sys.exit(0)  # Wrapper exits immediately on BOTH POSIX & Windows while descendant holds pipes!
if MODE == "nonzero":
    sys.stderr.write("simulated decode error\\n")
    sys.exit(1)
if MODE == "partial":
    sys.stdout.buffer.write(b"\\x00" * 100)
    sys.stdout.buffer.flush()
    sys.exit(0)
if MODE == "tail_fallback":
    if "-ss" in args:
        ss = float(args[args.index("-ss") + 1])
        if abs(ss - 9.95) < 1e-3:
            sys.exit(0)  # 0 frames at 9.95s -> triggers single -0.1s fallback to 9.85s
    sys.exit(subprocess.call([REAL] + args))
if MODE == "tail_double_zero":
    if "-ss" in args:
        ss = float(args[args.index("-ss") + 1])
        if ss >= 9.80:
            sys.exit(0)  # 0 frames both at 9.95s and 9.85s
    sys.exit(subprocess.call([REAL] + args))
if MODE == "zero_at_0s":
    if "-ss" in args:
        ss = float(args[args.index("-ss") + 1])
        if ss <= 0.001:
            logf = os.path.join(os.path.dirname(__file__), "zero_calls.log")
            with open(logf, "a", encoding="utf-8") as f:
                f.write(f"{{ss}}\\n")
            sys.exit(0)
    elif "-f" in args and "rawvideo" in args:
        sys.stdout.buffer.write(b"\\x00" * (180 * 320 * 3))
        sys.stdout.buffer.flush()
        sys.exit(0)
    sys.exit(subprocess.call([REAL] + args))
sys.exit(subprocess.call([REAL] + args))
"""
    py_script.write_text(code, encoding="utf-8")
    if sys.platform == "win32":
        wrapper = mock_dir / f"mock_ffmpeg_{mode}.bat"
        with open(wrapper, "w", encoding="utf-8", newline="\r\n") as wf:
            wf.write(f'@echo off\nchcp 65001 >nul\n"{sys.executable}" "{py_script}" %*\n')
    else:
        wrapper = mock_dir / f"mock_ffmpeg_{mode}.sh"
        wrapper.write_text(f'#!/usr/bin/env bash\nexec "{sys.executable}" "{py_script}" "$@"\n', encoding="utf-8")
        os.chmod(wrapper, 0o755)
    return wrapper


def group3_media_algorithms_and_qc(tmp_root: Path) -> None:
    ffmpeg_bin, ffprobe_bin = resolve_media_pair()

    # Duration tier boundaries
    for bad in (-1.0, 0.0, float("nan"), float("inf")):
        try:
            classify_duration_tier(bad)
            raise AssertionError(f"Expected error for {bad}")
        except ValueError:
            pass
    assert classify_duration_tier(0.2) == "sprint"
    assert classify_duration_tier(34.99) == "sprint"
    assert classify_duration_tier(35.0) == "compact"
    assert classify_duration_tier(74.99) == "compact"
    assert classify_duration_tier(75.0) == "breathing"
    assert classify_duration_tier(180.0) == "breathing"
    assert classify_duration_tier(180.01) == "chapter_wave"

    t_over1 = resolve_tier_info(20.0, "chapter_wave")
    assert t_over1 == {"actual_duration_s": 20.0, "auto_tier": "sprint", "effective_tier": "chapter_wave", "tier_overridden": True}
    t_over2 = resolve_tier_info(185.0, "sprint")
    assert t_over2 == {"actual_duration_s": 185.0, "auto_tier": "chapter_wave", "effective_tier": "sprint", "tier_overridden": True}

    # Deterministic 15-frame visual event sequences (1)-(4)
    def _run_seq(vals: Sequence[int]) -> Dict[str, Any]:
        frames = [_solid_frame(v, 180, 320) for v in vals]
        return analyze_frame_arrays(iter(frames), duration_s=len(vals) * 0.1)

    # (1) 0.1s & 0.4s suppressed (<0.45s), 0.5s accepted
    assert _run_seq([0] + [20] * 14)["transition_timestamps_s"] == []
    assert _run_seq([0] * 4 + [20] * 11)["transition_timestamps_s"] == []
    assert _run_seq([0] * 5 + [20] * 10)["transition_timestamps_s"] == [0.5]
    # (2) Gradual 5-frame accumulation
    assert _run_seq([min(30, 6 * i) for i in range(15)])["transition_timestamps_s"] == [0.5]
    # (3) Single debounce double-flash 0->20->40
    assert _run_seq([0] * 6 + [20] * 2 + [40] * 7)["transition_timestamps_s"] == [0.6]
    # (4) Delayed 5-frame lookback re-trigger 0->30->60
    assert _run_seq([0] * 6 + [30] * 2 + [60] * 7)["transition_timestamps_s"] == [0.6, 1.1]

    # Aggregator 505 events & 14,500s / 242 chapters capping + O(1) 60,000,000s bounded test
    agg = VisualStreamAggregator(duration_s=14500.0)
    for sec in list(range(1, 501)) + [1000.0, 2000.0, 3000.0, 4000.0, 5000.0]:
        agg.record_event(float(sec))
    agg_out = agg.finalize()
    assert len(agg_out["transition_timestamps_s"]) == 500
    assert agg_out["visual_events_truncated"] is True
    assert len(agg_out["chapters"]) == 240
    assert agg_out["chapters_capped"] is True
    assert agg_out["max_stagnant_hold_s"] == 9500.0

    huge_agg = VisualStreamAggregator(duration_s=60_000_000.0).finalize()
    assert len(huge_agg["chapters"]) == 240 and huge_agg["chapters_capped"] is True

    vid_dir = tmp_root / "videos"
    vid_dir.mkdir(parents=True, exist_ok=True)

    # 0.4s black clip (4 frames all 0)
    v_04 = vid_dir / "black_04s.mp4"
    _make_video_from_frames(ffmpeg_bin, v_04, [_solid_frame(0) for _ in range(4)], fps=10, with_audio=True)
    r_04 = run_cli("scripts/pacing_qc_gate.py", [str(v_04)])
    d_04 = json.loads(r_04.stdout)
    assert d_04["checks"]["frame0_motion"]["status"] == "FAIL"
    assert d_04["checks"]["frame0_motion"]["measured"] == 0.0
    assert d_04["checks"]["opening_visual_states"]["status"] == "N/A"
    assert d_04["checks"]["max_stagnant_hold"]["status"] == "N/A"

    # (5) Independent 8.0s (80 frames) tail stagnation FAIL test with compliant audio
    v_80 = vid_dir / "tail_stag_8s.mp4"
    _make_video_from_frames(
        ffmpeg_bin, v_80, [_solid_frame(0)] * 5 + [_solid_frame(20)] * 75, fps=10, with_audio=True, audio_amp=2.0
    )
    r_80 = run_cli("scripts/pacing_qc_gate.py", [str(v_80)])
    d_80 = json.loads(r_80.stdout)
    assert r_80.returncode == 1
    assert d_80["transition_timestamps_s"] == [0.5]
    assert d_80["checks"]["max_stagnant_hold"]["measured"] == 7.5
    assert d_80["checks"]["max_stagnant_hold"]["status"] == "FAIL"
    assert d_80["checks"]["audio_onset"]["status"] == "PASS"
    assert d_80["checks"]["loudness"]["status"] == "PASS"

    # Silent video (no audio track): default FAIL, --allow-silent -> N/A
    v_silent = vid_dir / "silent_6s.mp4"
    dyn_frames = [_solid_frame((i * 15) % 240) for i in range(60)]
    _make_video_from_frames(ffmpeg_bin, v_silent, dyn_frames, fps=10, with_audio=False)
    r_sil_fail = run_cli("scripts/pacing_qc_gate.py", [str(v_silent)])
    d_sil_fail = json.loads(r_sil_fail.stdout)
    assert r_sil_fail.returncode == 1
    assert d_sil_fail["checks"]["audio_onset"]["status"] == "FAIL"
    assert d_sil_fail["checks"]["loudness"]["status"] == "FAIL"

    r_sil_ok = run_cli("scripts/pacing_qc_gate.py", [str(v_silent), "--allow-silent"])
    d_sil_ok = json.loads(r_sil_ok.stdout)
    assert d_sil_ok["checks"]["audio_onset"]["status"] == "N/A"
    assert d_sil_ok["checks"]["loudness"]["status"] == "N/A"

    # Dynamic 6.0s video with compliant audio (PASS) + outro & SRT & waive tests
    v_good = vid_dir / "good_6s.mp4"
    palette = [20, 140, 230, 50, 180, 90]
    good_frames = []
    for i in range(60):
        base = palette[(i // 10) % len(palette)]
        val = min(255, base + (i % 10) * 4) if i < 3 else base
        good_frames.append(_solid_frame(val))
    _make_video_from_frames(ffmpeg_bin, v_good, good_frames, fps=10, with_audio=True, audio_delay_s=0.0, audio_amp=2.0)
    r_good = run_cli("scripts/pacing_qc_gate.py", [str(v_good)])
    d_good = json.loads(r_good.stdout)
    assert r_good.returncode == 0, d_good
    assert d_good["checks"]["outro_ratio"]["status"] == "N/A"
    assert d_good["checks"]["subtitle_overlaps"]["status"] == "N/A"

    # --outro-start, beats.json, SRT [OUTRO], non-overlap & overlap SRT
    r_outro_cli = run_cli("scripts/pacing_qc_gate.py", [str(v_good), "--outro-start", "5.2"])
    assert json.loads(r_outro_cli.stdout)["checks"]["outro_ratio"]["status"] == "PASS"

    beats_p = vid_dir / "beats.json"
    beats_p.write_text(json.dumps({"beats": [{"role": "outro", "start_s": 5.3}]}), encoding="utf-8")
    r_outro_beats = run_cli("scripts/pacing_qc_gate.py", [str(v_good), "--beats-json", str(beats_p)])
    assert json.loads(r_outro_beats.stdout)["checks"]["outro_ratio"]["status"] == "PASS"

    srt_ok = vid_dir / "ok.srt"
    srt_ok.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nLine one\n\n2\n00:00:05,200 --> 00:00:05,900\n[OUTRO] Final line\n",
        encoding="utf-8",
    )
    r_srt_ok = run_cli("scripts/pacing_qc_gate.py", [str(v_good), "--srt", str(srt_ok)])
    d_srt_ok = json.loads(r_srt_ok.stdout)
    assert r_srt_ok.returncode == 0
    assert d_srt_ok["checks"]["subtitle_overlaps"]["status"] == "PASS"
    assert d_srt_ok["checks"]["outro_ratio"]["status"] == "PASS"

    srt_bad = vid_dir / "bad.srt"
    srt_bad.write_text(
        "1\n00:00:00,000 --> 00:00:02,500\nA\n\n2\n00:00:02,000 --> 00:00:03,000\nB\n",
        encoding="utf-8",
    )
    r_srt_bad = run_cli("scripts/pacing_qc_gate.py", [str(v_good), "--srt", str(srt_bad)])
    assert r_srt_bad.returncode == 1
    assert json.loads(r_srt_bad.stdout)["checks"]["subtitle_overlaps"]["status"] == "FAIL"

    # --waive preserves raw status & measured, sets WAIVED, exit 0; invalid waive -> exit 2
    r_waive = run_cli(
        "scripts/pacing_qc_gate.py",
        [str(v_good), "--srt", str(srt_bad), "--waive", "subtitle_overlaps:intentional dual speaker overlap"],
    )
    d_waive = json.loads(r_waive.stdout)
    assert r_waive.returncode == 0
    assert d_waive["checks"]["subtitle_overlaps"]["status"] == "FAIL"
    assert d_waive["checks"]["subtitle_overlaps"]["measured"] == 1
    assert d_waive["checks"]["subtitle_overlaps"]["effective_status"] == "WAIVED"
    assert run_cli("scripts/pacing_qc_gate.py", [str(v_good), "--waive", "unknown_check:reason"]).returncode == 2
    assert run_cli("scripts/pacing_qc_gate.py", [str(v_good), "--tier", "invalid_tier"]).returncode == 2

    # Weak motion WARN video: default exit 0, --strict-warn exit 1
    v_warn = vid_dir / "warn_6s.mp4"
    warn_frames = [_solid_frame(100), _solid_frame(101), _solid_frame(102)] + [
        _solid_frame(palette[(i // 10) % len(palette)]) for i in range(3, 60)
    ]
    _make_video_from_frames(ffmpeg_bin, v_warn, warn_frames, fps=10, with_audio=True, audio_amp=2.0)
    r_w0 = run_cli("scripts/pacing_qc_gate.py", [str(v_warn)])
    d_w0 = json.loads(r_w0.stdout)
    assert d_w0["checks"]["frame0_motion"]["status"] == "WARN"
    assert r_w0.returncode == 0
    assert run_cli("scripts/pacing_qc_gate.py", [str(v_warn), "--strict-warn"]).returncode == 1

    # dissect_video.py --compare: 2.0s vs 10.0s (different cold open & full arc windows)
    v_2s = vid_dir / "clip_2s.mp4"
    v_10s = vid_dir / "clip_10s.mp4"
    _make_video_from_frames(ffmpeg_bin, v_2s, [_solid_frame((i * 12) % 240) for i in range(20)], fps=10)
    _make_video_from_frames(ffmpeg_bin, v_10s, [_solid_frame((i * 2) % 240) for i in range(250)], fps=25)

    out_cmp_nosrt = tmp_root / "dissect_nosrt"
    r_cmp1 = run_cli("scripts/dissect_video.py", [str(v_2s), "--compare", str(v_10s), "--out-dir", str(out_cmp_nosrt)])
    assert r_cmp1.returncode == 0, r_cmp1.stderr
    d_cmp1 = json.loads(r_cmp1.stdout)
    with Image.open(out_cmp_nosrt / "compare_cold_open.jpg") as im:
        assert im.size == (1620, 1112), im.size
    with Image.open(out_cmp_nosrt / "full_arc_grid.jpg") as im:
        assert im.size == (1620, 1066), im.size

    assert [t["requested_timestamp_s"] for t in d_cmp1["primary"]["cold_open_tiles"]] == [0.05, 0.43, 0.81, 1.19, 1.57, 1.95]
    assert [t["requested_timestamp_s"] for t in d_cmp1["compare"]["cold_open_tiles"]] == [0.05, 1.04, 2.03, 3.02, 4.01, 5.0]
    exp_arc_2s = [round(0.05 + (1.95 - 0.05) * k / 11.0, 3) for k in range(12)]
    exp_arc_10s = [round(0.05 + (9.95 - 0.05) * k / 11.0, 3) for k in range(12)]
    assert [t["requested_timestamp_s"] for t in d_cmp1["primary"]["full_arc_tiles"]] == exp_arc_2s
    assert [t["requested_timestamp_s"] for t in d_cmp1["compare"]["full_arc_tiles"]] == exp_arc_10s

    srt_2s = vid_dir / "s2.srt"
    srt_2s.write_text("1\n00:00:00,000 --> 00:00:01,999\nShort Sub\n", encoding="utf-8")
    srt_10s = vid_dir / "s10.srt"
    srt_10s.write_text(
        "1\n00:00:09,800 --> 00:00:09,899\n字幕 A\n\n2\n00:00:09,900 --> 00:00:09,999\n字幕 B\n",
        encoding="utf-8",
    )
    out_cmp_srt = tmp_root / "dissect_srt"
    r_cmp2 = run_cli(
        "scripts/dissect_video.py",
        [str(v_2s), "--compare", str(v_10s), "--srt", str(srt_2s), "--compare-srt", str(srt_10s), "--out-dir", str(out_cmp_srt)],
    )
    assert r_cmp2.returncode == 0, r_cmp2.stderr
    with Image.open(out_cmp_srt / "compare_cold_open.jpg") as im:
        assert im.size == (1620, 1200), im.size
        assert float(np.asarray(im, dtype=np.float32).var()) > 0.0
    d_cmp2 = json.loads(r_cmp2.stdout)
    assert d_cmp2["primary"]["cold_open_tiles"][0]["subtitle_text"] == "Short Sub"
    assert d_cmp2["compare"]["full_arc_tiles"][-1]["subtitle_text"] == "字幕 B"

    # Extreme aspect ratio 64x1024 + 185s chapter_wave + CLI --tier override tests
    v_thin = vid_dir / "thin.mp4"
    _make_video_from_frames(ffmpeg_bin, v_thin, [_solid_frame((i * 20) % 240, w=64, h=1024) for i in range(15)], fps=10)
    assert run_cli("scripts/pacing_qc_gate.py", [str(v_thin)]).returncode in (0, 1)

    # CLI --tier override: 20s -> chapter_wave (BOTH pacing_qc_gate & dissect_video)
    v_20 = vid_dir / "clip_20s.mp4"
    subprocess.run(
        [
            ffmpeg_bin, "-y", "-v", "error",
            "-f", "lavfi", "-t", "20", "-i", "color=c=black:s=64x64:r=25",
            "-f", "lavfi", "-t", "20", "-i", "anullsrc=r=16000:cl=mono",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(v_20),
        ],
        check=True,
    )
    r_ov_short = run_cli("scripts/pacing_qc_gate.py", [str(v_20), "--tier", "chapter_wave"])
    d_ov_short = json.loads(r_ov_short.stdout)
    assert d_ov_short["auto_tier"] == "sprint" and d_ov_short["effective_tier"] == "chapter_wave" and d_ov_short["tier_overridden"] is True

    out_20_ov = tmp_root / "dissect_20_ov"
    r_20_ov = run_cli("scripts/dissect_video.py", [str(v_20), "--tier", "chapter_wave", "--out-dir", str(out_20_ov)])
    assert r_20_ov.returncode == 0, r_20_ov.stderr
    d_20_ov = json.loads(r_20_ov.stdout)["primary"]
    assert d_20_ov["auto_tier"] == "sprint" and d_20_ov["effective_tier"] == "chapter_wave" and d_20_ov["tier_overridden"] is True

    v_185 = vid_dir / "long_185s.mp4"
    subprocess.run(
        [
            ffmpeg_bin, "-y", "-v", "error",
            "-f", "lavfi", "-t", "185", "-i", "color=c=black:s=64x64:r=25",
            "-f", "lavfi", "-t", "185", "-i", "anullsrc=r=16000:cl=mono",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(v_185),
        ],
        check=True,
    )
    out_185 = tmp_root / "dissect_185"
    r_185 = run_cli("scripts/dissect_video.py", [str(v_185), "--out-dir", str(out_185)])
    assert r_185.returncode == 0, r_185.stderr
    d_185 = json.loads(r_185.stdout)["primary"]
    assert d_185["effective_tier"] == "chapter_wave"
    assert len(d_185["chapters"]) == 3
    for ch in d_185["chapters"]:
        for k in ("chapter_index", "start_s", "end_s", "duration_s", "visual_event_count", "cuts_per_min", "max_stagnant_hold_s", "silence_drop_count"):
            assert k in ch

    # CLI --tier override: 185s -> sprint (BOTH dissect_video & pacing_qc_gate)
    out_185_ov = tmp_root / "dissect_185_ov"
    r_185_ov = run_cli("scripts/dissect_video.py", [str(v_185), "--tier", "sprint", "--out-dir", str(out_185_ov)])
    assert r_185_ov.returncode == 0, r_185_ov.stderr
    d_185_ov = json.loads(r_185_ov.stdout)["primary"]
    assert d_185_ov["auto_tier"] == "chapter_wave" and d_185_ov["effective_tier"] == "sprint" and d_185_ov["tier_overridden"] is True

    r_185_qc_ov = run_cli("scripts/pacing_qc_gate.py", [str(v_185), "--tier", "sprint"])
    d_185_qc_ov = json.loads(r_185_qc_ov.stdout)
    assert d_185_qc_ov["auto_tier"] == "chapter_wave" and d_185_qc_ov["effective_tier"] == "sprint" and d_185_qc_ov["tier_overridden"] is True

    # Mock ffmpeg tests: tail fallback, double zero, 0.04s zero-at-0s, partial, nonzero, hang watchdog
    mock_dir = tmp_root / "mocks"
    mock_dir.mkdir(parents=True, exist_ok=True)

    # (i) Tail fallback 9.95s -> 9.85s picks Subtitle A instead of Subtitle B
    m_fb = _write_mock_ffmpeg(mock_dir, ffmpeg_bin, "tail_fallback")
    out_fb = tmp_root / "dissect_fb"
    r_fb = run_cli(
        "scripts/dissect_video.py",
        [str(v_10s), "--srt", str(srt_10s), "--out-dir", str(out_fb), "--ffmpeg", str(m_fb), "--ffprobe", ffprobe_bin],
    )
    assert r_fb.returncode == 0, r_fb.stderr
    last_tile = json.loads(r_fb.stdout)["primary"]["full_arc_tiles"][-1]
    assert last_tile["requested_timestamp_s"] == 9.95
    assert last_tile["effective_seek_s"] == 9.85
    assert last_tile["fallback_used"] is True
    assert last_tile["subtitle_text"] == "字幕 A"

    # (ii) Double zero-frame at tail -> exit 2 & no temp files
    m_dz = _write_mock_ffmpeg(mock_dir, ffmpeg_bin, "tail_double_zero")
    out_dz = tmp_root / "dissect_dz"
    r_dz = run_cli(
        "scripts/dissect_video.py",
        [str(v_10s), "--out-dir", str(out_dz), "--ffmpeg", str(m_dz), "--ffprobe", ffprobe_bin],
    )
    assert r_dz.returncode == 2
    assert not list(out_dz.glob(".tmp_*"))

    # (iii) D = 0.04s (requested_t_k == 0.0) returns 0 frames -> NO retry, exit 2
    v_004 = vid_dir / "tiny_004s.mp4"
    subprocess.run(
        [ffmpeg_bin, "-y", "-v", "error", "-f", "lavfi", "-t", "0.04", "-i", "color=c=black:s=64x64:r=25", "-c:v", "libx264", str(v_004)],
        check=True,
    )
    m_z0 = _write_mock_ffmpeg(mock_dir, ffmpeg_bin, "zero_at_0s")
    out_z0 = tmp_root / "dissect_z0"
    r_z0 = run_cli(
        "scripts/dissect_video.py",
        [str(v_004), "--out-dir", str(out_z0), "--ffmpeg", str(m_z0), "--ffprobe", ffprobe_bin],
    )
    assert r_z0.returncode == 2
    calls_log = (mock_dir / "zero_calls.log").read_text(encoding="utf-8").splitlines()
    assert len(calls_log) == 1, f"Expected no retry at 0.0s, got {calls_log}"
    assert not list(out_z0.glob(".tmp_*"))

    # Invalid --ffmpeg, audio-only .wav, corrupt file, partial/nonzero/hang mocks -> exit 2
    assert run_cli("scripts/pacing_qc_gate.py", [str(v_good), "--ffmpeg", "/nonexistent/missing_ffmpeg"]).returncode == 2
    wav_only = vid_dir / "audio_only.wav"
    subprocess.run(
        [ffmpeg_bin, "-y", "-v", "error", "-f", "lavfi", "-t", "1", "-i", "sine=frequency=440:sample_rate=16000", str(wav_only)],
        check=True,
    )
    assert run_cli("scripts/pacing_qc_gate.py", [str(wav_only)]).returncode == 2
    corrupt = vid_dir / "corrupt.mp4"
    corrupt.write_bytes(b"not a valid mp4 container")
    assert run_cli("scripts/pacing_qc_gate.py", [str(corrupt)]).returncode == 2

    import time

    for bad_mode in ("partial", "nonzero", "hang"):
        m_bad = _write_mock_ffmpeg(mock_dir, ffmpeg_bin, bad_mode)
        t0 = time.monotonic()
        out_bad = tmp_root / f"dissect_bad_{bad_mode}"
        r_bad = run_cli(
            "scripts/dissect_video.py",
            [str(v_good), "--out-dir", str(out_bad), "--ffmpeg", str(m_bad), "--ffprobe", ffprobe_bin, "--timeout", "1.5"],
        )
        elapsed = time.monotonic() - t0
        assert r_bad.returncode == 2, f"Expected exit 2 for {bad_mode}, got {r_bad.returncode}"
        assert not list(out_bad.glob(".tmp_*")), f"Residual temp files left after {bad_mode}"
        if bad_mode == "hang":
            assert elapsed < 8.0, f"Watchdog took too long ({elapsed:.2f}s); child process tree may not have terminated"
            pid_file = mock_dir / "hang_child.pid"
            assert pid_file.is_file(), "Expected hang mock to record child PID"
            child_pid = int(pid_file.read_text(encoding="utf-8").strip())
            time.sleep(0.2)
            if os.name == "posix":
                try:
                    os.kill(child_pid, 0)
                    raise AssertionError(f"Descendant PID {child_pid} still alive after watchdog kill")
                except ProcessLookupError:
                    pass
            else:
                tl = subprocess.run(
                    ["tasklist", "/FI", f"PID eq {child_pid}"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                assert tl.returncode == 0, f"tasklist query failed (rc={tl.returncode}): {tl.stderr}"
                assert str(child_pid) not in tl.stdout, f"Windows descendant PID {child_pid} still alive"

    # Windows Job Object bind-failure regression test (verifies failed bind kills suspended proc & raises)
    if sys.platform == "win32":
        import _media_utils as mu_mod

        orig_assign = mu_mod._assign_win_job
        try:
            def _fail_assign(_p: Any) -> int:
                raise mu_mod.MediaDecodeError("simulated job bind failure")

            mu_mod._assign_win_job = _fail_assign
            try:
                mu_mod._popen_isolated([sys.executable, "-c", "print('should never run')"])
                raise AssertionError("Expected MediaDecodeError when Windows Job Object bind fails")
            except mu_mod.MediaDecodeError as exc:
                assert "simulated job bind failure" in str(exc)
        finally:
            mu_mod._assign_win_job = orig_assign


def group4_installer_and_self_test(tmp_root: Path, context: str) -> None:
    if context == "installed":
        return

    inst_target = tmp_root / "安装 目标" / "video-retention-playbook"
    r1 = run_cli("scripts/install_skill.py", ["--target", str(inst_target)])
    assert r1.returncode == 0, r1.stderr
    assert set(enumerate_tree_files(inst_target)) == set(INSTALL_SKILL_FILES)

    # Run installed 22-file self-test!
    r_self = subprocess.run(
        [sys.executable, str(inst_target / "tests" / "test_smoke.py"), "--context", "installed"],
        cwd=str(inst_target),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert r_self.returncode == 0, f"Installed self-test failed:\n{r_self.stdout}\n{r_self.stderr}"

    # Conflict without --force -> exit 1
    assert run_cli("scripts/install_skill.py", ["--target", str(inst_target)]).returncode == 1

    # Bidirectional overlap: inside src (forward) & ancestor of src (reverse) -> exit 2
    assert install_mod.install_skill(REPO_ROOT, REPO_ROOT / "sub_inside") == 2
    assert install_mod.install_skill(REPO_ROOT, REPO_ROOT.parent) == 2

    # External sentinel protection across file, symlink/junction
    ext_dir = tmp_root / "external_sentinel"
    ext_dir.mkdir()
    sentinel = ext_dir / "keep.txt"
    sentinel.write_text("SAFE", encoding="utf-8")

    # Plain file replacement with --force
    file_target = tmp_root / "plain_file_target"
    file_target.write_text("old", encoding="utf-8")
    assert run_cli("scripts/install_skill.py", ["--target", str(file_target), "--force"]).returncode == 0
    assert (file_target / "SKILL.md").is_file()

    # Symlink (POSIX) or Junction (Windows)
    link_target = tmp_root / "link_target"
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link_target), str(ext_dir)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    else:
        os.symlink(ext_dir, link_target)
    assert run_cli("scripts/install_skill.py", ["--target", str(link_target), "--force"]).returncode == 0
    assert sentinel.read_text(encoding="utf-8") == "SAFE"

    # Dangling symlink on POSIX
    if os.name == "posix":
        dang = tmp_root / "dangling_link"
        os.symlink(tmp_root / "does_not_exist", dang)
        assert run_cli("scripts/install_skill.py", ["--target", str(dang), "--force"]).returncode == 0
        assert (dang / "SKILL.md").is_file()

    # Simulated swap failure + staging cleanup failure -> original target MUST still be restored (F-060)
    rb_target = tmp_root / "rollback_target"
    rb_target.mkdir()
    (rb_target / "orig.txt").write_text("ORIG", encoding="utf-8")

    def _fail_swap(_src: Path, _dst: Path) -> None:
        raise OSError("simulated swap failure")

    orig_remove = install_mod._remove_path_safe
    try:
        def _fail_remove(_p: Path) -> None:
            raise OSError("simulated staging cleanup failure")

        install_mod._remove_path_safe = _fail_remove
        rc_rb = install_mod.install_skill(REPO_ROOT, rb_target, force=True, _swap_fn=_fail_swap)
        assert rc_rb == 1
        assert (rb_target / "orig.txt").read_text(encoding="utf-8") == "ORIG"
    finally:
        install_mod._remove_path_safe = orig_remove

    # Simulated swap + restore failure -> preserves backup with BACKUP_PRESERVED_AT=
    rb2_target = tmp_root / "rollback_fail_target"
    rb2_target.mkdir()
    (rb2_target / "orig2.txt").write_text("ORIG2", encoding="utf-8")

    def _fail_restore(_src: Path, _dst: Path) -> None:
        raise OSError("simulated restore failure")

    import io
    from contextlib import redirect_stderr

    err_io = io.StringIO()
    with redirect_stderr(err_io):
        rc_rb2 = install_mod.install_skill(
            REPO_ROOT, rb2_target, force=True, _swap_fn=_fail_swap, _restore_fn=_fail_restore
        )
    assert rc_rb2 == 1
    m_bak = re.search(r"BACKUP_PRESERVED_AT=(.+)", err_io.getvalue())
    assert m_bak, err_io.getvalue()
    bak_dir = Path(m_bak.group(1).strip())
    assert (bak_dir / "orig2.txt").read_text(encoding="utf-8") == "ORIG2"


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    if not __debug__ or sys.flags.optimize:
        print(
            "ERROR: test_smoke.py must not run under Python optimize mode (-O / PYTHONOPTIMIZE).",
            file=sys.stderr,
        )
        return 2
    parser = argparse.ArgumentParser(description="Run offline smoke tests for video-retention-playbook.")
    parser.add_argument(
        "--context",
        choices=("auto", "repo", "release", "installed"),
        default="auto",
        help="Execution context (default: auto)",
    )
    args = parser.parse_args(argv)
    context = detect_context(REPO_ROOT, args.context)

    with tempfile.TemporaryDirectory(prefix="vrp_smoke_") as td:
        tmp_root = Path(td)
        group1_static_and_structure(context)
        group2_cli_help_and_outlier(tmp_root)
        group3_media_algorithms_and_qc(tmp_root)
        group4_installer_and_self_test(tmp_root, context)

    print(f"ALL SMOKE TESTS PASSED (context={context})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
