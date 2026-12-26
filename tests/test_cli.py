"""The command line, from arguments to files on disk."""

import json
import signal

import pytest

import dedup
import dedup_history


@pytest.fixture
def three(make):
    """Three identical files; a.txt is the oldest."""
    return [make("a.txt", mtime=1000), make("sub/b.txt", mtime=2000), make("sub/deep/c.txt", mtime=3000)]


def existing(paths):
    return [p.name for p in paths if p.exists()]


# --- scanning ------------------------------------------------------------------------------------

def test_moves_the_extra_copies_and_keeps_the_oldest(run, pics, three, dups):
    code, out, _ = run(pics)
    assert code == 0 and "Moved 2 file(s)" in out
    assert existing(three) == ["a.txt"]
    assert sorted(p.name for p in dups.glob("*].txt")) == ["b [pics_sub].txt", "c [pics_sub_deep].txt"]


@pytest.mark.parametrize("keep, name", [("newest", "c.txt"), ("shortest", "a.txt")])
def test_keep(run, pics, three, keep, name):
    run(pics, "--keep", keep)
    assert existing(three) == [name]


def test_dry_run_changes_no_files(run, pics, three, dups, hist):
    code, out, _ = run(pics, "--dry-run")
    assert code == 0 and "nothing changed" in out
    assert len(existing(three)) == 3
    assert [p for p in dups.glob("*") if not p.name.startswith("report_")] == []
    assert hist().list_runs()[0]["action"] == "scan"


def test_link_keeps_every_path(run, pics, three):
    code, out, _ = run(pics, "--link")
    assert code == 0 and "hard links" in out
    assert len(existing(three)) == 3
    assert len({p.stat().st_ino for p in three}) == 1


def test_settings_file_is_used_and_flags_override_it(run, pics, three, config):
    config(cli_action="link", keep="newest", write_report=False)
    run(pics, "--action", "move")
    assert existing(three) == ["c.txt"]


def test_report_can_be_turned_off(run, pics, three, dups, config):
    run(pics, "--dry-run")
    assert len(list(dups.glob("report_*.txt"))) == 1
    config(write_report=False)
    run(pics, "--dry-run")
    assert len(list(dups.glob("report_*.txt"))) == 1


def test_running_again_finds_nothing(run, pics, three):
    run(pics)
    code, out, _ = run(pics)
    assert code == 0 and "No duplicates found" in out


def test_dups_folder_inside_the_scanned_folder_is_skipped(run, pics, three, config):
    config(dups_dir=str(pics / "dups"))
    run(pics)
    _, out, _ = run(pics)
    assert "No duplicates found" in out


def test_dups_folder_is_skipped_even_when_asked_for(run, pics, three, dups):
    run(pics, "--quiet")
    before = sorted(p.name for p in dups.glob("*].txt"))
    run(dups, "--quiet")
    assert sorted(p.name for p in dups.glob("*].txt")) == before


def test_a_folder_inside_the_dups_folder_is_skipped_too(run, dups, make):
    make("old/a", base=dups), make("old/b", base=dups)
    _, out, err = run(dups / "old")
    assert "No duplicates found" in out and "dups folder is never scanned" in err
    assert (dups / "old" / "a").exists() and (dups / "old" / "b").exists()


def test_a_failed_move_is_reported_and_the_file_stays(run, pics, three, monkeypatch):
    def fail(*args):
        raise PermissionError(13, "in use")
    monkeypatch.setattr(dedup, "move_to_dups", fail)
    code, out, _ = run(pics)
    assert code == 1 and "2 failed" in out
    assert len(existing(three)) == 3


# --- history -------------------------------------------------------------------------------------

def test_restore_brings_everything_back(run, pics, three):
    run(pics)
    code, out, _ = run("--restore", "1")
    assert code == 0 and "Moved back 2" in out
    assert [p.stat().st_mtime for p in three] == [1000, 2000, 3000]
    assert "Nothing to undo" in run("--restore")[1]


def test_restore_separates_links_with_their_old_dates(run, pics, three):
    run(pics, "--link")
    run("--restore")
    assert len({p.stat().st_ino for p in three}) == 3
    assert [p.stat().st_mtime for p in three] == [1000, 2000, 3000]


