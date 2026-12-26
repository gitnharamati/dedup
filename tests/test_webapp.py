"""The web page's server: who may call it, and that it can't be talked into losing files."""

import json
import re
import threading
import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

import pytest

import dedup_history
import webapp


class Client:
    def __init__(self, port):
        self.port = port
        self.host = f"127.0.0.1:{port}"

    def call(self, method, url, body=None, token=webapp.TOKEN, host=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            headers = {"Host": host or self.host}
            if token:
                headers["X-Token"] = token
            data = body if isinstance(body, (str, bytes)) else json.dumps(body) if body is not None else None
            conn.request(method, url, data, headers)
            res = conn.getresponse()
            text = res.read().decode("utf-8")
            return res.status, json.loads(text) if "json" in res.getheader("Content-Type") else text
        finally:
            conn.close()

    def get(self, url, **kw):
        return self.call("GET", url, **kw)

    def post(self, url, body=None, **kw):
        return self.call("POST", url, {} if body is None else body, **kw)

    def wait(self):
        for _ in range(500):
            status = self.get("/api/status")[1]
            if status["state"] != "running":
                return status
            time.sleep(0.01)
        pytest.fail("the scan didn't finish")

    def scan(self, *folders):
        code, body = self.post("/api/scan", {"paths": [str(f) for f in folders]})
        assert code == 200, body
        assert self.wait()["state"] == "done"
        return self.get("/api/result")[1]


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(webapp, "APP", webapp.State())
    monkeypatch.setattr(webapp, "JOB", webapp.Job())
    webapp.APP.reload()
    server = ThreadingHTTPServer(("127.0.0.1", 0), webapp.Handler)
    client = Client(server.server_address[1])
    monkeypatch.setattr(webapp, "ALLOWED_HOSTS", {client.host})
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    yield client
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture
def two(make):
    return [make("a.txt", mtime=1000), make("b.txt", mtime=2000)]


# --- who may call it -----------------------------------------------------------------------------

@pytest.mark.parametrize("method, url", [("GET", "/api/status"), ("GET", "/api/result"), ("GET", "/api/history"),
                                         ("POST", "/api/scan"), ("POST", "/api/apply"), ("POST", "/api/config")])
@pytest.mark.parametrize("token", [None, "wrong"])
def test_every_call_needs_the_token(web, method, url, token):
    assert web.call(method, url, {} if method == "POST" else None, token=token)[0] == 403


def test_other_host_names_are_refused(web):
    assert web.get("/", host="evil.example")[0] == 403
    assert web.post("/api/scan", host="evil.example")[0] == 403


def test_page_gets_its_token(web):
    code, page = web.get("/", token=None)
    assert code == 200 and webapp.TOKEN in page and "__CONFIG__" not in page


def test_every_address_the_page_calls_exists(web):
    page = webapp.HTML_FILE.read_text(encoding="utf-8")
    source = (webapp.APP_ROOT / "webapp.py").read_text(encoding="utf-8")
    urls = set(re.findall(r"""['"`](/api/[\w./]+)""", page))
    assert urls
    assert [u for u in urls if u not in source] == []


def test_bad_requests(web):
    assert web.get("/api/nope")[0] == 404
    assert web.post("/api/nope")[0] == 404
    assert web.post("/api/scan", "{not json")[0] == 400
    assert web.post("/api/scan", "[1]")[0] == 400
    assert web.post("/api/scan", {"paths": ["/no/such/folder"]})[0] == 400
    assert web.post("/api/scan", {"paths": []})[0] == 400


# --- acting on files -----------------------------------------------------------------------------

def test_delete(web, pics, two):
    web.scan(pics)
    code, res = web.post("/api/apply", {"paths": [str(two[1])], "mode": "delete"})
    assert code == 200 and res["results"][0]["ok"] and res["groups"] == []
    assert two[0].exists() and not two[1].exists()


def test_move_then_restore(web, pics, two):
    web.scan(pics)
    _, res = web.post("/api/apply", {"paths": [str(two[1])], "mode": "move"})
    assert not two[1].exists()
    code, undone = web.post("/api/history/restore", {"ids": [res["history_id"]]})
    assert code == 200 and undone["restored"] == 1 and two[1].exists()


def test_link(web, pics, two):
    web.scan(pics)
    web.post("/api/apply", {"paths": [str(two[1])], "mode": "link"})
    assert two[0].stat().st_ino == two[1].stat().st_ino


@pytest.mark.parametrize("mode", ["delete", "move", "link"])
def test_refuses_to_take_every_copy(web, pics, two, mode):
    web.scan(pics)
    code, res = web.post("/api/apply", {"paths": [str(p) for p in two], "mode": mode})
    assert code == 400 and "every copy" in res["error"]
    assert all(p.exists() for p in two)


def test_refuses_files_that_werent_in_the_scan(web, pics, two, make):
    other = make("other.txt", "not a duplicate")
    web.scan(pics)
    code, _ = web.post("/api/apply", {"paths": [str(two[1]), str(other)], "mode": "delete"})
    assert code == 400 and other.exists() and two[1].exists()


def test_refuses_when_the_kept_copy_is_gone(web, pics, two):
    web.scan(pics)
    two[0].unlink()
    code, res = web.post("/api/apply", {"paths": [str(two[1])], "mode": "delete"})
    assert code == 400 and "Rescan" in res["error"] and two[1].exists()


def test_skips_a_file_that_changed_since_the_scan(web, pics, two):
    web.scan(pics)
    two[1].write_text("edited since, so it is longer now")
    _, res = web.post("/api/apply", {"paths": [str(two[1])], "mode": "delete"})
    assert "changed since the scan" in res["results"][0]["error"] and two[1].exists()


def test_refuses_when_the_kept_copy_was_edited_to_the_same_size(web, pics, two):
    web.scan(pics)
    two[0].write_text("SAME CONTENT")
    web.post("/api/apply", {"paths": [str(two[1])], "mode": "delete"})
    assert two[1].exists()


@pytest.mark.parametrize("mode", ["delete", "move", "link"])
def test_skips_a_file_edited_to_the_same_size(web, pics, two, mode):
    web.scan(pics)
    two[1].write_text("SAME CONTENT")
    _, res = web.post("/api/apply", {"paths": [str(two[1])], "mode": mode})
    assert "changed since the scan" in res["results"][0]["error"]
    assert two[1].read_text() == "SAME CONTENT"


def test_links_to_a_kept_copy_that_is_unchanged(web, pics, two, make):
    third = make("c.txt", mtime=3000)
    web.scan(pics)
    two[0].write_text("SAME CONTENT")
    web.post("/api/apply", {"paths": [str(third)], "mode": "link"})
    assert third.stat().st_ino == two[1].stat().st_ino != two[0].stat().st_ino


def test_a_file_that_is_already_gone_is_reported(web, pics, two):
    web.scan(pics)
    two[1].unlink()
    _, res = web.post("/api/apply", {"paths": [str(two[1])], "mode": "delete"})
    assert "no longer exists" in res["results"][0]["error"] and res["groups"] == []


def test_a_failed_action_is_recorded_and_the_file_stays(web, pics, two, hist, monkeypatch):
    def fail(path):
        raise PermissionError(13, "in use")
    monkeypatch.setattr(webapp, "delete_file", fail)
    web.scan(pics)
    _, res = web.post("/api/apply", {"paths": [str(two[1])], "mode": "delete"})
    assert res["results"] == [{"path": str(two[1]), "ok": False, "error": "in use"}]
    assert two[1].exists() and len(res["groups"]) == 1
    item = hist().get_run(res["history_id"])["items"][0]
    assert (item["status"], item["error"], item["mtime"]) == ("failed", "in use", 2000)
    assert item["mode"] is not None


def test_nothing_to_act_on(web, pics, two):
    assert web.post("/api/apply", {"paths": [str(two[1])]})[0] == 400     # no scan yet
    web.scan(pics)
    assert web.post("/api/apply", {"paths": []})[0] == 400


# --- scan, settings, history ---------------------------------------------------------------------

def test_second_scan_waits_for_the_first(web, pics):
    webapp.JOB.state = "running"
    assert web.post("/api/scan", {"paths": [str(pics)]})[0] == 409
    assert web.post("/api/history/restore", {"ids": "all"})[0] == 409


def test_an_error_in_the_scan_reaches_the_page(web, pics, monkeypatch):
    def fail(*args, **kw):
        raise RuntimeError("boom")
    monkeypatch.setattr(webapp, "find_duplicates", fail)
    web.post("/api/scan", {"paths": [str(pics)]})
    status = web.wait()
    assert status["state"] == "error" and "boom" in status["error"]


def test_report_download(web, pics, two):
    assert web.get("/api/report.txt")[0] == 404
    web.scan(pics)
    assert str(two[1]) in web.get("/api/report.txt")[1]


def test_settings_are_saved_and_used(web, app_folder):
    code, res = web.post("/api/config", {"values": {"keep": "newest"}})
    assert code == 200 and res["values"]["keep"] == "newest"
    assert json.loads((app_folder / "config.json").read_text(encoding="utf-8")) == {"keep": "newest"}


@pytest.mark.parametrize("values", [{"web_host": "0.0.0.0"}, {"history_file": "x.db"}, {"keep": "best"}])
def test_settings_the_page_may_not_change(web, app_folder, values):
    assert web.post("/api/config", {"values": values})[0] == 400
    assert not (app_folder / "config.json").exists()


def test_recheck_lists_folders_that_are_gone(web, pics, two, tmp_path):
    gone = tmp_path / "gone"
    gone.mkdir()
    web.scan(pics, gone)
    gone.rmdir()
    code, res = web.post("/api/history/recheck", {"ids": "all"})
    assert code == 200 and res["roots"] == [str(pics)] and res["missing"] == [str(gone)]
    web.wait()


def test_history_recheck_and_forget(web, pics, two):
    web.scan(pics)
    runs = web.get("/api/history")[1]["runs"]
    assert web.get(f"/api/history/{runs[0]['id']}")[1]["roots"] == [str(pics)]
    assert web.get("/api/history/999")[0] == 404
    assert web.post("/api/history/recheck", {"ids": [runs[0]["id"]]})[0] == 200
    web.wait()
    assert web.post("/api/history/forget", {"ids": "all"})[1] == {"removed": 2}
    assert web.post("/api/history/forget", {"ids": []})[0] == 400


# --- stopping the server -------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["move", "restore"])
def test_stopping_the_server_waits_for_files_being_handled(web, pics, two, hist, monkeypatch, mode):
    web.scan(pics)
    call = "/api/apply", {"paths": [str(two[1])], "mode": "move"}
    module, name = webapp, "move_to_dups"
    if mode == "restore":
        web.post(*call)
        call = "/api/history/restore", {"ids": "all"}
        module, name = dedup_history, "restore_move"
    real, started, go_on = getattr(module, name), threading.Event(), threading.Event()

    def slow(*args):
        started.set()
        go_on.wait(5)
        return real(*args)
    monkeypatch.setattr(module, name, slow)
    request = threading.Thread(target=web.post, args=call)
    request.start()
    assert started.wait(5)
    stopping = threading.Thread(target=webapp.wait_for_actions)
    stopping.start()
    stopping.join(0.2)
    assert stopping.is_alive()
    go_on.set()
    stopping.join(5)
    assert not stopping.is_alive()
    assert hist().list_runs()[0]["action"] == mode
    request.join()
