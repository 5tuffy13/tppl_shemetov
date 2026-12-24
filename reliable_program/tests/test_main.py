import argparse
import os
import runpy
import socket
import struct
import sys
import threading
import time
from pathlib import Path

import pytest

import main
from fake_server import FakeTCPServer, make_s1_packet, make_s2_packet, recv_cmd


def _free_closed_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@pytest.fixture
def fast_timeouts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "CONNECT_TIMEOUT", 0.15)
    monkeypatch.setattr(main, "AUTH_TIMEOUT", 0.15)
    monkeypatch.setattr(main, "GET_TIMEOUT", 0.08)
    monkeypatch.setattr(main, "GET_GRACE", 0.08)
    monkeypatch.setattr(main, "LEFTOVER_WAIT", 0.015)
    monkeypatch.setattr(main, "RETRY_MIN", 0.01)
    monkeypatch.setattr(main, "RETRY_MAX", 0.04)


def test_checksum_ok() -> None:
    assert not main.checksum_ok(b"")
    pkt1 = make_s1_packet(1770000000000000, 22.5, 1013)
    assert main.checksum_ok(pkt1)
    assert not main.checksum_ok(make_s1_packet(1770000000000000, 22.5, 1013, bad_checksum=True))

    pkt2 = make_s2_packet(1770000000000000, 1, -2, 3)
    assert main.checksum_ok(pkt2)
    corrupted = bytes([pkt2[0] ^ 1]) + pkt2[1:]
    assert not main.checksum_ok(corrupted)


def test_recv_exact_success_and_zero() -> None:
    a, b = socket.socketpair()
    try:
        assert main.recv_exact(a, 0, 0.1) == b""
        b.sendall(b"hel")
        b.sendall(b"lo")
        assert main.recv_exact(a, 5, 0.5) == b"hello"
    finally:
        a.close()
        b.close()


def test_recv_exact_eof_and_partial() -> None:
    a, b = socket.socketpair()
    try:
        b.close()
        with pytest.raises(main.ConnectionClosed) as exc_info:
            main.recv_exact(a, 4, 0.2)
        assert exc_info.value.partial == 0
    finally:
        a.close()

    a, b = socket.socketpair()
    try:
        b.sendall(b"ab")
        b.close()
        with pytest.raises(main.ConnectionClosed) as exc_info2:
            main.recv_exact(a, 5, 0.2)
        assert exc_info2.value.partial == 2
    finally:
        a.close()


def test_recv_exact_timeouts() -> None:
    a, b = socket.socketpair()
    try:
        with pytest.raises(main.ConnectionClosed) as exc_zero:
            main.recv_exact(a, 3, 0.0)
        assert exc_zero.value.partial == 0

        with pytest.raises(main.ConnectionClosed) as exc_timeout:
            main.recv_exact(a, 3, 0.03)
        assert exc_timeout.value.partial == 0

        b.sendall(b"x")
        with pytest.raises(main.ConnectionClosed) as exc_partial:
            main.recv_exact(a, 3, 0.03)
        assert exc_partial.value.partial == 1
    finally:
        a.close()
        b.close()


def test_recv_exact_oserror_paths() -> None:
    class BrokenSocket:
        def __init__(self, fail_on_call: int) -> None:
            self.calls = 0
            self.fail_on_call = fail_on_call

        def settimeout(self, _t: float) -> None:
            pass

        def recv(self, _n: int) -> bytes:
            self.calls += 1
            if self.calls >= self.fail_on_call:
                raise OSError("reset")
            return b"ab"

    with pytest.raises(OSError):
        main.recv_exact(BrokenSocket(1), 4, 0.2)  # type: ignore[arg-type]

    with pytest.raises(main.ConnectionClosed) as exc_info:
        main.recv_exact(BrokenSocket(2), 4, 0.2)  # type: ignore[arg-type]
    assert exc_info.value.partial == 2


def test_parse_valid() -> None:
    ts = 1770000000123456
    pkt1 = make_s1_packet(ts, 23.5, 1012)
    parsed1 = main.parse_valid(pkt1, main.SERVER1)
    assert parsed1 is not None
    assert parsed1[0] == ts
    assert parsed1[1][0] == pytest.approx(23.5, rel=1e-6)
    assert parsed1[1][1] == 1012

    assert main.parse_valid(pkt1[:-1], main.SERVER1) is None
    assert main.parse_valid(make_s1_packet(ts, 23.5, 1012, bad_checksum=True), main.SERVER1) is None

    pkt2 = make_s2_packet(ts, -10, 0, 42)
    parsed2 = main.parse_valid(pkt2, main.SERVER2)
    assert parsed2 == (ts, (-10, 0, 42))
    assert main.parse_valid(pkt2 + b"\x00", main.SERVER2) is None


