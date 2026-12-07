import os

import pytest
from fastapi.testclient import TestClient

from sorter.server import create_app


class FakeShell:
    def __init__(self):
        self.calls = []
        self.picked = r"C:\picked"

    def open_file(self, p):
        self.calls.append(("open", p))

    def reveal(self, p):
        self.calls.append(("reveal", p))

    def properties(self, p):
        self.calls.append(("properties", p))

    def pick_folder(self, initial=None):
        self.calls.append(("pick", initial))
        return self.picked


@pytest.fixture
def shell():
    return FakeShell()


@pytest.fixture
def web_dir(tmp_path):
    d = tmp_path / "web"
    d.mkdir()
    (d / "index.html").write_text("<html></html>", encoding="utf-8")
    return str(d)


ORIGIN = "http://127.0.0.1:8765"  # страница, отданная этим сервером (порт по умолчанию)


@pytest.fixture
def make_client(tmp_path, web_dir, shell):
    def _make(start_scanner=False, headers=None):
        app = create_app(str(tmp_path / "state.db"), web_dir, shell=shell, start_scanner=start_scanner)
        return TestClient(app, headers={"origin": ORIGIN} if headers is None else headers)

    return _make


@pytest.fixture
def client(make_client):
    with make_client() as c:
        yield c


def recv_type(ws, typ):
    for _ in range(20):
        m = ws.receive_json()
        if m["type"] == typ:
            return m
    raise AssertionError(f"нет сообщения {typ}")


def set_paths(ws, req, **fields):
    """settings.set с путями; если идёт стартовый скан — повторить, пока не примут."""
    import time
    for _ in range(200):
        ws.send_json({"type": "settings.set", "req": req, **fields})
        while True:
            m = ws.receive_json()
            if m.get("req") == req and m["type"] in ("ack", "error"):
                break
        if m["type"] == "ack":
            return m
        assert m["message"] == "Идёт сканирование, подождите", m
        time.sleep(0.05)
    raise AssertionError("скан не закончился")


def connect(client):
    ws = client.websocket_connect("/ws")
    ws.__enter__()
    snap = ws.receive_json()
    assert snap["type"] == "snapshot"
    return ws, snap


def preview_token(ws, req=90):
    ws.send_json({"type": "apply.preview", "req": req})
    return recv_type(ws, "apply_preview")["token"]


def test_snapshot_on_connect(client):
    ws, snap = connect(client)
    try:
        assert set(snap) >= {"type", "settings", "groups", "files", "tags", "links", "scan"}
        assert snap["scan"] == {"running": False, "scanned": 0}
        assert [g["kind"] for g in snap["groups"]] == ["trash"]
    finally:
        ws.__exit__(None, None, None)


def test_mutation_acks_and_broadcasts_patch(client):
    a, _ = connect(client)
    b, _ = connect(client)
    try:
        a.send_json({"type": "group.create", "req": 7, "parent_id": None, "name": "Док", "x": 1, "y": 2})
        ack = recv_type(a, "ack")
        assert ack["req"] == 7
        pa = recv_type(a, "patch")
        pb = recv_type(b, "patch")
        assert pa == pb
        g = pb["upsert"]["groups"][0]
        assert g["name"] == "Док" and g["x"] == 1
    finally:
        a.__exit__(None, None, None)
        b.__exit__(None, None, None)


def test_validation_error_returned(client):
    ws, _ = connect(client)
    try:
        ws.send_json({"type": "group.create", "req": 1, "parent_id": None, "name": "a/b", "x": 0, "y": 0})
        err = recv_type(ws, "error")
        assert err["req"] == 1 and "символ" in err["message"]
        ws.send_json({"type": "files.assign", "req": 2, "file_ids": [1], "group_id": 999})
        err = recv_type(ws, "error")
        assert err["req"] == 2
        ws.send_json({"type": "link.create", "req": 3, "target_group_id": 998, "container_group_id": 999})
        assert recv_type(ws, "error")["req"] == 3
        ws.send_json({"type": "nope", "req": 4})
        assert recv_type(ws, "error")["req"] == 4
    finally:
        ws.__exit__(None, None, None)


def test_source_inside_destination_rejected(client, tmp_path):
    dest = str(tmp_path / "dest")
    ws, _ = connect(client)
    try:
        for sources in ([dest], [os.path.join(dest, "inner")]):
            ws.send_json({"type": "settings.set", "req": 1, "sources": sources, "destination": dest})
            err = recv_type(ws, "error")
            assert err["message"] == "Источник не может находиться внутри папки назначения"
        ws.send_json({"type": "settings.set", "req": 2, "destination": dest, "sources": [str(tmp_path / "src")]})
        assert recv_type(ws, "ack")["req"] == 2
        patch = recv_type(ws, "patch")
        assert patch["settings"]["destination"] == dest
    finally:
        ws.__exit__(None, None, None)


def test_preview_summary(client, tmp_path):
    ws, _ = connect(client)
    try:
        ws.send_json({"type": "apply.preview", "req": 1})
        assert recv_type(ws, "error")["message"] == "Не выбрана папка назначения"
        ws.send_json({"type": "settings.set", "destination": str(tmp_path / "dest")})
        recv_type(ws, "patch")
        ws.send_json({"type": "apply.preview", "req": 2})
        prev = recv_type(ws, "apply_preview")
        assert prev["summary"] == {"moves": 0, "dirs": 0, "to_trash": 0, "to_unsorted": 0, "links": 0, "rmdirs": 0, "renames": 0, "renames_skipped": 0, "skipped_dirs": 0}
    finally:
        ws.__exit__(None, None, None)


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.text == "sorter"
    assert client.get("/").status_code == 200


def test_tag_flow_and_delete_patch(client):
    ws, _ = connect(client)
    try:
        ws.send_json({"type": "tag.create", "name": "т"})
        tag = recv_type(ws, "patch")["upsert"]["tags"][0]
        ws.send_json({"type": "group.create", "parent_id": None, "name": "Г", "x": 0, "y": 0})
        gid = recv_type(ws, "patch")["upsert"]["groups"][0]["id"]
        ws.send_json({"type": "tag.attach", "tag_id": tag["id"], "target": "group", "ids": [gid]})
        assert recv_type(ws, "patch")["upsert"]["groups"][0]["tags"] == [tag["id"]]
        ws.send_json({"type": "tag.delete", "id": tag["id"]})
        p = recv_type(ws, "patch")
        assert p["remove"]["tags"] == [tag["id"]]
        assert p["upsert"]["groups"][0]["tags"] == []
    finally:
        ws.__exit__(None, None, None)


def test_links_and_trash(client):
    ws, _ = connect(client)
    try:
        ids = []
        for n in "АБ":
            ws.send_json({"type": "group.create", "parent_id": None, "name": n, "x": 0, "y": 0})
            ids.append(recv_type(ws, "patch")["upsert"]["groups"][0]["id"])
        ws.send_json({"type": "link.create", "target_group_id": ids[0], "container_group_id": ids[1]})
        link = recv_type(ws, "patch")["upsert"]["links"][0]
        ws.send_json({"type": "link.delete", "id": link["id"]})
        assert recv_type(ws, "patch")["remove"]["links"] == [link["id"]]
    finally:
        ws.__exit__(None, None, None)


def test_scan_apply_and_shell(make_client, shell, tmp_path):
    src = tmp_path / "src"
    dest = tmp_path / "dest"
    src.mkdir()
    dest.mkdir()
    (src / "a.txt").write_text("x", encoding="utf-8")
    with make_client(start_scanner=True) as c:
        ws, _ = connect(c)
        try:
            set_paths(ws, 1, sources=[str(src)], destination=str(dest))
            snap = recv_type(ws, "snapshot")
            while not snap["files"]:
                ws.send_json({"type": "scan.now"})
                snap = recv_type(ws, "snapshot")
            fid = snap["files"][0]["id"]
            ws.send_json({"type": "group.create", "parent_id": None, "name": "Г", "x": 0, "y": 0})
            gid = recv_type(ws, "patch")["upsert"]["groups"][0]["id"]
            ws.send_json({"type": "files.assign", "file_ids": [fid], "group_id": gid})
            assert recv_type(ws, "patch")["upsert"]["files"][0]["group_id"] == gid

            ws.send_json({"type": "shell.reveal", "req": 5, "file_id": fid})
            assert recv_type(ws, "ack")["req"] == 5
            assert shell.calls[-1] == ("reveal", str(src / "a.txt"))
            ws.send_json({"type": "shell.pick_folder", "req": 6})
            picked = recv_type(ws, "picked")
            assert picked["req"] == 6 and picked["path"] == r"C:\picked"

            ws.send_json({"type": "apply.run", "req": 9, "token": preview_token(ws)})
            res = recv_type(ws, "apply_result")
            assert res["failed"] == [] and res["done"] >= 1 and res["moved_dirs"] == 0
            recv_type(ws, "snapshot")
            assert (dest / "Г" / "a.txt").exists() and not (src / "a.txt").exists()
        finally:
            ws.__exit__(None, None, None)


def test_removed_source_leaves_no_records_after_apply(make_client, shell, tmp_path):
    """Применить (остаток уезжает в «Не распределённое») -> убрать источник: записей этого источника нет."""
    src = tmp_path / "src"
    dest = tmp_path / "dest"
    src.mkdir()
    dest.mkdir()
    (src / "a.txt").write_text("x", encoding="utf-8")
    (src / "b.txt").write_text("y", encoding="utf-8")
    with make_client(start_scanner=True) as c:
        ws, _ = connect(c)
        try:
            set_paths(ws, 1, sources=[str(src)], destination=str(dest))
            snap = recv_type(ws, "snapshot")
            while len(snap["files"]) < 2:
                ws.send_json({"type": "scan.now"})
                snap = recv_type(ws, "snapshot")
            ws.send_json({"type": "apply.run", "req": 9, "token": preview_token(ws)})
            res = recv_type(ws, "apply_result")
            assert res["failed"] == []
            recv_type(ws, "snapshot")
            assert (dest / "Не распределённое" / "a.txt").exists()
            set_paths(ws, 3, sources=[])
            conn = c.app.state.hub.conn
            rows = [r[0] for r in conn.execute("SELECT source_root FROM files")]
            assert str(src) not in rows
            assert all(r != str(src) for r in rows)
        finally:
            ws.__exit__(None, None, None)


# ---------- ревью: доп. сценарии ----------

import threading

from sorter import applier, db, main as main_module, scanner
from sorter.planner import Op, Plan


