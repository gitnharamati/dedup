"""Finding duplicates, and the file actions: nothing may be lost, even when an action fails."""

import os
import stat
from pathlib import Path

import pytest

import dedup_core as core
from dedup_core import find_duplicates, pick_keeper


def sets(result):
    return [sorted(Path(f["path"]).name for f in g["files"]) for g in result["groups"]]


def inode(path):
    return os.stat(path).st_ino


# --- what counts as a duplicate ------------------------------------------------------------------

def test_only_identical_files_are_reported(pics, make):
    make("a.txt", "one"), make("sub/b.txt", "one")
    make("same-size.txt", "two"), make("alone.txt", "something else")
    result = find_duplicates(pics)
    assert sets(result) == [["a.txt", "b.txt"]]
    assert result["files_scanned"] == 4


def test_a_difference_after_the_first_64_kb_counts(pics, make):
    head = b"x" * core.PARTIAL_BYTES
    make("a.bin", head + b"1"), make("b.bin", head + b"2"), make("c.bin", head + b"1")
    assert sets(find_duplicates(pics)) == [["a.bin", "c.bin"]]


def test_file_of_exactly_64_kb(pics, make):
    make("a", b"x" * core.PARTIAL_BYTES), make("b", b"x" * core.PARTIAL_BYTES)
    make("c", b"x" * (core.PARTIAL_BYTES - 1) + b"y")
    assert sets(find_duplicates(pics)) == [["a", "b"]]


def test_empty_files_are_ignored_by_default(pics, make):
    make("a", ""), make("b", "")
    assert sets(find_duplicates(pics)) == []
    assert sets(find_duplicates(pics, min_size=0)) == [["a", "b"]]


def test_min_size(pics, make):
    make("a", "12345"), make("b", "12345")
    assert sets(find_duplicates(pics, min_size=5)) == [["a", "b"]]
    assert sets(find_duplicates(pics, min_size=6)) == []


def test_existing_hard_links_arent_duplicates(pics, make):
    os.link(make("a"), pics / "b")
    assert sets(find_duplicates(pics)) == []


def test_symlinks_are_ignored(pics, make):
    target = make("a")
    try:
        os.symlink(target, pics / "link")
    except OSError:
        pytest.skip("this Windows account can't create symbolic links")
    assert sets(find_duplicates(pics)) == []


def test_biggest_saving_comes_first(pics, make):
    make("small1", "x" * 10), make("small2", "x" * 10)
    make("big1", "y" * 1000), make("big2", "y" * 1000)
    result = find_duplicates(pics)
    assert sets(result) == [["big1", "big2"], ["small1", "small2"]]
    assert [g["id"] for g in result["groups"]] == [1, 2]
    assert core.summarize(result)["reclaimable"] == 1010


# --- which folders and files are looked at -------------------------------------------------------

def test_several_folders_are_compared_together(tmp_path, make):
    make("a", base=tmp_path / "one"), make("b", base=tmp_path / "two")
    assert sets(find_duplicates([tmp_path / "one", tmp_path / "two"])) == [["a", "b"]]


def test_overlapping_folders_dont_list_a_file_twice(pics, make):
    make("sub/a")
    result = find_duplicates([pics / "sub", pics, pics])
    assert result["files_scanned"] == 1 and result["groups"] == []


def test_similar_folder_names_arent_nested(tmp_path):
    roots = [tmp_path / "Photos", tmp_path / "Photos 2"]
    assert core.collapse_roots(roots) == roots


def test_exclusions(pics, make):
    for name in ("keep", ".git/a", "x/.Trash-1000/b", "private/c", "Thumbs.db", "y/z.tmp"):
        make(name)
    result = find_duplicates(pics, exclude_dirs=[".git", ".Trash-*", str(pics / "private")],
                             exclude_files=["Thumbs.db", "*.tmp"])
    assert result["files_scanned"] == 1


def test_skip_hidden(pics, make):
    make("a"), make(".hidden"), make(".folder/b")
    assert find_duplicates(pics)["files_scanned"] == 3
    assert find_duplicates(pics, skip_hidden=True)["files_scanned"] == 1


def test_unreadable_file_is_reported_and_the_scan_goes_on(pics, make, monkeypatch):
    make("a"), make("b")
    bad = make("bad")
    real = core.hash_file

    def fake(path, limit=None):
        if path == str(bad):
            raise PermissionError(13, "Permission denied")
        return real(path, limit)
    monkeypatch.setattr(core, "hash_file", fake)
    result = find_duplicates(pics)
    assert sets(result) == [["a", "b"]]
    assert "Permission denied" in result["errors"][0]


