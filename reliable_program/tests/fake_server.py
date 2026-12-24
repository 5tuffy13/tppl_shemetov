import socket
import struct
import threading
from typing import Callable, List, Optional, Set, Tuple


def with_checksum(payload: bytes) -> bytes:
    """Добавляет 1-байтовую контрольную сумму по модулю 256 в конец пакета."""
    return payload + bytes([sum(payload) % 256])


def make_s1_packet(
    ts: int,
    temperature: float,
    pressure: int,
    bad_checksum: bool = False,
) -> bytes:
    """Собирает 15-байтный пакет для server1."""
    payload = struct.pack(">Qfh", ts, temperature, pressure)
    pkt = with_checksum(payload)
    if bad_checksum:
        pkt = pkt[:-1] + bytes([(pkt[-1] ^ 0xFF)])
    return pkt


def make_s2_packet(
    ts: int,
    x: int,
    y: int,
    z: int,
    bad_checksum: bool = False,
) -> bytes:
    """Собирает 21-байтный пакет для server2."""
    payload = struct.pack(">Qiii", ts, x, y, z)
    pkt = with_checksum(payload)
    if bad_checksum:
        pkt = pkt[:-1] + bytes([(pkt[-1] ^ 0xFF)])
    return pkt


def recv_cmd(conn: socket.socket, size: int) -> bytes:
    """Читает ровно size байт или возвращает неполный буфер при EOF/ошибке."""
    buf = bytearray()
    while len(buf) < size:
        try:
            chunk = conn.recv(size - len(buf))
        except OSError:
            break
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


ConnectionHandler = Callable[[socket.socket, Tuple[str, int], int, threading.Event], None]


class FakeTCPServer:
    """Локальный многопоточный TCP-сервер для тестирования без реальной сети."""

    def __init__(self, handler: ConnectionHandler) -> None:
        self._handler = handler
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(32)
        self._sock.settimeout(0.05)
        self.host = "127.0.0.1"
        self.port: int = self._sock.getsockname()[1]

        self.total_connections = 0
        self.active_connections = 0
        self.max_active_connections = 0

        self._clients: Set[socket.socket] = set()
        self._threads: List[threading.Thread] = []
        self._accept_thread = threading.Thread(
            target=self._accept_loop,
            name=f"fake-server-{self.port}-accept",
            daemon=True,
        )
        self._accept_thread.start()

    def _accept_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            conn.settimeout(1.0)
            with self._lock:
                self.total_connections += 1
                conn_idx = self.total_connections
                self.active_connections += 1
                if self.active_connections > self.max_active_connections:
                    self.max_active_connections = self.active_connections
                self._clients.add(conn)
            thread = threading.Thread(
                target=self._run_client,
                args=(conn, addr, conn_idx),
                name=f"fake-server-{self.port}-conn-{conn_idx}",
                daemon=True,
            )
            with self._lock:
                self._threads.append(thread)
            thread.start()

    def _run_client(
        self,
        conn: socket.socket,
        addr: Tuple[str, int],
        conn_idx: int,
    ) -> None:
        try:
            self._handler(conn, addr, conn_idx, self._stop_event)
        except OSError:
            pass
        finally:
            with self._lock:
                self._clients.discard(conn)
                self.active_connections -= 1
            try:
                conn.close()
            except OSError:
                pass

    def stop(self) -> None:
        """Останавливает сервер, закрывает активные сокеты и ждёт завершения потоков."""
        self._stop_event.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._accept_thread.join(timeout=2.0)
        with self._lock:
            clients = list(self._clients)
            threads = list(self._threads)
        for conn in clients:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass
        for thread in threads:
            thread.join(timeout=2.0)

    def __enter__(self) -> "FakeTCPServer":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.stop()
