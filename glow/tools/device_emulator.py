"""Демонстрационный PTY-эмулятор устройства для запуска Glow с флагом --device.

Создаёт пару псевдотерминалов через стандартный модуль ``pty`` (без socat
и сторонних пакетов), запускает ``main.py <program.glow> --device <slave>``
дочерним процессом, отправляет приветствие ``READY``, проверяет входящие
кадры формата ``F`` + 48 hex-цифр, отвечает ``OK`` или ``ERR`` и возвращает
код завершения дочернего процесса.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import pty
import select
import subprocess
import sys
import termios
import tty
from typing import Optional, Sequence

HEX_DIGITS = frozenset("0123456789abcdefABCDEF")


def is_valid_frame(frame: str) -> bool:
    """Проверяет формат кадра: 'F' и ровно 48 шестнадцатеричных символов."""
    return len(frame) == 49 and frame[0] == "F" and all(ch in HEX_DIGITS for ch in frame[1:])


def _process_buffer(master_fd: int, buf: bytearray) -> None:
    while True:
        idx = buf.find(b"\n")
        if idx == -1:
            return
        raw = bytes(buf[:idx])
        del buf[: idx + 1]
        frame = raw.rstrip(b"\r").decode("utf-8", errors="replace")
        if not frame:
            continue
        if is_valid_frame(frame):
            print(f"[эмулятор] принят кадр: {frame}", flush=True)
            os.write(master_fd, b"OK\n")
        else:
            print(f"[эмулятор] некорректный кадр: {frame}", flush=True)
            os.write(master_fd, b"ERR\n")


def run_emulator(program_path: str) -> int:
    """Запускает main.py в режиме устройства против PTY-эмулятора."""
    main_py = Path(__file__).resolve().parent.parent / "main.py"
    master_fd, slave_fd = pty.openpty()
    proc: Optional[subprocess.Popen[bytes]] = None
    buf = bytearray()

    try:
        # Переводим slave в raw заранее, чтобы READY\n не вернулся эхом на master.
        tty.setraw(slave_fd, termios.TCSANOW)
        slave_path = os.ttyname(slave_fd)

        os.write(master_fd, b"READY\n")
        proc = subprocess.Popen(
            [sys.executable, str(main_py), program_path, "--device", slave_path]
        )

        while True:
            ready, _, _ = select.select([master_fd], [], [], 0.05)
            if ready:
                try:
                    chunk = os.read(master_fd, 4096)
                except OSError:
                    chunk = b""
                if chunk:
                    buf.extend(chunk)
                    _process_buffer(master_fd, buf)
            if proc.poll() is not None:
                # Дочитываем остаток буфера после завершения дочернего процесса.
                while True:
                    ready, _, _ = select.select([master_fd], [], [], 0.0)
                    if not ready:
                        break
                    try:
                        chunk = os.read(master_fd, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    buf.extend(chunk)
                    _process_buffer(master_fd, buf)
                break

        return proc.wait()
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            proc.wait()
        for fd in (slave_fd, master_fd):
            try:
                os.close(fd)
            except OSError:
                pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="device_emulator",
        description="Локальный PTY-эмулятор LED-устройства для проверки Glow.",
    )
    parser.add_argument("program", help="путь к файлу программы (.glow)")
    args = parser.parse_args(argv)
    return run_emulator(args.program)


if __name__ == "__main__":
    raise SystemExit(main())