def test_cancel(pics, make):
    make("a")
    with pytest.raises(core.Cancelled):
        find_duplicates(pics, cancel=lambda: True)


def test_folder_must_exist(pics, make):
    with pytest.raises(ValueError, match="does not exist"):
        core.normalize_root(str(pics / "nope"))
    with pytest.raises(ValueError, match="Not a folder"):
        core.normalize_root(str(make("file")))


# --- which copy stays ----------------------------------------------------------------------------

def test_keeper():
    files = [{"path": "/long/path/a", "mtime": 1}, {"path": "/b", "mtime": 2}, {"path": "/mid/c", "mtime": 3}]
    assert [pick_keeper(files, s) for s in ("oldest", "newest", "shortest")] == [0, 2, 1]


def test_equal_dates_keep_the_shortest_path():
    files = [{"path": "/x/copy of a", "mtime": 1}, {"path": "/x/a", "mtime": 1}]
    assert pick_keeper(files, "oldest") == pick_keeper(files, "newest") == 1


# --- moving --------------------------------------------------------------------------------------

def test_moved_name_says_where_it_came_from(pics):
    assert core.dups_name(str(pics / "2020" / "trip" / "photo.jpg"), [pics]) == "photo [pics_2020_trip].jpg"


def test_moved_name_stays_short(pics):
    name = core.dups_name(str(pics / ("a" * 90) / ("b" * 90) / "photo.jpg"), [pics])
    assert len(name) < 120 and name.endswith("b].jpg")


def test_moves_never_overwrite(pics, make, dups):
    first = core.move_to_dups(str(make("a.txt", "first")), [pics], dups)
    second = core.move_to_dups(str(make("a.txt", "second")), [pics], dups)
    assert (first.read_text(), second.read_text()) == ("first", "second")
    assert second.name == "a [pics] (2).txt"


def test_restore_never_overwrites(pics, make, dups):
    src = make("a.txt", "original")
    dest = core.move_to_dups(str(src), [pics], dups)
    make("a.txt", "new file in its place")
    with pytest.raises(FileExistsError):
        core.restore_move(str(src), str(dest))
    assert src.read_text() == "new file in its place" and dest.read_text() == "original"


# --- hard links ----------------------------------------------------------------------------------

def test_link_and_separate(make):
    a, b = make("a", mtime=1000), make("b", mtime=2000)
    core.replace_with_hardlink(str(b), str(a))
    assert inode(a) == inode(b)
    assert core.separate_link(str(b), mtime=2000) is True
    assert inode(a) != inode(b)
    b.write_text("edited")
    assert a.read_text() == "same content"
    assert core.separate_link(str(b)) is False


def test_different_contents_are_never_linked(make):
    a, b = make("a", "AAAA"), make("b", "BBBB")
    with pytest.raises(OSError, match="contents differ"):
        core.replace_with_hardlink(str(b), str(a))
    assert b.read_text() == "BBBB"


@pytest.mark.parametrize("broken", ["link", "replace"])
def test_a_failed_link_leaves_the_file_and_no_leftovers(pics, make, monkeypatch, broken):
    a, b = make("a"), make("b")

    def fail(*args):
        raise OSError(5, "disk error")
    monkeypatch.setattr(core.os, broken, fail)
    with pytest.raises(OSError):
        core.replace_with_hardlink(str(b), str(a))
    assert b.read_text() == "same content"
    assert sorted(p.name for p in pics.iterdir()) == ["a", "b"]


def test_read_only_file_can_be_deleted(make):
    path = make("a")
    os.chmod(path, stat.S_IREAD)
    core.delete_file(str(path))
    assert not path.exists()


# --- report --------------------------------------------------------------------------------------

def test_report_lists_every_copy(pics, make):
    a, b = make("a"), make("b")
    text = core.format_report(find_duplicates(pics), {str(a): ("KEEP", ""), str(b): ("MOVED", "-> there")})
    assert f"[KEEP]  {a}" in text and f"[MOVED] {b}" in text and "-> there" in text


def test_sizes():
    assert [core.format_size(n) for n in (0, 1023, 1536, 5 * 1024 ** 3)] == ["0 B", "1023 B", "1.5 KB", "5.0 GB"]


# --- folders from history ------------------------------------------------------------------------

def test_existing_folders_are_split_from_missing_ones(pics, tmp_path):
    gone = str(tmp_path / "gone")
    assert core.existing_folders([str(pics), gone]) == ([pics], [gone])