def test_is_plausible() -> None:
    ts = 1770000000000000
    assert main.is_plausible(main.TS_MIN_US, (-50.0, 500), main.SERVER1)
    assert main.is_plausible(main.TS_MAX_US, (100.0, 1500), main.SERVER1)
    assert not main.is_plausible(main.TS_MIN_US - 1, (20.0, 1000), main.SERVER1)
    assert not main.is_plausible(main.TS_MAX_US + 1, (20.0, 1000), main.SERVER1)
    assert not main.is_plausible(ts, (999.99, -500), main.SERVER1)
    assert not main.is_plausible(ts, (20.0, 1501), main.SERVER1)
    assert not main.is_plausible(ts, (float("nan"), 1000), main.SERVER1)
    assert not main.is_plausible(ts, (float("inf"), 1000), main.SERVER1)

    assert main.is_plausible(ts, (-500, 0, 500), main.SERVER2)
    assert not main.is_plausible(ts, (501, 0, 0), main.SERVER2)
    assert not main.is_plausible(ts, (0, -501, 0), main.SERVER2)


def test_has_leftover(fast_timeouts: None) -> None:
    a, b = socket.socketpair()
    try:
        assert not main.has_leftover(a)
        b.sendall(b"Z")
        assert main.has_leftover(a)
        assert a.recv(1) == b"Z"
        b.close()
        assert not main.has_leftover(a)
    finally:
        a.close()
    assert not main.has_leftover(a)


def test_render_and_format_summary(tmp_path: Path) -> None:
    assert main.render_temp_pressure(1770000000000000, (23.4, 1010)) == "1770000000000000,23.40,1010"
    assert main.render_accel(1770000000000000, (1, -2, 3)) == "1770000000000000,1,-2,3"

    c1 = main.Collector(str(tmp_path / "a.csv"), main.SERVER1.header)
    c2 = main.Collector(str(tmp_path / "b.csv"), main.SERVER2.header)
    try:
        c1.received, c1.valid, c1.saved = 10, 8, 7
        c2.received, c2.valid, c2.saved = 5, 5, 4
        assert main.format_summary([c1, c2], main.SPECS) == (
            "server1: received=10, valid=8, saved=7\n"
            "server2: received=5, valid=5, saved=4"
        )
    finally:
        c1.close()
        c2.close()


def test_positive_seconds_and_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    assert main.positive_seconds("120") == 120.0
    assert main.positive_seconds("0.5") == 0.5
    for bad in ("0", "-1.5", "nan", "inf", "-inf", "abc"):
        with pytest.raises(argparse.ArgumentTypeError):
            main.positive_seconds(bad)
        with pytest.raises(SystemExit) as exc_info:
            main.build_parser().parse_args(["--duration", bad])
        assert exc_info.value.code == 2

    monkeypatch.setattr(main, "DEFAULT_DURATION", 12.5)
    args = main.build_parser().parse_args([])
    assert args.duration == 12.5


def test_collector_dedup_and_close(tmp_path: Path) -> None:
    csv_path = tmp_path / "out.csv"
    col = main.Collector(str(csv_path), main.SERVER1.header)
    col.count_received()
    col.count_valid()
    assert col.save("1770000000000000,25.00,1010") is True
    assert col.save("1770000000000000,25.00,1010") is False
    assert col.received == 1
    assert col.valid == 1
    assert col.saved == 1
    col.close()
    col.close()
    assert csv_path.read_text(encoding="utf-8") == (
        "timestamp_us,temperature,pressure\n"
        "1770000000000000,25.00,1010\n"
    )


def test_probe_host_and_resolve_hosts(fast_timeouts: None) -> None:
    def ok_handler(conn, _addr, _idx, _stop):
        if recv_cmd(conn, 6) == main.AUTH_KEY:
            conn.sendall(main.GRANTED)

    def bad_handler(conn, _addr, _idx, _stop):
        recv_cmd(conn, 6)
        conn.sendall(b"nope!!!")

    with FakeTCPServer(ok_handler) as srv_ok, FakeTCPServer(bad_handler) as srv_bad:
        dead_port = _free_closed_port()
        assert main.probe_host(srv_ok.port, ["127.0.0.1"]) == "127.0.0.1"
        assert main.probe_host(srv_bad.port, ["127.0.0.1", "localhost"]) == "localhost"
        assert main.probe_host(dead_port, ["127.0.0.1", "fallback.local"]) == "fallback.local"
        assert main.probe_host(dead_port, []) == main.FALLBACK_HOST

        specs = (
            main.SERVER1._replace(port=srv_ok.port),
            main.SERVER2._replace(port=srv_bad.port),
        )
        resolved = main.resolve_hosts(specs, candidates=["127.0.0.1"], timeout=0.1)
        assert resolved == {"server1": "127.0.0.1", "server2": "127.0.0.1"}