def test_scan_failure_broadcasts_error(make_client, monkeypatch):
    connected = threading.Event()

    def boom(*a, **k):
        # сбой только после подключения клиента: иначе ошибка рассылается в пустоту
        assert connected.wait(10)
        raise RuntimeError("шара недоступна")

    monkeypatch.setattr(scanner, "scan", boom)
    with make_client(start_scanner=True) as c:
        ws, _ = connect(c)
        connected.set()
        try:
            err = recv_type(ws, "error")
            assert err["message"] == "Ошибка сканирования: шара недоступна"
            assert "req" not in err
        finally:
            ws.__exit__(None, None, None)


def test_apply_rejected_while_scanning(make_client, monkeypatch, tmp_path):
    started, release = threading.Event(), threading.Event()

    def slow(*a, **k):
        started.set()
        release.wait(10)
        return scanner.ScanResult()

    monkeypatch.setattr(scanner, "scan", slow)
    with make_client(start_scanner=True) as c:
        ws, _ = connect(c)
        try:
            assert started.wait(10)
            assert c.app.state.hub.scan_running
            for t in ("apply.run", "apply.resume"):
                ws.send_json({"type": t, "req": 3, "run_id": 1})
                err = recv_type(ws, "error")
                assert err["message"] == "Идёт сканирование, подождите" and err["req"] == 3
        finally:
            release.set()
            ws.__exit__(None, None, None)


def test_paths_change_rejected_while_scanning(make_client, monkeypatch, tmp_path):
    """Смена источников/назначения во время скана отклоняется: иначе скан
    вставит заново записи только что убранного источника (гонка)."""
    started, release = threading.Event(), threading.Event()

    def slow(*a, **k):
        started.set()
        release.wait(10)
        return scanner.ScanResult()

    monkeypatch.setattr(scanner, "scan", slow)
    with make_client(start_scanner=True) as c:
        ws, _ = connect(c)
        try:
            assert started.wait(10)
            before = c.app.state.hub.state.get_settings()
            for i, fields in enumerate(({"sources": [str(tmp_path / "s")]},
                                        {"destination": str(tmp_path / "d")}), start=10):
                ws.send_json({"type": "settings.set", "req": i, **fields})
                while True:  # ответ на этот запрос: ack или error
                    reply = ws.receive_json()
                    if reply.get("req") == i and reply["type"] in ("ack", "error"):
                        break
                assert reply["type"] == "error", reply
                assert reply["message"] == "Идёт сканирование, подождите"
            after = c.app.state.hub.state.get_settings()
            assert after["sources"] == before["sources"]
            assert after["destination"] == before["destination"]
            # прочие настройки во время скана менять можно
            ws.send_json({"type": "settings.set", "req": 20, "theme": "light"})
            assert recv_type(ws, "ack")["req"] == 20
        finally:
            release.set()
            ws.__exit__(None, None, None)


def test_mutation_rejected_during_apply(make_client, monkeypatch, tmp_path):
    started, release = threading.Event(), threading.Event()
    real = applier.execute

    def slow_execute(*a, **k):
        started.set()
        release.wait(10)
        return real(*a, **k)

    monkeypatch.setattr(applier, "execute", slow_execute)
    with make_client() as c:
        a, _ = connect(c)
        b, _ = connect(c)
        try:
            a.send_json({"type": "settings.set", "destination": str(tmp_path / "dest")})
            recv_type(a, "patch")
            a.send_json({"type": "apply.run", "req": 1, "token": preview_token(a)})
            assert started.wait(10)
            b.send_json({"type": "group.create", "req": 2, "parent_id": None, "name": "Х", "x": 0, "y": 0})
            err = recv_type(b, "error")
            assert err["message"] == "Идёт применение" and err["req"] == 2
            release.set()
            assert recv_type(a, "apply_result")["failed"] == []
        finally:
            release.set()
            a.__exit__(None, None, None)
            b.__exit__(None, None, None)


def test_resume_available_and_resume(make_client, tmp_path):
    conn = db.connect(str(tmp_path / "state.db"))
    run_id = applier.start_run(conn, Plan(ops=[Op("rmdir", None, str(tmp_path / "nope"))]))
    conn.close()
    with make_client() as c:
        with c.websocket_connect("/ws") as ws:
            assert ws.receive_json()["type"] == "snapshot"
            ra = ws.receive_json()
            assert ra == {"type": "resume_available", "run_id": run_id, "remaining": 1}
            ws.send_json({"type": "apply.resume", "req": 4, "run_id": run_id})
            assert recv_type(ws, "ack")["req"] == 4
            assert recv_type(ws, "apply_result")["failed"] == []
            recv_type(ws, "snapshot")
            ws.send_json({"type": "apply.resume", "req": 5, "run_id": run_id})
            assert "не найдено" in recv_type(ws, "error")["message"]
        with c.websocket_connect("/ws") as ws2:
            ws2.receive_json()
            ws2.send_json({"type": "ping-no-resume"})
            assert recv_type(ws2, "error")  # resume_available больше не приходит
            assert applier.pending_run(c.app.state.hub.conn) is None


def test_shell_open_and_properties(client, shell, add_file_server):
    ws, _ = connect(client)
    try:
        fid, path = add_file_server
        # файл добавлен после подключения: сервер читает БД на каждый запрос
        ws.send_json({"type": "shell.open", "req": 1, "file_id": fid})
        assert recv_type(ws, "ack")["req"] == 1
        ws.send_json({"type": "shell.properties", "req": 2, "file_id": fid})
        assert recv_type(ws, "ack")["req"] == 2
        assert shell.calls == [("open", path), ("properties", path)]
        ws.send_json({"type": "shell.open", "req": 3, "file_id": 12345})
        assert recv_type(ws, "error")["req"] == 3
    finally:
        ws.__exit__(None, None, None)


@pytest.fixture
def add_file_server(client):
    conn = client.app.state.hub.conn
    cur = conn.execute(
        "INSERT INTO files(path, source_root, rel_path, name, ext, size, mtime_ns) VALUES (?,?,?,?,?,?,?)",
        (r"C:\s\f.txt", r"C:\s", "f.txt", "f.txt", "txt", 1, 1),
    )
    conn.commit()
    return cur.lastrowid, r"C:\s\f.txt"


def test_running_instance(monkeypatch):
    class Resp:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return self.body

    monkeypatch.setattr(main_module.urllib.request, "urlopen", lambda *a, **k: Resp(b"sorter"))
    assert main_module.running_instance() is True
    monkeypatch.setattr(main_module.urllib.request, "urlopen", lambda *a, **k: Resp(b"other"))
    assert main_module.running_instance() is False

    def refuse(*a, **k):
        raise OSError("refused")

    monkeypatch.setattr(main_module.urllib.request, "urlopen", refuse)
    assert main_module.running_instance() is False


# ---------- ревью задачи 13: токен плана, сбои применения, отказ от прерванного запуска ----------


def _setup_one_file(ws, src, dest):
    set_paths(ws, 1, sources=[str(src)], destination=str(dest))
    snap = recv_type(ws, "snapshot")
    while not snap["files"]:
        ws.send_json({"type": "scan.now"})
        snap = recv_type(ws, "snapshot")
    ws.send_json({"type": "group.create", "parent_id": None, "name": "Г", "x": 0, "y": 0})
    gid = recv_type(ws, "patch")["upsert"]["groups"][0]["id"]
    return snap["files"][0]["id"], gid


def test_apply_run_requires_token_and_detects_changed_plan(make_client, tmp_path):
    src, dest = tmp_path / "src", tmp_path / "dest"
    src.mkdir()
    dest.mkdir()
    (src / "a.txt").write_text("x", encoding="utf-8")
    with make_client(start_scanner=True) as c:
        ws, _ = connect(c)
        try:
            fid, gid = _setup_one_file(ws, src, dest)
            # без токена — ошибка, диск не тронут
            ws.send_json({"type": "apply.run", "req": 5})
            err = recv_type(ws, "error")
            assert err["req"] == 5 and "токен" in err["message"]
            assert (src / "a.txt").exists()
            # предпросмотр -> состояние меняется (другая вкладка/скан) -> запуск со старым токеном отклонён
            old = preview_token(ws)
            ws.send_json({"type": "files.assign", "file_ids": [fid], "group_id": gid})
            recv_type(ws, "patch")
            ws.send_json({"type": "apply.run", "req": 6, "token": old})
            err = recv_type(ws, "error")
            assert err["req"] == 6 and err["message"] == "План изменился — проверьте ещё раз"
            assert (src / "a.txt").exists() and not (dest / "Г").exists()
            assert c.app.state.hub.applying is False
            # свежий токен проходит
            ws.send_json({"type": "apply.run", "req": 7, "token": preview_token(ws)})
            assert recv_type(ws, "apply_result")["done"] >= 1
            assert (dest / "Г" / "a.txt").exists()
        finally:
            ws.__exit__(None, None, None)


def test_apply_failure_always_answers_with_error(make_client, monkeypatch, tmp_path):
    src, dest = tmp_path / "src", tmp_path / "dest"
    src.mkdir()
    dest.mkdir()
    (src / "a.txt").write_text("x", encoding="utf-8")

    def boom(*a, **k):
        raise RuntimeError("сбой диска")

    with make_client(start_scanner=True) as c:
        ws, _ = connect(c)
        try:
            fid, gid = _setup_one_file(ws, src, dest)
            ws.send_json({"type": "files.assign", "file_ids": [fid], "group_id": gid})
            recv_type(ws, "patch")
            monkeypatch.setattr(applier, "execute", boom)
            ws.send_json({"type": "apply.run", "req": 8, "token": preview_token(ws)})
            res = recv_type(ws, "apply_result")
            assert res["error"] == "Ошибка применения: сбой диска"
            assert res["done"] == 0 and res["failed"] == []
            recv_type(ws, "snapshot")
            assert c.app.state.hub.applying is False
            assert (src / "a.txt").exists()
        finally:
            ws.__exit__(None, None, None)