def test_restore_leaves_a_file_whose_place_is_taken(run, pics, three, make):
    run(pics)
    make("sub/b.txt", "something new")
    code, out, _ = run("--restore")
    assert code == 1 and "original location is occupied" in out
    assert three[1].read_text() == "something new" and three[2].exists()


def test_recheck_scans_the_same_folders(run, pics, three, hist):
    run(pics)
    run("--restore")
    code, out, _ = run("--recheck", "1", "--dry-run")
    assert code == 0 and "2 duplicate file(s)" in out
    assert "recheck of #1" in hist().list_runs()[0]["note"]


def test_recheck_when_the_folder_is_gone(run, pics, make):
    make("only.txt")
    run(pics)
    (pics / "only.txt").unlink()
    pics.rmdir()
    code, _, err = run("--recheck", "1")
    assert code == 2 and "none of the selected" in err


def test_history_list_show_json_and_forget(run, pics, three):
    assert "History is empty" in run("--history")[1]
    run(pics)
    assert "2 moved, 2 restorable" in run("--history")[1]
    assert str(three[1]) in run("--show", "1")[1]
    assert json.loads(run("--show", "1", "--json")[1])["action"] == "move"
    assert len(json.loads(run("--history", "--json")[1])) == 1
    assert "Removed 1" in run("--forget", "1")[1]
    assert run("--show", "1")[0] == 2


# --- settings and mistakes -----------------------------------------------------------------------

def test_set_dups_dir_is_permanent(run, pics, three, tmp_path):
    assert run("--set-dups-dir", tmp_path / "elsewhere")[0] == 0
    run(pics)
    assert len(list((tmp_path / "elsewhere").glob("*].txt"))) == 2


def test_moves_can_be_undone_after_the_dups_folder_changes(run, pics, three, tmp_path):
    run(pics)
    run("--set-dups-dir", tmp_path / "elsewhere")
    run("--restore")
    assert len(existing(three)) == 3


def test_init_and_show_config(run, app_folder):
    assert run("--init-config")[0] == 0
    assert run("--init-config")[0] == 2
    assert str(app_folder) in run("--show-config")[1]


@pytest.mark.parametrize("args", [[], ["/no/such/folder"], ["--restore", "99"], ["--config", "/no/such.json", "x"], ["--keep", "best", "x"]])
def test_mistakes_exit_with_2_and_a_message(run, args):
    code, _, err = run(*args)
    assert code == 2 and "error" in err


# --- Ctrl+C partway through ----------------------------------------------------------------------

def ctrl_c_after_first(monkeypatch, module, name):
    """Press Ctrl+C just after the first file has been handled by module.name."""
    real, calls = getattr(module, name), []

    def wrapped(*args, **kw):
        result = real(*args, **kw)
        calls.append(args)
        if len(calls) == 1:
            signal.raise_signal(signal.SIGINT)
        return result
    monkeypatch.setattr(module, name, wrapped)


def run_interrupted(run, *args):
    try:
        return run(*args)
    except KeyboardInterrupt:
        pytest.fail("Ctrl+C ended the program before it saved what it had done")


@pytest.mark.parametrize("action, function", [("move", "move_to_dups"), ("link", "replace_with_hardlink")])
def test_ctrl_c_saves_the_files_already_done(run, pics, three, hist, monkeypatch, action, function):
    with monkeypatch.context() as patch:
        ctrl_c_after_first(patch, dedup, function)
        code, out, _ = run_interrupted(run, pics, "--action", action)
    assert code == 130 and "Stopped early" in out
    entry = hist().get_run(hist().list_runs()[0]["id"])
    assert len(entry["items"]) == 1 and "stopped early" in entry["note"]
    before = signal.getsignal(signal.SIGINT)
    assert before is signal.default_int_handler
    assert run("--restore")[0] == 0
    assert all(p.exists() for p in three)
    assert len({p.stat().st_ino for p in three}) == 3


def test_ctrl_c_during_restore_keeps_history_right(run, pics, three, monkeypatch):
    run(pics)
    with monkeypatch.context() as patch:
        ctrl_c_after_first(patch, dedup_history, "restore_move")
        code, out, _ = run_interrupted(run, "--restore")
    assert code == 130 and "Stopped early" in out
    code, out, _ = run("--restore")
    assert code == 0 and "not restored" not in out
    assert all(p.exists() for p in three)