def test_reconnect_after_bad_checksum(fast_timeouts: None, tmp_path: Path) -> None:
    ts_base = 1770000000000000
    lock = threading.Lock()
    conn_scripts = []

    def handler(conn, _addr, idx, stop):
        if recv_cmd(conn, 6) != main.AUTH_KEY:
            return
        conn.sendall(main.GRANTED)
        step = 0
        while not stop.is_set():
            if recv_cmd(conn, 3) != main.GET_CMD:
                break
            step += 1
            with lock:
                conn_scripts.append((idx, step))
            if idx == 1:
                if step == 1:
                    conn.sendall(make_s1_packet(ts_base + 1, 21.0, 1000))
                elif step == 2:
                    conn.sendall(make_s1_packet(ts_base + 2, 22.0, 1001, bad_checksum=True))
                else:
                    # Не должно вызываться, т.к. клиент обязан разорвать соединение
                    conn.sendall(make_s1_packet(ts_base + 99, 23.0, 1002))
            else:
                conn.sendall(make_s1_packet(ts_base + idx * 10 + step, 24.0, 1005))

    with FakeTCPServer(handler) as srv:
        spec = main.SERVER1._replace(port=srv.port)
        cols = main.collect([spec], {"server1": srv.host}, 0.2, out_dir=str(tmp_path), workers=1)

    col = cols[0]
    assert srv.total_connections >= 2
    assert col.received >= 3
    assert col.valid >= 2
    assert col.saved >= 2
    # На первом соединении после битого 2-го пакета 3-й get не отправлялся
    assert all(not (c == 1 and s > 2) for c, s in conn_scripts)


def test_poisoned_packet_keeps_connection(fast_timeouts: None, tmp_path: Path) -> None:
    ts = 1770000000000000
    done = threading.Event()

    def handler(conn, _addr, idx, _stop):
        if idx > 1:
            return
        if recv_cmd(conn, 6) != main.AUTH_KEY:
            return
        conn.sendall(main.GRANTED)
        packets = [
            make_s1_packet(ts + 1, 25.0, 1010),
            make_s1_packet(ts + 2, 999.99, -500),
            make_s1_packet(ts + 3, 26.0, 1011),
        ]
        for pkt in packets:
            if recv_cmd(conn, 3) != main.GET_CMD:
                break
            conn.sendall(pkt)
        done.set()

    with FakeTCPServer(handler) as srv:
        spec = main.SERVER1._replace(port=srv.port)
        cols = main.collect([spec], {"server1": srv.host}, 0.15, out_dir=str(tmp_path), workers=1)

    assert done.is_set()
    col = cols[0]
    assert col.received == 3
    assert col.valid == 3
    assert col.saved == 2
    lines = (tmp_path / "temp_pressure.csv").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    assert "999.99" not in "\n".join(lines)


def test_29_byte_leftover_and_partial_and_silent(fast_timeouts: None, tmp_path: Path) -> None:
    ts = 1770000000000000

    def handler(conn, _addr, idx, stop):
        if recv_cmd(conn, 6) != main.AUTH_KEY:
            return
        conn.sendall(main.GRANTED)
        if idx == 1:
            if recv_cmd(conn, 3) == main.GET_CMD:
                # 15-байтный пакет + 14-байтный хвост = 29 байт
                pkt = make_s1_packet(ts + 1, 20.0, 1000)
                conn.sendall(pkt + pkt[:14])
        elif idx == 2:
            if recv_cmd(conn, 3) == main.GET_CMD:
                # Неполный пакет + EOF
                conn.sendall(b"\x01\x02\x03\x04\x05")
        elif idx == 3:
            if recv_cmd(conn, 3) == main.GET_CMD:
                # Молчание до таймаута клиента
                stop.wait(0.3)
        else:
            if recv_cmd(conn, 3) == main.GET_CMD:
                conn.sendall(make_s1_packet(ts + 100 + idx, 21.5, 1005))

    with FakeTCPServer(handler) as srv:
        spec = main.SERVER1._replace(port=srv.port)
        cols = main.collect([spec], {"server1": srv.host}, 0.35, out_dir=str(tmp_path), workers=1)

    col = cols[0]
    assert col.received >= 3  # 29B + partial 5B + valid(s); silent timeout did not count as received
    assert col.valid >= 1
    assert col.saved >= 1


