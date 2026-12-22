"""History: run numbers, undoing, and the import of the old manifest."""

import csv
import os
import time

import pytest

from dedup_history import parse_ids


# --- run numbers ---------------------------------------------------------------------------------

@pytest.mark.parametrize("tokens, expected", [
    (["all"], [1, 2, 3, 5]), (["3"], [3]), (["#3"], [3]), (["5,1"], [1, 5]), (["2-5"], [2, 3, 5]),
    (["5-2"], [2, 3, 5]), (["1", "2,3"], [1, 2, 3]), (["2", "2"], [2]),
])
def test_run_numbers(tokens, expected):
    assert parse_ids(tokens, [5, 3, 2, 1]) == expected


@pytest.mark.parametrize("bad, message", [("x", "not a run number"), ("3-", "not a run number"), ("4", "No history entry #4")])
def test_bad_run_numbers(bad, message):
    with pytest.raises(ValueError, match=message):
        parse_ids([bad], [1, 2, 3, 5])


# --- recording -----------------------------------------------------------------------------------

def test_runs_are_kept_between_sessions(hist):
    run_id = hist().add_run("cli", "scan", ["/x"], {"keep": "oldest"}, {"sets": 1}, note="hello")
    run = hist().get_run(run_id)
    assert (run["roots"], run["settings"], run["summary"], run["note"]) == (["/x"], {"keep": "oldest"}, {"sets": 1}, "hello")


def test_newest_first_with_a_limit(hist):
    h = hist()
    ids = [h.add_run("cli", "scan", ["/x"]) for _ in range(3)]
    assert [r["id"] for r in h.list_runs()] == ids[::-1]
    assert [r["id"] for r in h.list_runs(1)] == ids[-1:]


def test_forget_removes_the_run_and_its_files_only(hist):
    h = hist()
    item = {"path": "/x/a", "action": "delete", "status": "deleted"}
    a, b = h.add_run("web", "delete", ["/x"], items=[item]), h.add_run("web", "delete", ["/x"], items=[item])
    assert h.forget([a]) == 1
    assert h.get_run(a) is None and len(h.get_run(b)["items"]) == 1
    assert h.add_run("cli", "scan", ["/x"]) > b            # numbers are never reused


def test_roots_of_several_runs_without_repeats(hist):
    h = hist()
    a, b = h.add_run("cli", "scan", ["/x", "/y"]), h.add_run("cli", "scan", ["/y", "/z"])
    assert h.roots_for([a, b]) == ["/x", "/y", "/z"]


# --- undo ----------------------------------------------------------------------------------------

def test_deleted_files_are_counted_not_restored(hist):
    h = hist()
    run_id = h.add_run("web", "delete", ["/x"], items=[{"path": "/x/a", "action": "delete", "status": "deleted"}])
    res = h.restore([run_id])
    assert (res["restored"], res["skipped_deleted"], res["run_id"]) == (0, 1, None)


def test_one_problem_doesnt_stop_the_rest(run, pics, make, hist, dups):
    make("a", mtime=1), make("b", mtime=2), make("c", mtime=3)
    run(pics, "--quiet")
    os.remove(next(dups.glob("b *")))
    res = hist().restore([1])
    assert res["restored"] == 1
    assert "no longer in the dups folder" in res["problems"][0]
    assert (pics / "c").exists()


def test_restored_link_gets_its_own_date_back_after_the_kept_copy_is_gone(run, pics, make, hist):
    keeper, linked = make("a", mtime=1000), make("b", mtime=2000)
    run(pics, "--link", "--quiet")
    keeper.unlink()
    hist().restore([1])
    assert linked.stat().st_mtime == 2000


def test_file_saved_again_after_linking_keeps_its_new_date(run, pics, make, hist):
    keeper, linked = make("a", mtime=1000), make("b", mtime=2000)
    run(pics, "--link", "--quiet")
    keeper.unlink()
    later = time.time() + 60
    linked.write_text("new work")
    os.utime(linked, (later, later))
    hist().restore([1])
    assert linked.read_text() == "new work"
    assert linked.stat().st_mtime == pytest.approx(later, abs=1)


# --- old manifest --------------------------------------------------------------------------------

def test_old_manifest_is_imported_once(dups, make, hist):
    moved = make("a [x].txt", base=dups)
    with open(dups / "manifest.csv", "w", newline="", encoding="utf-8") as fh:
        rows = csv.writer(fh)
        rows.writerow(["original_path", "dups_path"])
        rows.writerow(["/x/a.txt", str(moved)])
        rows.writerow(["/x/b.txt", str(dups / "gone.txt")])
    assert len(hist().list_runs()) == 1
    assert len(hist().list_runs()) == 1
    assert [i["status"] for i in hist().get_run(1)["items"]] == ["moved", "missing"]
