#!/opt/cmp/bin/python -I
"""Confined file-inspection tool for the gimp-rebuild CUA stage (/cua/bin/inspect).

- Confines all path arguments strictly to /cua/{sub,ref,models}.
- Opens every path component via dir_fd + O_NOFOLLOW + O_NONBLOCK so root never follows a
  symlink or opens a FIFO/device planted by the submission.
- Pre-initializes trusted Pillow/ImageCms/NumPy decoders while privileged (while /opt/cmp remains
  root-only 0700), then forks a child that drops to INSPECT_UID (10002) for all untrusted file
  decoding and comparisons so the root parent can reliably clean up its staging directory.
- Provides GIMP-specific built-in comparators: imgdiff, imginfo, xcfdiff, xcfinfo, psddiff.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from PIL import (
    BmpImagePlugin,  # noqa: F401
    ExifTags,  # noqa: F401
    GifImagePlugin,  # noqa: F401
    Image,
    ImageChops,  # noqa: F401
    ImageCms,
    ImageFile,  # noqa: F401
    ImageOps,
    ImagePalette,  # noqa: F401
    ImageSequence,  # noqa: F401
    JpegImagePlugin,  # noqa: F401
    PngImagePlugin,  # noqa: F401
    PpmImagePlugin,  # noqa: F401
    TgaImagePlugin,  # noqa: F401
    TiffImagePlugin,  # noqa: F401
    TiffTags,  # noqa: F401
    WebPImagePlugin,  # noqa: F401
)

sys.path.insert(0, "/tests")

from verifier.compare import (
    _inspect_webp_encoding,
    compare_images,
    compare_psd_structure,
    compare_xcf_structure,
)
from verifier.xcf_inspect import parse_psd, parse_xcf


def _preload_trusted_decoders() -> None:
    """Eagerly load Pillow format plugins and ImageCms while privileged before UID 10002 fork."""
    Image.init()
    srgb = ImageCms.createProfile("sRGB")
    sample = Image.new("RGBA", (4, 4), (180, 90, 45, 255))
    sample_rgb = sample.convert("RGB")
    _ = ImageOps.exif_transpose(sample_rgb)
    _ = ImageCms.profileToProfile(sample_rgb, srgb, srgb, outputMode="RGB")
    for fmt, src in (
        ("PNG", sample),
        ("JPEG", sample_rgb),
        ("TIFF", sample),
        ("WEBP", sample),
        ("BMP", sample_rgb),
        ("GIF", sample_rgb.convert("P")),
        ("PPM", sample_rgb),
        ("TGA", sample),
    ):
        buf = io.BytesIO()
        src.save(buf, format=fmt)
        buf.seek(0)
        with Image.open(buf) as decoded:
            decoded.load()
            _ = np.asarray(decoded.convert("RGBA"), dtype=np.float64)


_preload_trusted_decoders()

TOOLS = {
    "ls",
    "file",
    "cmp",
    "diff",
    "head",
    "tail",
    "cat",
    "wc",
    "grep",
    "md5sum",
    "sha256sum",
    "imgdiff",
    "imginfo",
    "jpegq",
    "xcfdiff",
    "xcfinfo",
    "psddiff",
}
ALLOWED_ROOTS = {
    "sub": "/cua/sub",
    "ref": "/cua/ref",
    "models": "/cua/models",
}
INSPECT_DIR = "/cua/inspect"
INSPECT_UID = 10002
MAX_FILE_BYTES = 256 << 20  # 256 MiB per inspected file
MAX_STDOUT = 512 << 10  # 512 KiB output cap


def _resolve_confined(arg: str, cwd: str) -> tuple[str, list[str]] | None:
    looks_like_path = arg.startswith("/") or "/" in arg or arg in (".", "..")
    if not looks_like_path:
        return None
    norm = os.path.normpath(os.path.join(cwd, arg))
    for side, root in ALLOWED_ROOTS.items():
        root_norm = os.path.normpath(root)
        if norm == root_norm:
            return side, []
        if norm.startswith(root_norm + "/"):
            rel = norm[len(root_norm) + 1 :]
            parts = [p for p in rel.split("/") if p and p != "."]
            if any(p == ".." for p in parts):
                raise ValueError(f"inspect: invalid path: {arg}")
            return side, parts
    raise ValueError(
        f"inspect: path outside /cua/{{sub,ref,models}} is not allowed: {arg}"
    )


def _open_dir_confined(side: str, parts: list[str]) -> int:
    dfd = os.open(ALLOWED_ROOTS[side], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts:
            nxt = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dfd
            )
            os.close(dfd)
            dfd = nxt
        return dfd
    except Exception:
        os.close(dfd)
        raise


def _copy_file_confined(side: str, parts: list[str], td: str) -> str:
    if not parts:
        raise ValueError(f"inspect: {ALLOWED_ROOTS[side]} is a directory")
    dfd = _open_dir_confined(side, parts[:-1])
    try:
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
    finally:
        os.close(dfd)
    with os.fdopen(fd, "rb") as fi:
        st = os.fstat(fi.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE_BYTES:
            raise ValueError(
                f"inspect: not a regular file or too large: {side}/{'/'.join(parts)}"
            )
        rel_dst = os.path.join(side, *parts)
        dst = os.path.join(td, rel_dst)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as fo:
            shutil.copyfileobj(fi, fo)
    return dst


def _format_ls(side: str, parts: list[str]) -> str:
    dfd = _open_dir_confined(side, parts)
    try:
        entries = sorted(n for n in os.listdir(dfd) if not n.startswith("."))
        lines: list[str] = []
        for name in entries:
            try:
                st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
                kind = (
                    "d"
                    if stat.S_ISDIR(st.st_mode)
                    else ("l" if stat.S_ISLNK(st.st_mode) else "-")
                )
                lines.append(f"{kind} {st.st_size:>10d}  {name}")
            except OSError:
                lines.append(f"?          ?  {name}")
        return "\n".join(lines) + ("\n" if lines else "")
    finally:
        os.close(dfd)


def _jpeg_qtable_sum(im: Image.Image) -> int | None:
    """Return total sum of JPEG DQT quantization table entries (higher = stronger compression)."""
    qt = getattr(im, "quantization", None)
    if not isinstance(qt, dict) or not qt:
        return None
    total = 0
    for tbl in qt.values():
        total += sum(int(v) for v in tbl)
    return total if total > 0 else None


def _jpeg_luma_qmean(im: Image.Image) -> float | None:
    """Return mean entry of JPEG luma DQT table 0 (invariant to 2-table vs 3-table DQT layout)."""
    qt = getattr(im, "quantization", None)
    if not isinstance(qt, dict) or not qt:
        return None
    if qt.get(0):
        vals = [int(v) for v in qt[0]]
        m = sum(vals) / len(vals)
        return m if m > 0 else None
    all_vals = [int(v) for tbl in qt.values() for v in tbl]
    if not all_vals:
        return None
    m = sum(all_vals) / len(all_vals)
    return m if m > 0 else None


def _run_imginfo(path: Path) -> int:
    st = path.stat()
    try:
        with Image.open(path) as im:
            im.load()
            fmt = (im.format or "").upper()
            tiff_comp = (
                im.tag_v2.get(259)
                if (fmt == "TIFF" and hasattr(im, "tag_v2"))
                else None
            )
            qmean = _jpeg_luma_qmean(im) if fmt == "JPEG" else None
            info = {
                "file": path.name,
                "bytes": st.st_size,
                "format": im.format,
                "size": [im.width, im.height],
                "mode": im.mode,
                "has_alpha": ("A" in im.mode) or ("transparency" in im.info),
                "has_icc": bool(im.info.get("icc_profile")),
                "dpi": list(im.info["dpi"]) if "dpi" in im.info else None,
                "tiff_compression": int(tiff_comp)
                if isinstance(tiff_comp, int)
                else None,
                "webp_encoding": _inspect_webp_encoding(path)
                if fmt == "WEBP"
                else None,
                "jpeg_qtable_sum": _jpeg_qtable_sum(im) if fmt == "JPEG" else None,
                "jpeg_luma_qmean": round(qmean, 3) if qmean is not None else None,
            }
            print(json.dumps(info, indent=2))
            return 0
    except Exception as exc:  # noqa: BLE001
        print(f"imginfo error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


def _run_jpegq(
    sub_high: Path,
    sub_low: Path,
    ref_high: Path,
    ref_low: Path,
    arg_sides: list[str | None],
) -> int:
    """Verify JPEG quality control tracks both requested endpoints and dynamic range vs reference."""

    def _read_q(
        p: Path, side: str | None
    ) -> tuple[int, float, int, tuple[int, int]] | tuple[None, str, bool]:
        try:
            st = p.stat()
            with Image.open(p) as im:
                im.load()
                if (im.format or "").upper() != "JPEG":
                    return None, f"not a JPEG ({im.format})", side in ("ref", "models")
                qmean = _jpeg_luma_qmean(im)
                qsum = _jpeg_qtable_sum(im)
                if qmean is None or qsum is None:
                    return (
                        None,
                        "missing JPEG quantization tables",
                        side in ("ref", "models"),
                    )
                return st.st_size, qmean, qsum, im.size
        except Exception as exc:  # noqa: BLE001
            return (
                None,
                f"unreadable JPEG: {type(exc).__name__}: {exc}",
                side in ("ref", "models"),
            )

    sh = _read_q(sub_high, arg_sides[0])
    sl = _read_q(sub_low, arg_sides[1])
    rh = _read_q(ref_high, arg_sides[2])
    rl = _read_q(ref_low, arg_sides[3])
    for lbl, r in (
        ("sub_high", sh),
        ("sub_low", sl),
        ("ref_high", rh),
        ("ref_low", rl),
    ):
        if r[0] is None:
            payload: dict[str, object] = {"match": False, "summary": f"{lbl}: {r[1]}"}
            if r[2]:
                payload["infra_error"] = True
            print(json.dumps(payload, indent=2))
            return 3 if r[2] else 1

    sh_sz, sh_qm, sh_qsum, sh_dim = sh  # type: ignore[misc]
    sl_sz, sl_qm, sl_qsum, sl_dim = sl  # type: ignore[misc]
    rh_sz, rh_qm, _rh_qsum, rh_dim = rh  # type: ignore[misc]
    rl_sz, rl_qm, _rl_qsum, rl_dim = rl  # type: ignore[misc]
    issues: list[str] = []
    if sh_dim != rh_dim or sl_dim != rl_dim:
        issues.append(
            f"dimensions mismatch sub={sh_dim}/{sl_dim} ref={rh_dim}/{rl_dim}"
        )
    sub_q_ratio = sl_qm / max(1e-6, sh_qm)
    ref_q_ratio = rl_qm / max(1e-6, rh_qm)
    high_rel = sh_qm / max(1e-6, rh_qm)
    low_rel = sl_qm / max(1e-6, rl_qm)
    if high_rel < 0.55 or high_rel > 1.65:
        issues.append(
            f"high-quality JPEG quantization out of range vs reference "
            f"(sub luma_qmean={sh_qm:.2f} vs ref={rh_qm:.2f}, ratio {high_rel:.2f} not in [0.55, 1.65])"
        )
    if low_rel < 0.68 or low_rel > 1.65:
        issues.append(
            f"low-quality JPEG quantization out of range vs reference "
            f"(sub luma_qmean={sl_qm:.2f} vs ref={rl_qm:.2f}, ratio {low_rel:.2f} not in [0.68, 1.65])"
        )
    min_ratio = max(2.0, 0.60 * ref_q_ratio)
    max_ratio = 1.75 * ref_q_ratio
    if sub_q_ratio < min_ratio or sub_q_ratio > max_ratio:
        issues.append(
            f"JPEG quantization dynamic range mismatch between high and low quality "
            f"(sub ratio {sub_q_ratio:.2f} not in [{min_ratio:.2f}, {max_ratio:.2f}]; ref ratio {ref_q_ratio:.2f})"
        )
    if sl_sz >= sh_sz:
        issues.append(
            f"low-quality JPEG is not smaller than high-quality JPEG ({sl_sz} >= {sh_sz} bytes)"
        )
    ok = not issues
    print(
        json.dumps(
            {
                "match": ok,
                "summary": "JPEG quality control verified" if ok else "; ".join(issues),
                "sub_high_luma_qmean": round(sh_qm, 3),
                "sub_low_luma_qmean": round(sl_qm, 3),
                "ref_high_luma_qmean": round(rh_qm, 3),
                "ref_low_luma_qmean": round(rl_qm, 3),
                "sub_high_qsum": sh_qsum,
                "sub_low_qsum": sl_qsum,
                "sub_qtable_ratio": round(sub_q_ratio, 3),
                "ref_qtable_ratio": round(ref_q_ratio, 3),
                "sub_high_bytes": sh_sz,
                "sub_low_bytes": sl_sz,
                "ref_high_bytes": rh_sz,
                "ref_low_bytes": rl_sz,
            },
            indent=2,
        )
    )
    return 0 if ok else 1


def _run_xcfinfo(path: Path) -> int:
    try:
        xcf = parse_xcf(path)
    except Exception as exc:  # noqa: BLE001
        print(f"xcfinfo error: {exc}", file=sys.stderr)
        return 1
    out = {
        "file": path.name,
        "version": xcf.version,
        "canvas": [xcf.width, xcf.height],
        "base_type": xcf.base_type,
        "precision": xcf.precision,
        "resolution": [xcf.resolution_x, xcf.resolution_y],
        "has_guides": xcf.has_guides,
        "has_vectors": xcf.has_vectors,
        "channels": xcf.channel_count,
        "custom_channels": [
            {"name": c.name, "size": [c.width, c.height], "visible": c.visible}
            for c in xcf.channels
            if not c.is_selection
        ],
        "layers": [
            {
                "name": l.name,
                "size": [l.width, l.height],
                "opacity": l.opacity,
                "mode": l.mode,
                "visible": l.visible,
                "offset": [l.offset_x, l.offset_y],
                "has_mask": l.has_mask,
                "is_group": l.is_group,
                "is_text": l.is_text,
            }
            for l in xcf.layers
        ],
    }
    print(json.dumps(out, indent=2))
    return 0


def _drop_privs() -> None:
    if os.geteuid() == 0:
        os.setgroups([])
        os.setgid(INSPECT_UID)
        os.setuid(INSPECT_UID)


def _cap_output(data: bytes) -> bytes:
    if len(data) <= MAX_STDOUT:
        return data
    half = MAX_STDOUT // 2
    return data[:half] + b"\n... [TRUNCATED BY /cua/bin/inspect] ...\n" + data[-half:]


def _run_builtin_unprivileged(
    tool: str,
    mapped_args: list[str],
    arg_sides: list[str | None],
    timeout_s: float = 30.0,
) -> int:
    """Execute a built-in comparator strictly inside a forked child dropped to INSPECT_UID with timeout."""
    sys.stdout.flush()
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:
        code = 1
        try:
            os.setsid()
            _drop_privs()
            if tool == "imginfo":
                if len(mapped_args) != 1:
                    print("usage: /cua/bin/inspect imginfo FILE", file=sys.stderr)
                    code = 2
                else:
                    code = _run_imginfo(Path(mapped_args[0]))
            elif tool == "jpegq":
                if len(mapped_args) != 4:
                    print(
                        "usage: /cua/bin/inspect jpegq SUB_HIGH SUB_LOW REF_HIGH REF_LOW",
                        file=sys.stderr,
                    )
                    code = 2
                else:
                    code = _run_jpegq(
                        Path(mapped_args[0]),
                        Path(mapped_args[1]),
                        Path(mapped_args[2]),
                        Path(mapped_args[3]),
                        arg_sides,
                    )
            elif tool == "xcfinfo":
                if len(mapped_args) != 1:
                    print("usage: /cua/bin/inspect xcfinfo FILE", file=sys.stderr)
                    code = 2
                else:
                    code = _run_xcfinfo(Path(mapped_args[0]))
            elif tool == "imgdiff":
                if len(mapped_args) not in (2, 3, 4):
                    print(
                        "usage: /cua/bin/inspect imgdiff IMG1 IMG2 [preset] [tiff_comp=N]",
                        file=sys.stderr,
                    )
                    code = 2
                else:
                    preset = "filter"
                    exp_tiff_comp: int | None = None
                    for extra in mapped_args[2:]:
                        if extra.startswith("tiff_comp=") and extra[10:].isdigit():
                            exp_tiff_comp = int(extra[10:])
                        else:
                            preset = extra
                    ok, msg, metrics = compare_images(
                        Path(mapped_args[0]),
                        Path(mapped_args[1]),
                        preset=preset,
                        expected_tiff_compression=exp_tiff_comp,
                    )
                    side0 = arg_sides[0] if len(arg_sides) > 0 else None
                    side1 = arg_sides[1] if len(arg_sides) > 1 else None
                    infra_err = False
                    if not ok:
                        if msg.startswith("reference image unreadable:"):
                            if side1 in ("ref", "models"):
                                infra_err = True
                            else:
                                msg = (
                                    "candidate image unreadable (second argument): "
                                    + msg.removeprefix("reference image unreadable: ")
                                )
                                if isinstance(metrics, dict) and "error" in metrics:
                                    metrics = {**metrics, "error": msg}
                        elif msg.startswith(
                            "candidate image unreadable:"
                        ) and side0 in ("ref", "models"):
                            infra_err = True
                    payload: dict[str, object] = {
                        "match": ok,
                        "preset": preset,
                        "summary": msg,
                        "metrics": metrics,
                    }
                    if infra_err:
                        payload["infra_error"] = True
                    print(json.dumps(payload, indent=2))
                    code = 0 if ok else (3 if infra_err else 1)
            elif tool == "xcfdiff":
                if len(mapped_args) != 2:
                    print(
                        "usage: /cua/bin/inspect xcfdiff SUB_XCF REF_XCF",
                        file=sys.stderr,
                    )
                    code = 2
                else:
                    ok, msg, summary = compare_xcf_structure(
                        Path(mapped_args[0]), Path(mapped_args[1])
                    )
                    try:
                        sub_info = (
                            parse_xcf(Path(mapped_args[0]))
                            if Path(mapped_args[0]).is_file()
                            else None
                        )
                    except Exception:  # noqa: BLE001
                        sub_info = None
                    try:
                        ref_info = (
                            parse_xcf(Path(mapped_args[1]))
                            if Path(mapped_args[1]).is_file()
                            else None
                        )
                    except Exception:  # noqa: BLE001
                        ref_info = None
                    print(
                        json.dumps(
                            {
                                "match": ok,
                                "summary": msg,
                                "details": summary,
                                "sub_layers": [l.name for l in sub_info.layers]
                                if sub_info
                                else [],
                                "ref_layers": [l.name for l in ref_info.layers]
                                if ref_info
                                else [],
                            },
                            indent=2,
                        )
                    )
                    code = 0 if ok else 1
            elif tool == "psddiff":
                if len(mapped_args) != 2:
                    print(
                        "usage: /cua/bin/inspect psddiff SUB_PSD REF_PSD",
                        file=sys.stderr,
                    )
                    code = 2
                else:
                    ok, msg, summary = compare_psd_structure(
                        Path(mapped_args[0]), Path(mapped_args[1])
                    )
                    try:
                        sub_info = (
                            parse_psd(Path(mapped_args[0]))
                            if Path(mapped_args[0]).is_file()
                            else None
                        )
                    except Exception:  # noqa: BLE001
                        sub_info = None
                    try:
                        ref_info = (
                            parse_psd(Path(mapped_args[1]))
                            if Path(mapped_args[1]).is_file()
                            else None
                        )
                    except Exception:  # noqa: BLE001
                        ref_info = None
                    print(
                        json.dumps(
                            {
                                "match": ok,
                                "summary": msg,
                                "details": summary,
                                "sub_layers": [l.name for l in sub_info.layers]
                                if sub_info
                                else [],
                                "ref_layers": [l.name for l in ref_info.layers]
                                if ref_info
                                else [],
                            },
                            indent=2,
                        )
                    )
                    code = 0 if ok else 1
        except Exception as exc:  # noqa: BLE001
            print(
                f"inspect builtin error: {type(exc).__name__}: {exc}", file=sys.stderr
            )
            code = 1
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(code)

    deadline = time.monotonic() + timeout_s
    while True:
        wpid, status = os.waitpid(pid, os.WNOHANG)
        if wpid == pid:
            if os.WIFEXITED(status):
                return os.WEXITSTATUS(status)
            return 1
        if time.monotonic() >= deadline:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)
            print(
                f"inspect error: {tool} timed out after {timeout_s:.0f}s",
                file=sys.stderr,
            )
            return 124
        time.sleep(0.05)


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in TOOLS:
        print(
            f"usage: /cua/bin/inspect {{{','.join(sorted(TOOLS))}}} ARGS...",
            file=sys.stderr,
        )
        return 2
    tool = sys.argv[1]
    args = sys.argv[2:]
    cwd = os.getcwd()

    if tool == "ls":
        targets = args or ["/cua/sub"]
        for t in targets:
            if t.startswith("-"):
                continue
            try:
                res = _resolve_confined(t, cwd)
                if res is None:
                    raise ValueError(
                        f"inspect ls: must pass path under /cua/{{sub,ref,models}}: {t}"
                    )
                print(f"== {t} ==")
                sys.stdout.write(_format_ls(res[0], res[1]))
            except (OSError, ValueError) as exc:
                print(str(exc), file=sys.stderr)
                return 1
        return 0

    os.makedirs(INSPECT_DIR, exist_ok=True)
    td = tempfile.mkdtemp(prefix="insp_", dir=INSPECT_DIR)
    try:
        os.chmod(td, 0o700)
        mapped_args: list[str] = []
        arg_sides: list[str | None] = []
        for arg in args:
            res = _resolve_confined(arg, cwd)
            if res is None:
                mapped_args.append(arg)
                arg_sides.append(None)
            else:
                copied = _copy_file_confined(res[0], res[1], td)
                mapped_args.append(copied)
                arg_sides.append(res[0])

        if os.geteuid() == 0:
            for d, dirs, files in os.walk(td):
                os.chown(d, INSPECT_UID, INSPECT_UID)
                for n in dirs + files:
                    os.chown(os.path.join(d, n), INSPECT_UID, INSPECT_UID)

        if tool in ("imgdiff", "imginfo", "jpegq", "xcfdiff", "xcfinfo", "psddiff"):
            return _run_builtin_unprivileged(tool, mapped_args, arg_sides)

        # External read-only CLI tools executed as unprivileged INSPECT_UID
        kw = (
            {"user": INSPECT_UID, "group": INSPECT_UID, "extra_groups": []}
            if os.geteuid() == 0
            else {}
        )
        p = subprocess.run(
            [tool, *mapped_args],
            cwd=td,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
            check=False,
            **kw,
        )
        sys.stdout.buffer.write(_cap_output(p.stdout))
        sys.stderr.buffer.write(p.stderr[:65536])
        return p.returncode
    except (OSError, ValueError) as exc:
        print(f"inspect error: {exc}", file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