def test_auth_failure_and_silent_timeout_does_not_count_received(
    fast_timeouts: None, tmp_path: Path
) -> None:
    def silent_handler(conn, _addr, _idx, stop):
        if recv_cmd(conn, 6) != main.AUTH_KEY:
            return
        conn.sendall(main.GRANTED)
        if recv_cmd(conn, 3) == main.GET_CMD:
            stop.wait(0.3)

    with FakeTCPServer(silent_handler) as srv:
        spec = main.SERVER1._replace(port=srv.port)
        cols = main.collect([spec], {"server1": srv.host}, 0.12, out_dir=str(tmp_path), workers=1)
    assert cols[0].received == 0

    def bad_auth_handler(conn, _addr, _idx, _stop):
        recv_cmd(conn, 6)
        conn.sendall(b"denied!")

    with FakeTCPServer(bad_auth_handler) as srv_bad:
        spec_bad = main.SERVER1._replace(port=srv_bad.port)
        cols_bad = main.collect(
            [spec_bad], {"server1": srv_bad.host}, 0.1, out_dir=str(tmp_path), workers=1
        )
    assert cols_bad[0].received == 0


def test_refused_port_isolation_between_servers(fast_timeouts: None, tmp_path: Path) -> None:
    ts = 1770000000000000
    closed_port = _free_closed_port()

    def s2_handler(conn, _addr, idx, stop):
        if recv_cmd(conn, 6) != main.AUTH_KEY:
            return
        conn.sendall(main.GRANTED)
        step = 0
        while not stop.is_set():
            if recv_cmd(conn, 3) != main.GET_CMD:
                break
            step += 1
            conn.sendall(make_s2_packet(ts + idx * 100 + step, 1, 2, 3))

    with FakeTCPServer(s2_handler) as srv2:
        specs = (
            main.SERVER1._replace(port=closed_port),
            main.SERVER2._replace(port=srv2.port),
        )
        hosts = {"server1": "127.0.0.1", "server2": srv2.host}
        cols = main.collect(specs, hosts, 0.2, out_dir=str(tmp_path), workers=2)

    assert cols[0].received == 0
    assert cols[1].saved >= 1


def test_duplicates_implausible_and_connection_limit(
    fast_timeouts: None, tmp_path: Path
) -> None:
    ts = 1770000000000000

    def handler(conn, _addr, _idx, stop):
        if recv_cmd(conn, 6) != main.AUTH_KEY:
            return
        conn.sendall(main.GRANTED)
        seq = [
            make_s2_packet(ts, 10, 20, 30),
            make_s2_packet(ts, 10, 20, 30),          # дубликат
            make_s2_packet(1000, 10, 20, 30),        # ts вне окна
            make_s2_packet(ts + 1, 9999, 20, 30),    # x вне диапазона
        ]
        pos = 0
        while not stop.is_set():
            if recv_cmd(conn, 3) != main.GET_CMD:
                break
            conn.sendall(seq[pos % len(seq)])
            pos += 1
            stop.wait(0.01)

    with FakeTCPServer(handler) as srv:
        spec = main.SERVER2._replace(port=srv.port)
        t0 = time.monotonic()
        cols = main.collect([spec], {"server2": srv.host}, 0.2, out_dir=str(tmp_path), workers=4)
        elapsed = time.monotonic() - t0

    assert srv.max_active_connections <= 4
    assert elapsed < 1.5
    col = cols[0]
    assert col.valid >= 4
    assert col.saved == 1
    lines = (tmp_path / "accel.csv").read_text(encoding="utf-8").splitlines()
    assert lines == ["timestamp_us,x,y,z", f"{ts},10,20,30"]


def test_collect_csv_open_error_closes_previous(tmp_path: Path) -> None:
    (tmp_path / "accel.csv").mkdir()
    with pytest.raises(OSError):
        main.collect(main.SPECS, {"server1": "127.0.0.1", "server2": "127.0.0.1"}, 0.1, out_dir=str(tmp_path))