def test_pending_run_blocks_apply_and_can_be_abandoned(make_client, tmp_path):
    conn = db.connect(str(tmp_path / "state.db"))
    run_id = applier.start_run(conn, Plan(ops=[Op("rmdir", None, str(tmp_path / "nope"))]))
    conn.close()
    with make_client() as c:
        with c.websocket_connect("/ws") as ws:
            assert ws.receive_json()["type"] == "snapshot"
            assert ws.receive_json()["type"] == "resume_available"
            ws.send_json({"type": "settings.set", "destination": str(tmp_path / "dest")})
            recv_type(ws, "patch")
            ws.send_json({"type": "apply.run", "req": 3, "token": preview_token(ws)})
            err = recv_type(ws, "error")
            assert err["message"] == "Сначала продолжите или отмените прерванное применение"
            ws.send_json({"type": "apply.abandon", "req": 4, "run_id": run_id + 100})
            assert "не найдено" in recv_type(ws, "error")["message"]
            ws.send_json({"type": "apply.abandon", "req": 5, "run_id": run_id})
            assert recv_type(ws, "ack")["req"] == 5
            assert recv_type(ws, "apply_abandoned")["run_id"] == run_id
            assert applier.pending_run(c.app.state.hub.conn) is None
            ws.send_json({"type": "apply.resume", "req": 6, "run_id": run_id})
            assert "не найдено" in recv_type(ws, "error")["message"]
            ws.send_json({"type": "apply.run", "req": 7, "token": preview_token(ws)})
            recv_type(ws, "ack")  # теперь запуск разрешён
        with c.websocket_connect("/ws") as ws2:
            ws2.receive_json()
            ws2.send_json({"type": "nothing"})
            assert recv_type(ws2, "error")  # resume_available не приходит


# ---------- финальное ревью ----------


def _wait_scan_done(ws):
    """Ждёт scan_progress running=False после запроса; возвращает пропущенные сообщения."""
    seen = []
    for _ in range(50):
        m = ws.receive_json()
        seen.append(m)
        if m["type"] == "scan_progress" and not m["running"]:
            return seen
    raise AssertionError("скан не закончился")


def test_destination_change_after_apply_keeps_labels_and_moves_to_new_dest(make_client, tmp_path):
    src, d1, d2 = tmp_path / "src", tmp_path / "d1", tmp_path / "d2"
    for d in (src, d1, d2):
        d.mkdir()
    (src / "a.txt").write_text("x", encoding="utf-8")
    with make_client(start_scanner=True) as c:
        ws, _ = connect(c)
        try:
            fid, gid = _setup_one_file(ws, src, d1)
            ws.send_json({"type": "files.assign", "file_ids": [fid], "group_id": gid})
            recv_type(ws, "patch")
            ws.send_json({"type": "apply.run", "req": 2, "token": preview_token(ws)})
            assert recv_type(ws, "apply_result")["failed"] == []
            recv_type(ws, "snapshot")
            assert (d1 / "Г" / "a.txt").exists()

            set_paths(ws, 3, destination=str(d2))
            _wait_scan_done(ws)
            files = c.app.state.hub.state.file_dicts()
            assert [(f["id"], f["group_id"]) for f in files] == [(fid, gid)]

            ws.send_json({"type": "apply.preview", "req": 4})
            assert recv_type(ws, "apply_preview")["summary"]["moves"] == 1
            ws.send_json({"type": "apply.run", "req": 5, "token": preview_token(ws)})
            assert recv_type(ws, "apply_result")["failed"] == []
            assert (d2 / "Г" / "a.txt").exists() and not (d1 / "Г" / "a.txt").exists()
        finally:
            ws.__exit__(None, None, None)


def test_scan_brake_broadcasts_error(make_client, monkeypatch):
    monkeypatch.setattr(scanner, "scan", lambda *a, **k: scanner.ScanResult(skipped_removals=77))
    with make_client(start_scanner=True) as c:
        ws, _ = connect(c)
        try:
            _wait_scan_done(ws)
            ws.send_json({"type": "nope", "req": 1})  # маркер конца: ответ на него придёт последним
            errors = []
            while True:
                m = ws.receive_json()
                if m["type"] == "error" and m.get("req") == 1:
                    break
                if m["type"] == "error":
                    errors.append(m)
            assert [e["message"] for e in errors] == [
                "Сканирование пропустило удаление 77 меток: слишком много файлов "
                "пропало сразу. Проверьте доступность шары."]
            assert "req" not in errors[0]
        finally:
            ws.__exit__(None, None, None)


def _until_marker(ws, req=999):
    """Шлёт заведомо ошибочный запрос и собирает всё, что пришло до ответа на него."""
    ws.send_json({"type": "nope", "req": req})
    seen = []
    while True:
        m = ws.receive_json()
        if m["type"] == "error" and m.get("req") == req:
            return seen
        seen.append(m)


def test_removing_source_drops_only_its_unapplied_records(client, tmp_path):
    src, src2, dest = (str(tmp_path / n) for n in ("src", "src2", "dest"))
    conn = client.app.state.hub.conn
    ws, _ = connect(client)
    try:
        ws.send_json({"type": "settings.set", "req": 1, "sources": [src, src2], "destination": dest})
        recv_type(ws, "patch")

        def add(path, root):
            cur = conn.execute(
                "INSERT INTO files(path, source_root, rel_path, name, ext, size, mtime_ns) VALUES (?,?,?,?,?,?,?)",
                (path, root, os.path.basename(path), os.path.basename(path), "txt", 1, 1))
            conn.commit()
            return cur.lastrowid

        unapplied = add(os.path.join(src, "a.txt"), src)
        applied = add(os.path.join(dest, "G", "b.txt"), src)  # уже перенесён: живёт в назначении
        other = add(os.path.join(src2, "c.txt"), src2)
        ws.send_json({"type": "settings.set", "req": 2, "sources": [src2]})
        assert recv_type(ws, "ack")["req"] == 2
        p = recv_type(ws, "patch")
        assert p["remove"] == {"files": [unapplied]}
        assert p["settings"]["sources"] == [src2]
        left = [r[0] for r in conn.execute("SELECT id FROM files ORDER BY id")]
        assert left == [applied, other]
    finally:
        ws.__exit__(None, None, None)


def test_source_inside_destination_normalised_and_unc(client, monkeypatch):
    from sorter import server as server_module

    unc = {"z:": "\\\\srv\\share"}

    def fake_to_unc(p):
        drive = p[:2].lower()
        return unc[drive] + p[2:] if drive in unc else p

    monkeypatch.setattr(server_module, "to_unc", fake_to_unc)
    ws, _ = connect(client)
    try:
        bad = [
            ("D:/Dest/inner", "D:\\Dest"),             # прямые слэши
            ("d:\\DEST\\x", "D:\\Dest\\"),              # регистр и хвостовой слэш
            ("D:\\Other\\..\\Dest\\y", "D:\\Dest"),     # ..
            ("Z:\\dest\\sub", "\\\\srv\\share\\dest"),  # подключённый диск = та же шара
            ("\\\\SRV\\share\\Dest", "Z:\\dest"),
        ]
        for i, (src, dest) in enumerate(bad):
            ws.send_json({"type": "settings.set", "req": i, "sources": [src], "destination": dest})
            while True:  # ответ на запрос — ack или error
                m = ws.receive_json()
                if m["type"] in ("ack", "error") and m.get("req") == i:
                    break
            assert (m["type"], m.get("message")) == ("error", "Источник не может находиться внутри папки назначения"), src
        ws.send_json({"type": "settings.set", "req": 50, "sources": ["D:\\Destination2"], "destination": "D:\\Dest"})
        assert recv_type(ws, "ack")["req"] == 50
    finally:
        ws.__exit__(None, None, None)


def test_ws_rejects_foreign_and_missing_origin(make_client):
    from starlette.websockets import WebSocketDisconnect

    for headers in ({}, {"origin": "http://evil.example"}, {"origin": "http://127.0.0.1:9999"},
                    {"origin": "null"}):
        with make_client(headers=headers) as c:
            with pytest.raises(WebSocketDisconnect):
                with c.websocket_connect("/ws") as ws:
                    ws.receive_json()
            assert c.app.state.hub.clients == set()
    for origin in ("http://127.0.0.1:8765", "http://localhost:8765"):
        with make_client(headers={"origin": origin}) as c:
            with c.websocket_connect("/ws") as ws:
                assert ws.receive_json()["type"] == "snapshot"


def test_ws_origin_follows_configured_port(tmp_path, web_dir, shell):
    from starlette.websockets import WebSocketDisconnect

    app = create_app(str(tmp_path / "p.db"), web_dir, shell=shell, start_scanner=False, port=5555)
    with TestClient(app, headers={"origin": "http://localhost:5555"}) as c:
        with c.websocket_connect("/ws") as ws:
            assert ws.receive_json()["type"] == "snapshot"
    with TestClient(app, headers={"origin": ORIGIN}) as c:
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws") as ws:
                ws.receive_json()


def test_no_resume_available_for_client_connecting_during_apply(make_client, monkeypatch, tmp_path):
    started, release = threading.Event(), threading.Event()
    real = applier.execute

    def slow_execute(*a, **k):
        started.set()
        release.wait(10)
        return real(*a, **k)

    monkeypatch.setattr(applier, "execute", slow_execute)
    with make_client() as c:
        a, _ = connect(c)
        try:
            a.send_json({"type": "settings.set", "destination": str(tmp_path / "dest")})
            recv_type(a, "patch")
            a.send_json({"type": "apply.run", "req": 1, "token": preview_token(a)})
            assert started.wait(10)
            assert applier.pending_run(c.app.state.hub.conn) is not None  # запуск в журнале — «running»
            b, _ = connect(c)
            try:
                assert [m["type"] for m in _until_marker(b)] == []
            finally:
                b.__exit__(None, None, None)
            release.set()
            recv_type(a, "apply_result")
        finally:
            release.set()
            a.__exit__(None, None, None)


def test_apply_progress_broadcast_and_throttled(make_client, monkeypatch, tmp_path):
    src, dest = tmp_path / "src", tmp_path / "dest"
    src.mkdir()
    dest.mkdir()
    for n in ("a.txt", "b.txt", "c.txt"):
        (src / n).write_text(n, encoding="utf-8")
    with make_client(start_scanner=True) as c:
        ws, _ = connect(c)
        try:
            set_paths(ws, 1, sources=[str(src)], destination=str(dest))
            snap = recv_type(ws, "snapshot")
            assert len(snap["files"]) == 3
            ws.send_json({"type": "apply.run", "req": 2, "token": preview_token(ws)})
            msgs = []
            while True:
                m = ws.receive_json()
                if m["type"] == "apply_result":
                    break
                msgs.append(m)
            prog = [m for m in msgs if m["type"] == "apply_progress"]
            assert prog and prog[-1] == {"type": "apply_progress", "done": 3, "total": 3}  # 3 перемещения
        finally:
            ws.__exit__(None, None, None)

    # частые вызовы прореживаются (не чаще 5 в секунду), последний — всегда
    real = applier.execute

    def chatty(conn, run_id, fs, on_progress=None, log_dir=None):
        for i in range(1, 201):
            on_progress(i, 200)
        return real(conn, run_id, fs, log_dir=log_dir)

    monkeypatch.setattr(applier, "execute", chatty)
    with make_client() as c:
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "apply.run", "req": 3, "token": preview_token(ws)})
            msgs = []
            while True:
                m = ws.receive_json()
                if m["type"] == "apply_result":
                    break
                msgs.append(m)
            prog = [m for m in msgs if m["type"] == "apply_progress"]
            assert 1 <= len(prog) <= 3, prog
            assert prog[-1] == {"type": "apply_progress", "done": 200, "total": 200}
        finally:
            ws.__exit__(None, None, None)


