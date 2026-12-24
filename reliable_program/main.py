import argparse
import collections
import concurrent.futures
import hashlib
import math
import os
import select
import socket
import struct
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

PRIMARY_HOST = "95.163.237.76"
FALLBACK_HOST = "84.237.21.36"
SERVER1_PORT = 5123
SERVER2_PORT = 5124
AUTH_KEY = b"isu_pt"
GRANTED = b"granted"
GET_CMD = b"get"
CONNECT_TIMEOUT = 2.0
AUTH_TIMEOUT = 3.0
GET_TIMEOUT = 2.5
GET_GRACE = 1.0
LEFTOVER_WAIT = 0.02
WORKERS_PER_SERVER = 4
DEFAULT_DURATION = 60.0
RETRY_MIN = 0.05
RETRY_MAX = 1.0
TS_MIN_US = 1704067200000000
TS_MAX_US = 1893456000000000
TEMP_RANGE = (-50.0, 100.0)
PRESSURE_RANGE = (500, 1500)
ACCEL_RANGE = (-500, 500)


def render_temp_pressure(ts: int, values: Tuple[float, int]) -> str:
    """Форматирует строку CSV для датчика температуры и давления."""
    return f"{ts},{values[0]:.2f},{values[1]}"


def render_accel(ts: int, values: Tuple[int, int, int]) -> str:
    """Форматирует строку CSV для акселерометра."""
    return f"{ts},{values[0]},{values[1]},{values[2]}"


ServerSpec = collections.namedtuple(
    "ServerSpec", "name port size fields ranges csv_name header render"
)

SERVER1 = ServerSpec(
    "server1",
    SERVER1_PORT,
    15,
    ">fh",
    (TEMP_RANGE, PRESSURE_RANGE),
    "temp_pressure.csv",
    "timestamp_us,temperature,pressure\n",
    render_temp_pressure,
)

SERVER2 = ServerSpec(
    "server2",
    SERVER2_PORT,
    21,
    ">iii",
    (ACCEL_RANGE, ACCEL_RANGE, ACCEL_RANGE),
    "accel.csv",
    "timestamp_us,x,y,z\n",
    render_accel,
)

SPECS = (SERVER1, SERVER2)


class ConnectionClosed(Exception):
    """Разрыв соединения или таймаут до чтения ожидаемого числа байт."""

    def __init__(self, message: str = "соединение закрыто", partial: int = 0) -> None:
        super().__init__(message)
        self.partial = partial


def checksum_ok(packet: bytes) -> bool:
    """Проверяет однобайтовую контрольную сумму по модулю 256."""
    if not packet:
        return False
    return sum(packet[:-1]) % 256 == packet[-1]


def recv_exact(sock: socket.socket, size: int, timeout: float) -> bytes:
    """Читает ровно size байт в пределах общего таймаута timeout."""
    if size <= 0:
        return b""
    end = time.monotonic() + timeout
    buf = bytearray()
    while len(buf) < size:
        remaining = end - time.monotonic()
        if remaining <= 0:
            raise ConnectionClosed("таймаут чтения", partial=len(buf))
        sock.settimeout(remaining)
        try:
            chunk = sock.recv(size - len(buf))
        except socket.timeout as exc:
            raise ConnectionClosed("таймаут чтения", partial=len(buf)) from exc
        except OSError as exc:
            if buf:
                raise ConnectionClosed("ошибка сокета при дочитывании", partial=len(buf)) from exc
            raise
        if not chunk:
            raise ConnectionClosed("неожиданный EOF", partial=len(buf))
        buf.extend(chunk)
    return bytes(buf)


def parse_valid(
    packet: bytes, spec: ServerSpec
) -> Optional[Tuple[int, Tuple[Any, ...]]]:
    """Проверяет длину и контрольную сумму пакета, распаковывает поля."""
    if len(packet) != spec.size or not checksum_ok(packet):
        return None
    (ts,) = struct.unpack(">Q", packet[:8])
    values = struct.unpack(spec.fields, packet[8:-1])
    return ts, values