def test_run_session_and_worker_edge_branches(
    fast_timeouts: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    col = main.Collector(str(tmp_path / "edge.csv"), main.SERVER1.header)
    try:
        # 1) Deadline уже прошёл -> цикл внутри run_session не делает get
        def auth_only(conn, _addr, _idx, _stop):
            if recv_cmd(conn, 6) == main.AUTH_KEY:
                conn.sendall(main.GRANTED)

        with FakeTCPServer(auth_only) as srv:
            spec = main.SERVER1._replace(port=srv.port)
            stop = threading.Event()
            assert main.run_session(spec, srv.host, col, stop, time.monotonic() - 0.01) is True

        # 2) Ошибка на auth sendall -> run_session возвращает False
        class FakeConn:
            def __init__(self, fail_step: int) -> None:
                self.step = 0
                self.fail_step = fail_step
                self.closed = False

            def settimeout(self, _t: float) -> None:
                pass

            def sendall(self, _data: bytes) -> None:
                self.step += 1
                if self.step == self.fail_step:
                    raise OSError("send failed")

            def recv(self, _n: int) -> bytes:
                return main.GRANTED

            def close(self) -> None:
                self.closed = True

        fake1 = FakeConn(fail_step=1)
        monkeypatch.setattr(socket, "create_connection", lambda *_a, **_kw: fake1)
        assert main.run_session(main.SERVER1, "127.0.0.1", col, threading.Event(), time.monotonic() + 1.0) is False
        assert fake1.closed

        # 3) Ошибка на sendall(GET_CMD) после успешной авторизации -> break -> True
        fake2 = FakeConn(fail_step=2)
        monkeypatch.setattr(socket, "create_connection", lambda *_a, **_kw: fake2)
        assert main.run_session(main.SERVER1, "127.0.0.1", col, threading.Event(), time.monotonic() + 1.0) is True
        assert fake2.closed

        # 4) stop_event прерывает ожидание backoff в run_worker
        stop2 = threading.Event()
        monkeypatch.setattr(main, "run_session", lambda *_a, **_kw: False)
        timer = threading.Timer(0.02, stop2.set)
        timer.start()
        main.run_worker(main.SERVER1, "127.0.0.1", col, stop2, time.monotonic() + 2.0)
        timer.join()

        # 5) deadline истекает сразу после failed run_session в run_worker
        calls = {"n": 0}

        def fail_once(*_a, **_kw) -> bool:
            calls["n"] += 1
            time.sleep(0.05)
            return False

        monkeypatch.setattr(main, "run_session", fail_once)
        main.run_worker(main.SERVER1, "127.0.0.1", col, threading.Event(), time.monotonic() + 0.03)
        assert calls["n"] == 1
    finally:
        col.close()


def test_main_cli_success_error_and_dunder_main(
    fast_timeouts: None,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ts = 1770000000000000

    def s1_handler(conn, _addr, idx, _stop):
        if recv_cmd(conn, 6) != main.AUTH_KEY:
            return
        conn.sendall(main.GRANTED)
        if recv_cmd(conn, 3) == main.GET_CMD:
            conn.sendall(make_s1_packet(ts + idx, 23.0, 1013))

    def s2_handler(conn, _addr, idx, _stop):
        if recv_cmd(conn, 6) != main.AUTH_KEY:
            return
        conn.sendall(main.GRANTED)
        if recv_cmd(conn, 3) == main.GET_CMD:
            conn.sendall(make_s2_packet(ts + idx, 1, 2, 3))

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main, "WORKERS_PER_SERVER", 1)

    with FakeTCPServer(s1_handler) as srv1, FakeTCPServer(s2_handler) as srv2:
        specs = (
            main.SERVER1._replace(port=srv1.port),
            main.SERVER2._replace(port=srv2.port),
        )
        monkeypatch.setattr(main, "SPECS", specs)
        monkeypatch.setattr(
            main,
            "resolve_hosts",
            lambda _s: {"server1": srv1.host, "server2": srv2.host},
        )
        rc = main.main(["--duration", "0.15"])
        assert rc == 0

    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 2
    assert out[0].startswith("server1: received=")
    assert out[1].startswith("server2: received=")
    assert (tmp_path / "temp_pressure.csv").exists()
    assert (tmp_path / "accel.csv").exists()

    # Ошибка создания CSV -> return 1, сообщение в stderr
    err_dir = tmp_path / "err_dir"
    err_dir.mkdir()
    (err_dir / "accel.csv").mkdir()
    monkeypatch.chdir(err_dir)
    monkeypatch.setattr(main, "resolve_hosts", lambda _s: {"server1": "127.0.0.1", "server2": "127.0.0.1"})
    rc_err = main.main(["--duration", "0.1"])
    assert rc_err == 1
    assert "ошибка:" in capsys.readouterr().err

    # Дымовой тест __main__
    monkeypatch.setattr(sys, "argv", ["main.py", "--help"])
    with pytest.raises(SystemExit) as exc_info:
        runpy.run_module("main", run_name="__main__")
    assert exc_info.value.code == 0
    assert "usage: main.py" in capsys.readouterr().out