# ---------- итерация 2: дерево, свойства, выключение ----------

import shutil
import time

from sorter import shell as real_shell


def _tree_setup(c, tmp_path):
    src, dest = tmp_path / "src", tmp_path / "dest"
    (src / "Папка").mkdir(parents=True)
    dest.mkdir()
    (src / "Папка" / "in.txt").write_text("abc", encoding="utf-8")
    hub = c.app.state.hub
    hub.state.set_settings(sources=[str(src)], destination=str(dest))
    scanner.scan(hub.conn, [str(src)], str(dest))
    folder = next(f for f in hub.state.file_dicts() if f["kind"] == "dir")
    return src, hub, folder


def test_tree_expand_patches_children_and_parent(make_client, tmp_path):
    with make_client() as c:
        src, hub, folder = _tree_setup(c, tmp_path)
        assert not folder["loaded"]
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "tree.expand", "req": 7, "file_id": folder["id"]})
            assert recv_type(ws, "ack")["req"] == 7
            files = recv_type(ws, "patch")["upsert"]["files"]
            kids = [f for f in files if f["parent_id"] == folder["id"]]
            assert [k["path"] for k in kids] == [str(src / "Папка" / "in.txt")]
            parent = next(f for f in files if f["id"] == folder["id"])
            assert parent["loaded"] is True
        finally:
            ws.__exit__(None, None, None)


def test_tree_expand_errors_with_req(make_client, tmp_path):
    with make_client() as c:
        src, hub, folder = _tree_setup(c, tmp_path)
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "tree.expand", "req": 1, "file_id": 99999})
            assert recv_type(ws, "error")["req"] == 1
            shutil.rmtree(src / "Папка")
            ws.send_json({"type": "tree.expand", "req": 2, "file_id": folder["id"]})
            e = recv_type(ws, "error")
            assert e["req"] == 2 and "папк" in e["message"].lower()
        finally:
            ws.__exit__(None, None, None)


def test_tree_expand_refused_while_applying(make_client, tmp_path):
    with make_client() as c:
        src, hub, folder = _tree_setup(c, tmp_path)
        ws, _ = connect(c)
        try:
            hub.applying = True
            ws.send_json({"type": "tree.expand", "req": 3, "file_id": folder["id"]})
            e = recv_type(ws, "error")
            assert e["req"] == 3 and e["message"] == "Идёт применение"
        finally:
            hub.applying = False
            ws.__exit__(None, None, None)


def test_tree_expand_waits_for_running_scan(make_client, monkeypatch, tmp_path):
    started, release = threading.Event(), threading.Event()
    real = scanner.scan

    def slow(*a, **k):
        started.set()
        release.wait(10)
        return scanner.ScanResult()

    with make_client(start_scanner=True) as c:
        monkeypatch.setattr(scanner, "scan", slow)
        ws, _ = connect(c)
        try:
            assert started.wait(10)
            src, dest = tmp_path / "src", tmp_path / "dest"
            (src / "П").mkdir(parents=True)
            dest.mkdir()
            hub = c.app.state.hub
            hub.state.set_settings(sources=[str(src)], destination=str(dest))
            real(hub.conn, [str(src)], str(dest))
            fid = next(f["id"] for f in hub.state.file_dicts() if f["kind"] == "dir")
            ws.send_json({"type": "tree.expand", "req": 4, "file_id": fid})
            time.sleep(0.5)
            release.set()
            while True:
                m = ws.receive_json()
                assert m["type"] != "error", m
                if m["type"] == "ack" and m.get("req") == 4:
                    break
        finally:
            release.set()
            ws.__exit__(None, None, None)


def test_shell_stat_reply_and_missing(make_client, tmp_path):
    with make_client() as c:
        src, hub, folder = _tree_setup(c, tmp_path)
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "shell.stat", "req": 5, "file_id": folder["id"]})
            m = recv_type(ws, "stat")
            assert m["req"] == 5 and m["kind"] == "dir" and m["size"] is None
            assert m["name"] == "Папка" and m["path"] == str(src / "Папка")
            assert set(m) >= {"ctime", "mtime", "atime", "attrs", "ext"}
            shutil.rmtree(src / "Папка")
            ws.send_json({"type": "shell.stat", "req": 6, "file_id": folder["id"]})
            e = recv_type(ws, "error")
            assert e["req"] == 6 and e["message"] == "Файл не найден"
        finally:
            ws.__exit__(None, None, None)


def test_shell_dirsize_reply(make_client, tmp_path):
    with make_client() as c:
        src, hub, folder = _tree_setup(c, tmp_path)
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "shell.dirsize", "req": 8, "file_id": folder["id"]})
            m = recv_type(ws, "dirsize")
            assert (m["req"], m["size"], m["files"], m["dirs"]) == (8, 3, 1, 0)
        finally:
            ws.__exit__(None, None, None)


def test_shell_dirsize_new_request_cancels_previous(make_client, monkeypatch, tmp_path):
    started, release = threading.Event(), threading.Event()
    seen = {}

    def fake_dir_size(path, cancelled=lambda: False):
        if not started.is_set():
            started.set()
            release.wait(10)
            seen["cancelled"] = cancelled()
            return None if cancelled() else (1, 1, 1)
        return (3, 1, 0)

    monkeypatch.setattr(real_shell, "dir_size", fake_dir_size)
    with make_client() as c:
        src, hub, folder = _tree_setup(c, tmp_path)
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "shell.dirsize", "req": 1, "file_id": folder["id"]})
            assert started.wait(10)
            ws.send_json({"type": "shell.dirsize", "req": 2, "file_id": folder["id"]})
            assert recv_type(ws, "dirsize")["req"] == 2
            release.set()
            time.sleep(0.3)
            assert seen["cancelled"] is True
            rest = _until_marker(ws, 99)
            assert not [x for x in rest if x["type"] == "dirsize"]  # отменённый ничего не прислал
        finally:
            release.set()
            ws.__exit__(None, None, None)


def test_app_shutdown_acks_then_calls_hook(make_client):
    calls = []
    with make_client() as c:
        c.app.state.request_shutdown = lambda: calls.append(1)
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "app.shutdown", "req": 4})
            assert recv_type(ws, "ack")["req"] == 4
            _until_marker(ws, 5)
            assert calls == [1]
        finally:
            ws.__exit__(None, None, None)


def test_app_shutdown_refused_while_applying(make_client):
    calls = []
    with make_client() as c:
        c.app.state.request_shutdown = lambda: calls.append(1)
        hub = c.app.state.hub
        ws, _ = connect(c)
        try:
            hub.applying = True
            ws.send_json({"type": "app.shutdown", "req": 4})
            e = recv_type(ws, "error")
            assert e["req"] == 4 and e["message"] == "Идёт применение" and calls == []
        finally:
            hub.applying = False
            ws.__exit__(None, None, None)


def test_files_assign_void_with_xy(make_client, tmp_path):
    with make_client() as c:
        src, hub, folder = _tree_setup(c, tmp_path)
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "files.assign", "req": 1, "file_ids": [folder["id"]],
                          "group_id": None, "x": 120.5, "y": 40})
            f = recv_type(ws, "patch")["upsert"]["files"][0]
            assert (f["group_id"], f["x"], f["y"]) == (None, 120.5, 40.0)
            ws.send_json({"type": "files.assign", "req": 2, "file_ids": [folder["id"]],
                          "group_id": None, "x": 1})
            assert recv_type(ws, "error")["req"] == 2
        finally:
            ws.__exit__(None, None, None)


def test_snapshot_has_tree_fields(make_client, tmp_path):
    with make_client() as c:
        src, hub, folder = _tree_setup(c, tmp_path)
        ws, snap = connect(c)
        try:
            assert {"kind", "parent_id", "loaded", "x", "y"} <= set(snap["files"][0])
        finally:
            ws.__exit__(None, None, None)


# ---------- ревью задачи 5 ----------

def test_queued_expand_does_not_freeze_client(make_client, monkeypatch, tmp_path):
    started, release = threading.Event(), threading.Event()
    real = scanner.scan

    def slow(*a, **k):
        started.set()
        release.wait(10)
        return scanner.ScanResult()

    with make_client(start_scanner=True) as c:
        monkeypatch.setattr(scanner, "scan", slow)
        ws, _ = connect(c)
        try:
            assert started.wait(10)
            src, dest = tmp_path / "src", tmp_path / "dest"
            (src / "П").mkdir(parents=True)
            dest.mkdir()
            hub = c.app.state.hub
            hub.state.set_settings(sources=[str(src)], destination=str(dest))
            real(hub.conn, [str(src)], str(dest))
            fid = next(f["id"] for f in hub.state.file_dicts() if f["kind"] == "dir")
            ws.send_json({"type": "tree.expand", "req": 4, "file_id": fid})
            assert recv_type(ws, "expand_wait")["req"] == 4
            ws.send_json({"type": "group.create", "req": 5, "parent_id": None, "name": "Г", "x": 0, "y": 0})
            assert recv_type(ws, "ack")["req"] == 5  # ответ пришёл, пока expand стоит в очереди
            release.set()
            assert recv_type(ws, "ack")["req"] == 4
        finally:
            release.set()
            ws.__exit__(None, None, None)


def test_tree_expand_on_file_gives_russian_error(make_client, tmp_path):
    with make_client() as c:
        src, hub, folder = _tree_setup(c, tmp_path)
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "tree.expand", "req": 1, "file_id": folder["id"]})
            recv_type(ws, "ack")
            fid = next(f["id"] for f in hub.state.file_dicts() if f["kind"] == "file")
            ws.send_json({"type": "tree.expand", "req": 2, "file_id": fid})
            e = recv_type(ws, "error")
            assert e["req"] == 2 and e["message"] == "Это не папка"
        finally:
            ws.__exit__(None, None, None)