def is_plausible(ts: int, values: Sequence[float], spec: ServerSpec) -> bool:
    """Проверяет попадание метки времени и значений в правдоподобные диапазоны."""
    if not (TS_MIN_US <= ts <= TS_MAX_US):
        return False
    for val, (lo, hi) in zip(values, spec.ranges):
        if not (lo <= val <= hi):
            return False
    return True


def has_leftover(sock: socket.socket) -> bool:
    """Проверяет, остались ли в сокете лишние непрочитанные байты ответа."""
    try:
        readable, _, _ = select.select([sock], [], [], LEFTOVER_WAIT)
        if not readable:
            return False
        peek = sock.recv(1, socket.MSG_PEEK)
        return len(peek) > 0
    except (OSError, ValueError):
        return False


def probe_host(
    port: int,
    candidates: Sequence[str],
    timeout: Optional[float] = None,
) -> str:
    """Выбирает первый хост из candidates, отвечающий на AUTH_KEY строкой GRANTED."""
    connect_timeout = CONNECT_TIMEOUT if timeout is None else timeout
    for host in candidates:
        sock = None
        try:
            sock = socket.create_connection((host, port), timeout=connect_timeout)
            sock.settimeout(AUTH_TIMEOUT)
            sock.sendall(AUTH_KEY)
            reply = recv_exact(sock, len(GRANTED), AUTH_TIMEOUT)
            if reply == GRANTED:
                return host
        except (OSError, ConnectionClosed):
            pass
        finally:
            if sock is not None:
                sock.close()
    return candidates[-1] if candidates else FALLBACK_HOST


def resolve_hosts(
    specs: Sequence[ServerSpec],
    candidates: Optional[Sequence[str]] = None,
    timeout: Optional[float] = None,
) -> Dict[str, str]:
    """Параллельно определяет рабочий хост для каждого сервера."""
    hosts_to_try = (
        (PRIMARY_HOST, FALLBACK_HOST) if candidates is None else tuple(candidates)
    )
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(specs))) as pool:
        futures = {
            spec.name: pool.submit(probe_host, spec.port, hosts_to_try, timeout)
            for spec in specs
        }
        return {name: fut.result() for name, fut in futures.items()}


class Collector:
    """Потокобезопасная потоковая запись уникальных валидных записей в CSV."""

    def __init__(self, path: str, header: str) -> None:
        self._file = open(path, "w", newline="", encoding="utf-8")
        self._file.write(header)
        self._file.flush()
        self._lock = threading.Lock()
        self._seen = set()
        self.received = 0
        self.valid = 0
        self.saved = 0

    def count_received(self) -> None:
        """Увеличивает счётчик прочитанных пакетов."""
        with self._lock:
            self.received += 1

    def count_valid(self) -> None:
        """Увеличивает счётчик пакетов, прошедших проверку целостности."""
        with self._lock:
            self.valid += 1

    def save(self, row: str) -> bool:
        """Записывает строку в CSV с flush, если такого дайджеста ещё не было."""
        digest = hashlib.blake2b(row.encode("utf-8"), digest_size=16).digest()
        with self._lock:
            if digest in self._seen:
                return False
            self._seen.add(digest)
            self._file.write(row + "\n")
            self._file.flush()
            self.saved += 1
            return True

    def close(self) -> None:
        """Закрывает файл CSV, если он ещё открыт."""
        with self._lock:
            if not self._file.closed:
                self._file.close()


def run_session(
    spec: ServerSpec,
    host: str,
    collector: Collector,
    stop_event: threading.Event,
    deadline: float,
) -> bool:
    """Проводит одну TCP-сессию сбора до разрыва, ошибки пакета или дедлайна."""
    timeout = max(0.05, min(CONNECT_TIMEOUT, deadline - time.monotonic() + GET_GRACE))
    sock = socket.create_connection((host, spec.port), timeout=timeout)
    try:
        sock.settimeout(timeout)
        try:
            sock.sendall(AUTH_KEY)
            reply = recv_exact(sock, len(GRANTED), AUTH_TIMEOUT)
        except (OSError, ConnectionClosed):
            return False
        if reply != GRANTED:
            return False

        while not stop_event.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            wait = min(GET_TIMEOUT, remaining + GET_GRACE)
            try:
                sock.settimeout(wait)
                sock.sendall(GET_CMD)
                packet = recv_exact(sock, spec.size, wait)
            except ConnectionClosed as exc:
                if exc.partial:
                    collector.count_received()
                break
            except OSError:
                break
            collector.count_received()
            if has_leftover(sock):
                break
            parsed = parse_valid(packet, spec)
            if parsed is None:
                break
            collector.count_valid()
            ts, values = parsed
            if is_plausible(ts, values, spec):
                collector.save(spec.render(ts, values))
        return True
    finally:
        sock.close()


