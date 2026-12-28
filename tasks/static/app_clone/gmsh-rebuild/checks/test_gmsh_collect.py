"""grade.collect and grade.chown_tree work through directory descriptors and never follow links."""
import os
import time

import grade


def test_collect_copies_regular_files_and_skips_links(tmp_path):
    w, dst, secret = tmp_path / "w", tmp_path / "dst", tmp_path / "secret"
    (w / "sub").mkdir(parents=True)
    secret.mkdir()
    (secret / "gold.msh").write_text("gold\n")
    (w / "out.msh").write_text("mine\n")
    (w / "sub" / "a.pos").write_text("view\n")
    (w / "link.msh").symlink_to(secret / "gold.msh")      # a link to a file
    (w / "dirlink").symlink_to(secret)                    # a directory swapped for a link
    dst.mkdir()
    grade.collect(w, time.time() - 60, dst, None)
    got = sorted(str(p.relative_to(dst / "files")) for p in (dst / "files").rglob("*") if p.is_file())
    assert got == ["out.msh", os.path.join("sub", "a.pos")]


def test_collect_size_limit(tmp_path):
    w, dst = tmp_path / "w", tmp_path / "dst"
    w.mkdir(); dst.mkdir()
    (w / "big").write_bytes(b"x" * 100)
    grade.collect(w, time.time() - 60, dst, 10)
    assert (dst / "TRUNCATED").exists()


def test_chown_tree_leaves_link_targets_alone(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "outside"
    (root / "d").mkdir(parents=True)
    outside.write_text("x")
    (root / "d" / "f").write_text("y")
    (root / "d" / "l").symlink_to(outside)
    before = os.stat(outside)
    grade.chown_tree(root, os.getuid(), os.getgid())   # as the owner: no privileges needed, links not followed
    assert os.stat(outside).st_mtime == before.st_mtime and os.stat(root).st_uid == os.getuid()


def test_collect_records_deleted_and_renamed_input_files(tmp_path):
    w, dst = tmp_path / "w", tmp_path / "dst"
    w.mkdir(); dst.mkdir()
    (w / "sq.geo").write_text("Point(1) = {0,0,0};\n")
    initial = grade._snapshot_files(w)
    assert initial == {"sq.geo"}

    # Rename sq.geo -> renamed.geo
    (w / "sq.geo").rename(w / "renamed.geo")
    grade.collect(w, time.time() - 60, dst, None, initial_files=initial)
    assert (dst / "deleted").read_text() == "sq.geo\n"
    assert (dst / "files" / "renamed.geo").is_file()

    # Replacing with a symlink does NOT count as deleted
    dst2 = tmp_path / "dst2"; dst2.mkdir()
    (w / "sq.geo").symlink_to(w / "renamed.geo")
    grade.collect(w, time.time() - 60, dst2, None, initial_files=initial)
    assert not (dst2 / "deleted").exists()