def test_app_shutdown_refused_while_scanning(make_client):
    calls = []
    with make_client() as c:
        c.app.state.request_shutdown = lambda: calls.append(1)
        hub = c.app.state.hub
        ws, _ = connect(c)
        try:
            hub.scan_running = True
            ws.send_json({"type": "app.shutdown", "req": 4})
            e = recv_type(ws, "error")
            assert e["req"] == 4 and e["message"] == "Идёт сканирование, подождите" and calls == []
        finally:
            hub.scan_running = False
            ws.__exit__(None, None, None)


def test_dirsize_unexpected_exception_gives_error_with_req(make_client, monkeypatch, tmp_path):
    def boom(path, cancelled=lambda: False):
        raise RuntimeError("сбой")

    monkeypatch.setattr(real_shell, "dir_size", boom)
    with make_client() as c:
        src, hub, folder = _tree_setup(c, tmp_path)
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "shell.dirsize", "req": 3, "file_id": folder["id"]})
            e = recv_type(ws, "error")
            assert e["req"] == 3
        finally:
            ws.__exit__(None, None, None)


# ---------------------------------------------------------------- запуск без окна
def test_wait_ready_succeeds_when_probe_turns_true():
    calls = {"n": 0}

    def probe():
        calls["n"] += 1
        return calls["n"] >= 3

    t = [0.0]
    assert main_module.wait_ready(probe, 20, clock=lambda: t[0],
                                  sleep=lambda s: t.__setitem__(0, t[0] + s)) is True
    assert calls["n"] == 3


def test_wait_ready_times_out_after_20_seconds_of_fake_clock():
    t = [0.0]
    assert main_module.wait_ready(lambda: False, 20, clock=lambda: t[0],
                                  sleep=lambda s: t.__setitem__(0, t[0] + s)) is False
    assert 20 <= t[0] < 21


def test_wait_ready_cancelled():
    assert main_module.wait_ready(lambda: True, 20, cancelled=lambda: True) is False


def test_show_error_message_text_and_icon(monkeypatch):
    got = []
    main_module.show_error("порт занят", r"C:\x\server.log", box=lambda text, title: got.append((text, title)))
    assert got == [(r"Сортировщик не запустился: порт занят. Подробности: C:\x\server.log", "Сортировщик")]


def test_setup_logging_writes_file(monkeypatch, tmp_path):
    import logging
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    old = logging.getLogger().handlers[:]
    old_hook = main_module.sys.excepthook
    try:
        path = main_module.setup_logging()
        logging.getLogger("sorter").warning("hello-log")
        for h in logging.getLogger().handlers:
            h.flush()
        assert path == str(tmp_path / "FileSorter" / "logs" / "server.log")
        assert "hello-log" in open(path, encoding="utf-8").read()
    finally:
        for h in logging.getLogger().handlers[:]:
            if h not in old:
                logging.getLogger().removeHandler(h)
                h.close()
        main_module.sys.excepthook = old_hook


def _free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _isolate_logging(monkeypatch, tmp_path):
    import logging
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(main_module.webbrowser, "open", lambda *a: None)
    old = logging.getLogger().handlers[:]
    hook = main_module.sys.excepthook
    return old, hook


def _restore_logging(old, hook):
    import logging
    for h in logging.getLogger().handlers[:]:
        if h not in old:
            logging.getLogger().removeHandler(h)
            h.close()
    main_module.sys.excepthook = hook


def test_main_reports_port_busy_with_box(monkeypatch, tmp_path):
    import socket
    old, hook = _isolate_logging(monkeypatch, tmp_path)
    boxes = []
    monkeypatch.setattr(main_module, "_message_box", lambda t, ti: boxes.append(t))
    s = socket.socket()
    s.bind((main_module.HOST, 0))
    s.listen(1)
    port = s.getsockname()[1]
    monkeypatch.setattr(main_module, "PORT", port)
    monkeypatch.setattr(main_module, "URL", f"http://127.0.0.1:{port}/")
    try:
        assert main_module.main() == 1
    finally:
        s.close()
        _restore_logging(old, hook)
    assert len(boxes) == 1 and "Подробности" in boxes[0] and "server.log" in boxes[0]


def test_main_timeout_box_shown_from_main_thread(monkeypatch, tmp_path):
    import threading
    old, hook = _isolate_logging(monkeypatch, tmp_path)
    port = _free_port()
    monkeypatch.setattr(main_module, "PORT", port)
    monkeypatch.setattr(main_module, "URL", f"http://127.0.0.1:{port}/")
    real_wait = main_module.wait_ready
    t = [0.0]
    # /health «не отвечает» и время бежит: таймаут срабатывает мгновенно
    monkeypatch.setattr(main_module, "wait_ready", lambda **k: real_wait(
        probe=lambda: False, timeout=20, clock=lambda: t[0],
        sleep=lambda s: t.__setitem__(0, t[0] + s), cancelled=k["cancelled"]))
    calls = []
    monkeypatch.setattr(main_module, "_message_box",
                        lambda text, title: calls.append((threading.current_thread(), text)))
    try:
        assert main_module.main() == 1
    finally:
        _restore_logging(old, hook)
    assert len(calls) == 1
    assert calls[0][0] is threading.main_thread()
    assert "не ответил" in calls[0][1]


def test_main_starts_and_stops_without_stdio(monkeypatch, tmp_path):
    import threading
    import urllib.request
    old, hook = _isolate_logging(monkeypatch, tmp_path)
    port = _free_port()
    monkeypatch.setattr(main_module, "PORT", port)
    monkeypatch.setattr(main_module, "URL", f"http://127.0.0.1:{port}/")
    monkeypatch.setattr(main_module, "_message_box", lambda *a: pytest.fail("box shown"))
    monkeypatch.setattr(main_module.sys, "stdout", None)
    monkeypatch.setattr(main_module.sys, "stderr", None)
    result = []
    th = threading.Thread(target=lambda: result.append(main_module.main()))
    th.start()
    try:
        assert main_module.wait_ready(main_module.running_instance, 15)
        # остановка как по app.shutdown
        main_module.logging.getLogger("sorter").info("up")
    finally:
        # достаём сервер через gc нельзя; шлём shutdown по WebSocket
        from websockets.sync.client import connect
        with connect(f"ws://127.0.0.1:{port}/ws", origin=f"http://127.0.0.1:{port}") as ws:
            ws.send('{"type":"app.shutdown","req":1}')
        th.join(15)
        _restore_logging(old, hook)
    assert result == [0]


def test_group_update_passes_parent_and_size(client):
    ws, _ = connect(client)
    try:
        ws.send_json({"type": "group.create", "req": 1, "parent_id": None, "name": "А", "x": 0, "y": 0})
        a = recv_type(ws, "patch")["upsert"]["groups"][0]
        ws.send_json({"type": "group.create", "req": 2, "parent_id": None, "name": "Б", "x": 0, "y": 0})
        b = recv_type(ws, "patch")["upsert"]["groups"][0]
        ws.send_json({"type": "group.update", "req": 3, "id": b["id"], "parent_id": a["id"]})
        g = recv_type(ws, "patch")["upsert"]["groups"][0]
        assert g["parent_id"] == a["id"]
        ws.send_json({"type": "group.update", "req": 4, "id": b["id"], "parent_id": None, "x": 5, "y": 6})
        g = recv_type(ws, "patch")["upsert"]["groups"][0]
        assert (g["parent_id"], g["x"], g["y"]) == (None, 5, 6)
        ws.send_json({"type": "group.update", "req": 5, "id": a["id"], "w": 400, "h": 300})
        g = recv_type(ws, "patch")["upsert"]["groups"][0]
        assert (g["w"], g["h"]) == (400, 300)
        ws.send_json({"type": "group.update", "req": 6, "id": a["id"], "w": 100})
        assert recv_type(ws, "error")["req"] == 6
        ws.send_json({"type": "group.update", "req": 7, "id": b["id"], "parent_id": a["id"]})
        recv_type(ws, "patch")
        ws.send_json({"type": "group.update", "req": 8, "id": a["id"], "parent_id": b["id"]})
        assert recv_type(ws, "error")["req"] == 8  # в свою подгруппу нельзя
    finally:
        ws.__exit__(None, None, None)


def test_debug_info_reply(make_client):
    with make_client() as c:
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "debug.info", "req": 7})
            m = recv_type(ws, "debug")
            assert m["req"] == 7 and m["schema_version"] == db.SCHEMA_VERSION
            assert m["scan"] == {"running": False, "scanned": 0, "last_finished": None}
            assert m["applying"] is False and m["pending_run"] is None
        finally:
            ws.__exit__(None, None, None)


def test_debug_info_last_scan_and_pending_run(make_client, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("x", encoding="utf-8")
    with make_client(start_scanner=True) as c:
        ws, _ = connect(c)
        try:
            set_paths(ws, 1, sources=[str(src)])
            snap = recv_type(ws, "snapshot")
            while not snap["files"]:
                ws.send_json({"type": "scan.now"})
                snap = recv_type(ws, "snapshot")
            ws.send_json({"type": "debug.info", "req": 8})
            m = recv_type(ws, "debug")
            assert m["scan"]["running"] is False
            assert isinstance(m["scan"]["last_finished"], str) and "T" in m["scan"]["last_finished"]
        finally:
            ws.__exit__(None, None, None)


def test_shell_dirsize_cancel_stops_walk_and_sends_nothing(make_client, monkeypatch, tmp_path):
    started, release = threading.Event(), threading.Event()
    seen = {}

    def fake_dir_size(path, cancelled=lambda: False):
        started.set()
        release.wait(10)
        seen["cancelled"] = cancelled()
        return None if cancelled() else (1, 1, 1)

    monkeypatch.setattr(real_shell, "dir_size", fake_dir_size)
    with make_client() as c:
        src, hub, folder = _tree_setup(c, tmp_path)
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "shell.dirsize", "req": 1, "file_id": folder["id"]})
            assert started.wait(10)
            ws.send_json({"type": "shell.dirsize.cancel", "req": 2})
            assert recv_type(ws, "ack")["req"] == 2
            release.set()
            time.sleep(0.3)
            assert seen["cancelled"] is True
            assert not [x for x in _until_marker(ws, 99) if x["type"] == "dirsize"]
        finally:
            release.set()
            ws.__exit__(None, None, None)