def run_worker(
    spec: ServerSpec,
    host: str,
    collector: Collector,
    stop_event: threading.Event,
    deadline: float,
) -> None:
    """Рабочий цикл потока: переподключается до наступления дедлайна или стоп-сигнала."""
    delay = RETRY_MIN
    while not stop_event.is_set() and time.monotonic() < deadline:
        try:
            ok = run_session(spec, host, collector, stop_event, deadline)
        except OSError:
            ok = False
        if ok:
            delay = RETRY_MIN
            continue
        if stop_event.is_set() or time.monotonic() >= deadline:
            break
        wait_for = min(delay, max(0.0, deadline - time.monotonic()))
        if stop_event.wait(wait_for):
            break
        delay = min(RETRY_MAX, delay * 2.0)


def collect(
    specs: Sequence[ServerSpec],
    hosts: Dict[str, str],
    duration: float,
    out_dir: str = ".",
    workers: Optional[int] = None,
) -> List[Collector]:
    """Запускает параллельный сбор данных со всех серверов на duration секунд."""
    worker_count = WORKERS_PER_SERVER if workers is None else workers
    collectors: List[Collector] = []
    try:
        for spec in specs:
            path = os.path.join(out_dir, spec.csv_name)
            collectors.append(Collector(path, spec.header))
    except OSError:
        for col in collectors:
            col.close()
        raise

    stop_event = threading.Event()
    deadline = time.monotonic() + duration
    threads: List[threading.Thread] = []
    for spec, col in zip(specs, collectors):
        host = hosts[spec.name]
        for idx in range(worker_count):
            thread = threading.Thread(
                target=run_worker,
                args=(spec, host, col, stop_event, deadline),
                name=f"{spec.name}-worker-{idx}",
                daemon=True,
            )
            thread.start()
            threads.append(thread)

    for thread in threads:
        remaining = max(0.0, deadline - time.monotonic()) + GET_GRACE + 1.0
        thread.join(timeout=remaining)

    stop_event.set()
    for thread in threads:
        thread.join(timeout=3.0)

    for col in collectors:
        col.close()

    return collectors


def format_summary(
    collectors: Sequence[Collector], specs: Sequence[ServerSpec]
) -> str:
    """Форматирует итоговый отчёт в две строки для stdout."""
    lines = [
        f"{spec.name}: received={col.received}, valid={col.valid}, saved={col.saved}"
        for spec, col in zip(specs, collectors)
    ]
    return "\n".join(lines)


def positive_seconds(text: str) -> float:
    """Проверяет аргумент --duration: конечное положительное число секунд."""
    try:
        value = float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"некорректная длительность {text!r}: ожидается положительное число секунд"
        ) from exc
    if not math.isfinite(value) or value <= 0.0:
        raise argparse.ArgumentTypeError(
            f"длительность должна быть конечным положительным числом, получено {text!r}"
        )
    return value


def build_parser() -> argparse.ArgumentParser:
    """Создаёт парсер аргументов командной строки."""
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="Надёжный параллельный сборщик телеметрии с двух учебных TCP-серверов.",
    )
    parser.add_argument(
        "--duration",
        type=positive_seconds,
        default=DEFAULT_DURATION,
        metavar="SECONDS",
        help="длительность сбора данных в секундах (по умолчанию %(default)s)",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Точка входа CLI: выбирает хосты, собирает данные и печатает итог."""
    parser = build_parser()
    args = parser.parse_args(argv)
    hosts = resolve_hosts(SPECS)
    try:
        collectors = collect(SPECS, hosts, args.duration)
    except OSError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1
    print(format_summary(collectors, SPECS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