def test_apply_requests_a_rescan_when_finished(make_client, tmp_path):
    src, dest = tmp_path / "src", tmp_path / "dest"
    src.mkdir()
    dest.mkdir()
    (src / "a.txt").write_text("x", encoding="utf-8")
    with make_client(start_scanner=True) as c:
        hub = c.app.state.hub
        ws, _ = connect(c)
        try:
            fid, gid = _setup_one_file(ws, src, dest)
            ws.send_json({"type": "files.assign", "file_ids": [fid], "group_id": gid})
            recv_type(ws, "patch")
            calls = []
            orig = hub.request_scan
            hub.request_scan = lambda: (calls.append(1), orig())
            ws.send_json({"type": "apply.run", "req": 7, "token": preview_token(ws)})
            assert recv_type(ws, "apply_result")["done"] >= 1
            recv_type(ws, "snapshot")
            assert calls == [1]
        finally:
            ws.__exit__(None, None, None)


def test_preview_sees_existing_files_on_long_paths(tmp_path, web_dir, shell, monkeypatch):
    """Предпросмотр проверяет занятость путей с учётом длинных путей (как применение):
    иначе план и токен не совпали бы с тем, что увидит applier."""
    from sorter.applier import _long

    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("x", encoding="utf-8")
    dest = str(tmp_path)
    while len(dest) < 280:
        dest = os.path.join(dest, "d" * 40)
    os.makedirs(_long(os.path.join(dest, "Г")))
    with open(_long(os.path.join(dest, "Г", "a.txt")), "w", encoding="utf-8") as f:
        f.write("busy")
    app = create_app(str(tmp_path / "state.db"), web_dir, shell=shell, start_scanner=False)
    hub = app.state.hub
    hub.state.set_settings(sources=[str(src)], destination=dest)
    from sorter import scanner
    scanner.scan(hub.conn, [str(src)], dest)
    g = hub.state.create_group("Г")
    fid = hub.state.file_dicts()[0]["id"]
    hub.state.assign_files([fid], g["id"])
    from sorter import applier
    seen = []
    real = applier.RealFs.exists
    monkeypatch.setattr(applier.RealFs, "exists", lambda self, p: (seen.append(p), real(self, p))[1])
    plan = hub._build(hub.state.snapshot())
    assert [o.dst for o in plan.ops if o.kind == "move"] == [os.path.join(dest, "Г", "a (2).txt")]
    assert os.path.join(dest, "Г", "a.txt") in seen  # та же проверка, что у applier (\?\-префикс)


def test_create_app_on_newer_db_raises(tmp_path):
    import sqlite3
    from sorter import db
    p = tmp_path / "state.db"
    c = sqlite3.connect(str(p))
    c.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    c.execute("INSERT INTO settings VALUES ('schema_version', '99')")
    c.commit()
    c.close()
    with pytest.raises(db.DbVersionError):
        create_app(str(p), str(tmp_path), start_scanner=False)



def _server_dir(tmp_path, name="Папка", x=10.0, y=20.0):
    from sorter import db
    c = db.connect(str(tmp_path / "state.db"))
    cur = c.execute(
        "INSERT INTO files(path, source_root, rel_path, name, ext, size, mtime_ns, kind, loaded, x, y)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        ("C:\\src\\" + name, "C:\\src", name, name, "", 0, 1, "dir", 1, x, y))
    did = cur.lastrowid
    c.execute(
        "INSERT INTO files(path, source_root, rel_path, name, ext, size, mtime_ns, kind, parent_id, loaded)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("C:\\src\\" + name + "\\a.txt", "C:\\src", name + "\\a.txt", "a.txt", "txt", 1, 1, "file", did, 0))
    c.commit()
    c.close()
    return did


def test_ws_item_rename_patch(make_client, tmp_path):
    did = _server_dir(tmp_path)
    with make_client() as c:
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "item.rename", "req": 1, "item_id": did, "name": "Другое"})
            m = recv_type(ws, "patch")
            assert [f["new_name"] for f in m["upsert"]["files"]] == ["Другое"]
            ws.send_json({"type": "item.rename", "req": 2, "item_id": did, "name": "a/b"})
            assert recv_type(ws, "error")["req"] == 2
        finally:
            ws.__exit__(None, None, None)


def test_ws_item_convert_patch(make_client, tmp_path):
    did = _server_dir(tmp_path)
    with make_client() as c:
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "item.convert", "req": 1, "item_id": did, "color": "#112233"})
            m = recv_type(ws, "patch")
            assert m["upsert"]["groups"][0]["name"] == "Папка" and m["upsert"]["groups"][0]["color"] == "#112233"
            assert len(m["upsert"]["files"]) == 2
            ws.send_json({"type": "item.convert", "req": 2, "item_id": did})
            assert recv_type(ws, "error")["req"] == 2
        finally:
            ws.__exit__(None, None, None)


def test_ws_group_create_with_color(make_client):
    with make_client() as c:
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "group.create", "req": 1, "name": "Цв", "color": "#010203"})
            assert recv_type(ws, "patch")["upsert"]["groups"][0]["color"] == "#010203"
        finally:
            ws.__exit__(None, None, None)


def test_debug_info_has_version(make_client):
    from sorter import VERSION
    with make_client() as c:
        ws, snap = connect(c)
        try:
            assert snap["version"] == VERSION
            ws.send_json({"type": "debug.info", "req": 3})
            assert recv_type(ws, "debug")["version"] == VERSION
        finally:
            ws.__exit__(None, None, None)


# ---------- итерация 4: базы ----------

import json as _json
import sqlite3 as _sqlite3

from sorter.bases import BaseStore
from sorter.state import State

BUSY_PENDING = "Сначала завершите или отмените незавершённое применение"


@pytest.fixture
def store(tmp_path):
    s = main_module.prepare_store(str(tmp_path / "FS"))
    return s


@pytest.fixture
def make_bclient(store, web_dir, shell):
    def _make(start_scanner=False):
        app = create_app(store.db_path(), web_dir, shell=shell, start_scanner=start_scanner, bases=store)
        return TestClient(app, headers={"origin": ORIGIN})

    return _make


def _ask(ws, msg):
    """Шлёт запрос и возвращает ответ на него (ack / error / ответ с тем же req)."""
    ws.send_json(msg)
    for _ in range(50):
        m = ws.receive_json()
        if m.get("req") == msg["req"]:
            return m
    raise AssertionError(f"нет ответа на {msg}")


def _user_groups(snap):
    return sorted(g["name"] for g in snap["groups"] if g["kind"] != "trash")


def _make_group(ws, name, req):
    assert _ask(ws, {"type": "group.create", "req": req, "parent_id": None, "name": name, "x": 0, "y": 0})["type"] == "ack"


def test_bases_list_ws(make_bclient, store):
    with make_bclient() as c:
        ws, _ = connect(c)
        try:
            m = _ask(ws, {"type": "bases.list", "req": 1})
            assert m["type"] == "bases"
            assert m["current"]["id"] == store.current_id()
            assert m["versions"] == []
            assert "backups" in m["current"]
        finally:
            ws.__exit__(None, None, None)


def test_bases_log_dir_is_root_logs(make_bclient, store):
    with make_bclient() as c:
        assert c.app.state.hub.log_dir == os.path.join(store.root, "logs")


def test_bases_reveal_ws(make_bclient, store, shell):
    with make_bclient() as c:
        ws, _ = connect(c)
        try:
            assert _ask(ws, {"type": "bases.reveal", "req": 1})["type"] == "ack"
            assert shell.calls[-1] == ("reveal", store.bases_dir())
        finally:
            ws.__exit__(None, None, None)


def test_bases_reset_reload_broadcast(make_bclient, store, tmp_path):
    old_id = store.current_id()
    with make_bclient() as c:
        a, _ = connect(c)
        b, _ = connect(c)
        try:
            _make_group(a, "Х", 1)
            set_paths(a, 2, sources=[str(tmp_path / "s")], destination=str(tmp_path / "d"))
            assert _ask(a, {"type": "bases.reset", "req": 3})["type"] == "ack"
            recv_type(a, "reload")
            recv_type(b, "reload")
        finally:
            a.__exit__(None, None, None)
            b.__exit__(None, None, None)
        assert store.current_id() != old_id
        hub = c.app.state.hub
        assert hub.db_path == store.db_path()
        ws, snap = connect(c)
        try:
            assert _user_groups(snap) == []
            assert snap["files"] == []
            assert snap["settings"]["sources"] == [] and snap["settings"]["destination"] is None
            m = _ask(ws, {"type": "bases.list", "req": 4})
            assert [v["id"] for v in m["versions"]] == [old_id]
        finally:
            ws.__exit__(None, None, None)


def test_bases_switch_ws(make_bclient, store):
    first = store.current_id()
    with make_bclient() as c:
        ws, _ = connect(c)
        try:
            _make_group(ws, "А", 1)
            assert _ask(ws, {"type": "bases.reset", "req": 2})["type"] == "ack"
            recv_type(ws, "reload")
        finally:
            ws.__exit__(None, None, None)
        second = store.current_id()
        ws, snap = connect(c)
        try:
            assert _user_groups(snap) == []
            assert _ask(ws, {"type": "bases.switch", "req": 3, "id": first})["type"] == "ack"
            recv_type(ws, "reload")
        finally:
            ws.__exit__(None, None, None)
        assert store.current_id() == first
        assert c.app.state.hub.db_path == store.db_path(first)
        ws, snap = connect(c)
        try:
            assert _user_groups(snap) == ["А"]
            m = _ask(ws, {"type": "bases.list", "req": 4})
            assert [v["id"] for v in m["versions"]] == [second]
            assert _ask(ws, {"type": "bases.switch", "req": 5, "id": "nope"})["message"] == "Версия базы не найдена"
        finally:
            ws.__exit__(None, None, None)


def _backup_groups(store, name):
    c = _sqlite3.connect(os.path.join(store.bases_dir(), store.current_id(), "backups", name))
    try:
        return sorted(r[0] for r in c.execute("SELECT name FROM groups WHERE kind='user'"))
    finally:
        c.close()


def test_bases_restore_ws(make_bclient, store):
    with make_bclient() as c:
        ws, _ = connect(c)
        try:
            _make_group(ws, "А", 1)
            name = os.path.basename(store.backup_now(store.current_id()))
            _make_group(ws, "Б", 2)
            before = {b["file"] for b in _ask(ws, {"type": "bases.list", "req": 3})["current"]["backups"]}
            assert _ask(ws, {"type": "bases.restore", "req": 4, "file": name})["type"] == "ack"
            recv_type(ws, "reload")
        finally:
            ws.__exit__(None, None, None)
        ws, snap = connect(c)
        try:
            assert _user_groups(snap) == ["А"]
            after = {b["file"] for b in _ask(ws, {"type": "bases.list", "req": 5})["current"]["backups"]}
            new = after - before
            assert len(new) == 1  # перед откатом сохранено текущее состояние
            assert _backup_groups(store, new.pop()) == ["А", "Б"]
            assert _ask(ws, {"type": "bases.restore", "req": 6, "file": "state-x.db"})["message"] == "Копия не найдена"
        finally:
            ws.__exit__(None, None, None)


def test_bases_refused_while_scanning(make_bclient, store, monkeypatch):
    started, release = threading.Event(), threading.Event()

    def slow(*a, **k):
        started.set()
        release.wait(10)
        return scanner.ScanResult()

    monkeypatch.setattr(scanner, "scan", slow)
    cur = store.current_id()
    with make_bclient(start_scanner=True) as c:
        ws, _ = connect(c)
        try:
            assert started.wait(10)
            assert _ask(ws, {"type": "bases.reset", "req": 1})["message"] == "Идёт сканирование, подождите"
            assert _ask(ws, {"type": "bases.list", "req": 2})["type"] == "bases"  # список не ждёт скан
        finally:
            release.set()
            ws.__exit__(None, None, None)
    assert store.current_id() == cur and store.listing()["versions"] == []


def test_bases_refused_while_applying(make_bclient, store, monkeypatch, tmp_path):
    started, release = threading.Event(), threading.Event()
    real = applier.execute

    def slow_execute(*a, **k):
        started.set()
        release.wait(10)
        return real(*a, **k)

    monkeypatch.setattr(applier, "execute", slow_execute)
    store.new_base()
    store.switch(store.listing()["versions"][0]["id"])
    cur = store.current_id()
    with make_bclient() as c:
        a, _ = connect(c)
        b, _ = connect(c)
        try:
            set_paths(a, 1, destination=str(tmp_path / "dest"))
            a.send_json({"type": "apply.run", "req": 2, "token": preview_token(a)})
            assert started.wait(10)
            other = store.listing()["versions"][0]["id"]
            for i, msg in enumerate(({"type": "bases.reset"}, {"type": "bases.switch", "id": other},
                                     {"type": "bases.restore", "file": "state-20260101-000000.db"}), start=10):
                assert _ask(b, {**msg, "req": i})["message"] == "Идёт применение"
            release.set()
            recv_type(a, "apply_result")
        finally:
            release.set()
            a.__exit__(None, None, None)
            b.__exit__(None, None, None)
    assert store.current_id() == cur


def test_bases_refused_while_pending_run(make_bclient, store, tmp_path):
    conn = db.connect(store.db_path())
    applier.start_run(conn, Plan(ops=[Op("rmdir", None, str(tmp_path / "nope"))]))
    conn.close()
    cur = store.current_id()
    with make_bclient() as c:
        ws, _ = connect(c)
        try:
            assert _ask(ws, {"type": "bases.reset", "req": 1})["message"] == BUSY_PENDING
        finally:
            ws.__exit__(None, None, None)
    assert store.current_id() == cur


def test_bases_refused_while_expanding(make_bclient, store):
    cur = store.current_id()
    with make_bclient() as c:
        ws, _ = connect(c)
        try:
            c.app.state.hub.expand_tasks["x"] = {object()}
            assert _ask(ws, {"type": "bases.reset", "req": 1})["message"] == "Идёт сканирование, подождите"
            c.app.state.hub.expand_tasks.clear()
        finally:
            ws.__exit__(None, None, None)
    assert store.current_id() == cur


def test_bases_switch_failure_keeps_current(make_bclient, store, monkeypatch):
    first = store.current_id()
    with make_bclient() as c:
        ws, _ = connect(c)
        try:
            assert _ask(ws, {"type": "bases.reset", "req": 1})["type"] == "ack"
            recv_type(ws, "reload")
        finally:
            ws.__exit__(None, None, None)
        second = store.current_id()
        ws, _ = connect(c)
        try:
            _make_group(ws, "Вторая", 2)
            bad = store.db_path(first)
            real = db.connect

            def flaky(path, *a, **k):
                if os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(bad)):
                    raise _sqlite3.DatabaseError("file is not a database")
                return real(path, *a, **k)

            monkeypatch.setattr(db, "connect", flaky)
            m = _ask(ws, {"type": "bases.switch", "req": 3, "id": first})
            assert m["type"] == "error" and "file is not a database" in m["message"]
            assert store.current_id() == second
            hub = c.app.state.hub
            assert hub.db_path == store.db_path(second)
            assert _user_groups(hub.snapshot_msg()) == ["Вторая"]
            _make_group(ws, "Ещё", 4)  # соединение рабочее
        finally:
            ws.__exit__(None, None, None)


def test_bases_restore_failure_keeps_current_content(make_bclient, store, monkeypatch):
    with make_bclient() as c:
        ws, _ = connect(c)
        try:
            _make_group(ws, "А", 1)
            name = os.path.basename(store.backup_now(store.current_id()))
            _make_group(ws, "Б", 2)
            real = db.connect
            fails = {"n": 1}

            def flaky(path, *a, **k):
                if fails["n"]:
                    fails["n"] -= 1
                    raise _sqlite3.DatabaseError("сбой открытия")
                return real(path, *a, **k)

            monkeypatch.setattr(db, "connect", flaky)
            m = _ask(ws, {"type": "bases.restore", "req": 3, "file": name})
            assert m["type"] == "error" and "сбой открытия" in m["message"]
            assert _user_groups(c.app.state.hub.snapshot_msg()) == ["А", "Б"]
        finally:
            ws.__exit__(None, None, None)


def test_interval_global_across_reset(make_bclient, store):
    with make_bclient() as c:
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "settings.set", "req": 1, "scan_interval_min": 7})
            assert recv_type(ws, "patch")["settings"]["scan_interval_min"] == 7
            with open(os.path.join(store.root, "app.json"), encoding="utf-8") as f:
                assert _json.load(f)["scan_interval_min"] == 7
            assert _ask(ws, {"type": "settings.set", "req": 2, "scan_interval_min": 0})["type"] == "error"
            assert _ask(ws, {"type": "bases.reset", "req": 3})["type"] == "ack"
            recv_type(ws, "reload")
        finally:
            ws.__exit__(None, None, None)
        ws, snap = connect(c)
        try:
            assert snap["settings"]["scan_interval_min"] == 7
            assert c.app.state.hub.scan_interval_min() == 7
        finally:
            ws.__exit__(None, None, None)
    # в саму базу интервал не пишется
    conn = db.connect(store.db_path())
    try:
        assert State(conn).get_settings()["scan_interval_min"] == 10
    finally:
        conn.close()


def test_interval_mixed_with_invalid_field_writes_nothing(make_bclient, store):
    with make_bclient() as c:
        ws, _ = connect(c)
        try:
            m = _ask(ws, {"type": "settings.set", "req": 1, "scan_interval_min": 5, "theme": "purple"})
            assert m["type"] == "error"
            assert store.app_settings()["scan_interval_min"] == 10
            m = _ask(ws, {"type": "settings.set", "req": 2, "scan_interval_min": "x", "theme": "light"})
            assert m["type"] == "error"
            assert c.app.state.hub.state.get_settings()["theme"] == "dark"
        finally:
            ws.__exit__(None, None, None)


def test_create_app_without_bases_unchanged(make_client):
    with make_client() as c:
        ws, _ = connect(c)
        try:
            for i, t in enumerate(("bases.list", "bases.reset", "bases.switch", "bases.restore", "bases.reveal")):
                assert _ask(ws, {"type": t, "req": i, "id": "x", "file": "x"})["message"] == "Недоступно"
            ws.send_json({"type": "settings.set", "req": 9, "scan_interval_min": 4})
            assert recv_type(ws, "patch")["settings"]["scan_interval_min"] == 4
            assert c.app.state.hub.state.get_settings()["scan_interval_min"] == 4
            assert c.app.state.hub.scan_interval_min() == 4
        finally:
            ws.__exit__(None, None, None)


def test_main_adopts_and_backs_up(tmp_path):
    root = tmp_path / "FileSorter"
    root.mkdir()
    legacy = db.connect(str(root / "state.db"))
    st = State(legacy)
    st.create_group("Старая", None)
    st.set_settings(scan_interval_min=3)
    legacy.close()
    store = main_module.prepare_store(str(root))
    assert isinstance(store, BaseStore)
    assert not (root / "state.db").exists()
    conn = db.connect(store.db_path())
    try:
        assert [g["name"] for g in State(conn).group_dicts() if g["kind"] == "user"] == ["Старая"]
    finally:
        conn.close()
    assert len(store.listing()["current"]["backups"]) == 1
    assert _json.loads((root / "app.json").read_text(encoding="utf-8")) == {"scan_interval_min": 3}
    # повторная подготовка без изменений не плодит копий
    main_module.prepare_store(str(root))
    assert len(store.listing()["current"]["backups"]) == 1


def test_main_adoption_failure_shown_in_box(monkeypatch, tmp_path):
    old, hook = _isolate_logging(monkeypatch, tmp_path)
    port = _free_port()
    monkeypatch.setattr(main_module, "PORT", port)
    monkeypatch.setattr(main_module, "URL", f"http://127.0.0.1:{port}/")

    def boom(root):
        raise RuntimeError("Не удалось перенести базу")

    monkeypatch.setattr(main_module, "prepare_store", boom)
    boxes = []
    monkeypatch.setattr(main_module, "_message_box", lambda t, ti: boxes.append(t))
    try:
        assert main_module.main() == 1
    finally:
        _restore_logging(old, hook)
    assert len(boxes) == 1 and "Не удалось перенести базу" in boxes[0]


def test_main_running_instance_skips_store(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(main_module, "running_instance", lambda: True)
    monkeypatch.setattr(main_module.webbrowser, "open", lambda *a: None)
    monkeypatch.setattr(main_module, "prepare_store", lambda root: pytest.fail("store prepared"))
    assert main_module.main() == 0
    assert not (tmp_path / "FileSorter").exists()


# ---------- итерация 4: правки после ревью задачи 2 ----------


def test_bases_restore_oldest_of_five(make_bclient, store):
    with make_bclient() as c:
        ws, _ = connect(c)
        try:
            cur = store.current_id()
            bdir = os.path.join(store.bases_dir(), cur, "backups")
            for f in os.listdir(bdir):  # копия при запуске не нужна
                os.remove(os.path.join(bdir, f))
            for i in range(5):
                _make_group(ws, f"G{i}", 10 + i)
                # разные секунды, как в жизни: копия перед откатом окажется новейшей
                os.replace(store.backup_now(cur), os.path.join(bdir, f"state-2020010{i + 1}-000000.db"))
            backups = store.listing()["current"]["backups"]
            assert len(backups) == 5
            oldest = backups[-1]["file"]
            assert _backup_groups(store, oldest) == ["G0"]
            assert _ask(ws, {"type": "bases.restore", "req": 1, "file": oldest})["type"] == "ack"
            recv_type(ws, "reload")
        finally:
            ws.__exit__(None, None, None)
        ws, snap = connect(c)
        try:
            assert _user_groups(snap) == ["G0"]
            after = store.listing()["current"]["backups"]
            assert len(after) == 5
            assert _backup_groups(store, after[0]["file"]) == ["G0", "G1", "G2", "G3", "G4"]  # копия перед откатом
        finally:
            ws.__exit__(None, None, None)


def test_bases_switch_failure_when_revert_raises_still_reopens(make_bclient, store, monkeypatch):
    first = store.current_id()
    with make_bclient() as c:
        ws, _ = connect(c)
        try:
            assert _ask(ws, {"type": "bases.reset", "req": 1})["type"] == "ack"
            recv_type(ws, "reload")
        finally:
            ws.__exit__(None, None, None)
        second_path = store.db_path()
        ws, _ = connect(c)
        try:
            _make_group(ws, "Вторая", 2)
            bad = os.path.normcase(os.path.abspath(store.db_path(first)))
            real_connect, real_switch = db.connect, store.switch
            calls = {"n": 0}

            def flaky(path, *a, **k):
                if os.path.normcase(os.path.abspath(path)) == bad:
                    raise _sqlite3.DatabaseError("плохая база")
                return real_connect(path, *a, **k)

            def switch(base_id):
                calls["n"] += 1
                if calls["n"] == 2:  # возврат current.json не удался
                    raise OSError("диск недоступен")
                return real_switch(base_id)

            monkeypatch.setattr(db, "connect", flaky)
            monkeypatch.setattr(store, "switch", switch)
            m = _ask(ws, {"type": "bases.switch", "req": 3, "id": first})
            assert m["type"] == "error"
            hub = c.app.state.hub
            assert hub.db_path == second_path
            assert _user_groups(hub.snapshot_msg()) == ["Вторая"]
            _make_group(ws, "Ещё", 4)
        finally:
            ws.__exit__(None, None, None)


def test_switch_db_falls_back_and_reports_double_failure(make_bclient, store, tmp_path, monkeypatch):
    with make_bclient() as c:
        hub = c.app.state.hub
        cur = hub.db_path
        real = db.connect
        other = str(tmp_path / "other.db")

        def bad_other(path, *a, **k):
            if path == other:
                raise _sqlite3.DatabaseError("не база")
            return real(path, *a, **k)

        monkeypatch.setattr(db, "connect", bad_other)
        with pytest.raises(_sqlite3.DatabaseError):
            hub.switch_db(other)
        assert hub.db_path == cur and hub._conn_ok()

        def always_bad(path, *a, **k):
            raise _sqlite3.DatabaseError("не база")

        monkeypatch.setattr(db, "connect", always_bad)
        with pytest.raises(RuntimeError) as ei:
            hub.switch_db(other)
        assert "Прежнюю базу" in str(ei.value) and "Перезапустите программу" in str(ei.value)
        monkeypatch.setattr(db, "connect", real)
        hub._ensure_open(cur)
        assert hub._conn_ok()


def _make_v2_db(path, group_name):
    s = db.SCHEMA
    a = s.index("    y           REAL,\n    new_name")
    b = s.index("\n);", a)
    c = _sqlite3.connect(path)
    c.executescript(s[:a] + "    y           REAL" + s[b:])
    c.execute("INSERT INTO settings(key, value) VALUES ('schema_version', '2')")
    c.execute("INSERT INTO groups(name, kind) VALUES ('!УДАЛЕНИЕ!', 'trash')")
    c.execute("INSERT INTO groups(name, kind) VALUES (?, 'user')", (group_name,))
    c.commit()
    c.close()


def test_bases_restore_v2_backup_migrates(make_bclient, store):
    bdir = os.path.join(store.bases_dir(), store.current_id(), "backups")
    os.makedirs(bdir, exist_ok=True)
    _make_v2_db(os.path.join(bdir, "state-20200101-000000.db"), "Из v2")
    with make_bclient() as c:
        ws, _ = connect(c)
        try:
            m = _ask(ws, {"type": "bases.restore", "req": 1, "file": "state-20200101-000000.db"})
            assert m["type"] == "ack", m
            recv_type(ws, "reload")
        finally:
            ws.__exit__(None, None, None)
        hub = c.app.state.hub
        assert _user_groups(hub.snapshot_msg()) == ["Из v2"]
        ver = hub.conn.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()[0]
        assert _json.loads(ver) == db.SCHEMA_VERSION
        cols = {r[1] for r in hub.conn.execute("PRAGMA table_info(files)")}
        assert {"new_name", "converted_group_id"} <= cols


def test_interval_restored_when_base_fields_fail_after_write(make_bclient, store, monkeypatch):
    with make_bclient() as c:
        ws, _ = connect(c)
        try:
            hub = c.app.state.hub

            def boom(**kw):
                raise OSError("диск занят")

            monkeypatch.setattr(hub.state, "set_settings", boom)
            m = _ask(ws, {"type": "settings.set", "req": 1, "scan_interval_min": 6, "theme": "light"})
            assert m["type"] == "error"
            assert store.app_settings()["scan_interval_min"] == 10
        finally:
            ws.__exit__(None, None, None)


def test_debug_errors_ws_after_scan(make_client, monkeypatch, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("x", encoding="utf-8")
    real_scan = scanner.scan

    def fake_scan(conn, sources, dest, progress=lambda n: None):
        r = real_scan(conn, sources, dest, progress)
        r.errors.append((str(src / "bad"), "Отказано в доступе"))
        return r

    monkeypatch.setattr(scanner, "scan", fake_scan)
    with make_client(start_scanner=True) as c:
        ws, _ = connect(c)
        try:
            set_paths(ws, 1, sources=[str(src)])
            snap = recv_type(ws, "snapshot")
            for _ in range(50):
                if snap["files"]:
                    break
                ws.send_json({"type": "scan.now"})
                snap = recv_type(ws, "snapshot")
            assert snap["files"]
            ws.send_json({"type": "debug.errors", "req": 5})
            m = recv_type(ws, "debug.errors")
            assert m["req"] == 5
            it = [x for x in m["items"] if x["source"] == "скан"]
            assert it and it[0]["path"].endswith("bad") and "Отказано" in it[0]["message"]
            ws.send_json({"type": "debug.info", "req": 6})
            assert recv_type(ws, "debug")["log_dir"]
        finally:
            ws.__exit__(None, None, None)


def test_expand_errors_go_to_error_log(make_client, monkeypatch, tmp_path):
    with make_client() as c:
        src, hub, folder = _tree_setup(c, tmp_path)
        ws, _ = connect(c)
        try:
            shutil.rmtree(src / "Папка")
            ws.send_json({"type": "tree.expand", "req": 2, "file_id": folder["id"]})
            recv_type(ws, "error")
            ws.send_json({"type": "debug.errors", "req": 3})
            items = recv_type(ws, "debug.errors")["items"]
            assert items[0]["source"] == "скан" and items[0]["path"] == folder["path"]
        finally:
            ws.__exit__(None, None, None)


def test_expand_entry_failures_go_to_error_log(make_client, monkeypatch, tmp_path):
    with make_client() as c:
        src, hub, folder = _tree_setup(c, tmp_path)
        orig = scanner._list_level

        def fake(d, skip, failed, tick, errors=None):
            if errors is not None:
                errors.append((d + "\\in.txt", "Отказано"))
            return orig(d, skip, failed, tick, errors)

        monkeypatch.setattr(scanner, "_list_level", fake)
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "tree.expand", "req": 2, "file_id": folder["id"]})
            recv_type(ws, "ack")
            ws.send_json({"type": "debug.errors", "req": 3})
            items = recv_type(ws, "debug.errors")["items"]
            assert any(i["source"] == "скан" and i["message"] == "Отказано" for i in items)
        finally:
            ws.__exit__(None, None, None)


def test_apply_failures_go_to_error_log(make_client, monkeypatch, tmp_path):
    src, dest = tmp_path / "src", tmp_path / "dest"
    src.mkdir()
    dest.mkdir()
    (src / "a.txt").write_text("x", encoding="utf-8")
    with make_client(start_scanner=True) as c:
        ws, _ = connect(c)
        try:
            fid, gid = _setup_one_file(ws, src, dest)
            ws.send_json({"type": "files.assign", "file_ids": [fid], "group_id": gid})
            recv_type(ws, "patch")

            def fake_execute(conn, run_id, fs, **k):
                return applier.ApplyResult(done=0, failed=[{"src": r"C:\s\a.txt", "dst": r"C:\d\a.txt", "error": "занято"}])

            monkeypatch.setattr(applier, "execute", fake_execute)
            ws.send_json({"type": "apply.run", "req": 8, "token": preview_token(ws)})
            recv_type(ws, "apply_result")
            ws.send_json({"type": "debug.errors", "req": 9})
            items = recv_type(ws, "debug.errors")["items"]
            assert items[0]["source"] == "применение" and items[0]["message"] == "занято"
            assert items[0]["path"] == r"C:\s\a.txt"
        finally:
            ws.__exit__(None, None, None)


def test_debug_reveal_log_opens_log_dir(make_client, shell):
    with make_client() as c:
        ws, _ = connect(c)
        try:
            ws.send_json({"type": "debug.reveal_log", "req": 4})
            assert recv_type(ws, "ack")["req"] == 4
            assert shell.calls[-1] == ("reveal", c.app.state.hub.log_dir)
        finally:
            ws.__exit__(None, None, None)


def test_real_favicon_served_as_svg(tmp_path, shell):
    """Значок из web/ отдаётся с типом image/svg+xml, и страница на него ссылается."""
    from sorter.main import web_dir as real_web_dir
    app = create_app(str(tmp_path / "state.db"), real_web_dir(), shell=shell, start_scanner=False)
    with TestClient(app, headers={"origin": ORIGIN}) as c:
        r = c.get("/favicon.svg")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("image/svg+xml")
        assert 'href="favicon.svg"' in c.get("/").text
