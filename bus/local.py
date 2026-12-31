"""Running a free language model on this computer.

If there's a model in data/model, the server starts it and stops it again. Nothing leaves the
computer, and nothing costs money.
"""

import asyncio
import contextlib
import os
import socket
import subprocess
import sys
from pathlib import Path

import httpx


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _end_together(process: subprocess.Popen) -> object | None:
    """Make Windows stop the model when this program ends, even if it's closed suddenly.

    Otherwise the model stays behind and keeps its memory. Returns something to hold on to.
    """
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    windows = ctypes.WinDLL("kernel32", use_last_error=True)
    windows.CreateJobObjectW.restype = wintypes.HANDLE
    windows.SetInformationJobObject.argtypes = (
        *(wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD),
    )
    windows.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    job = windows.CreateJobObjectW(None, None)
    # The settings are 144 bytes on 64-bit Windows, with the flags at byte 16.
    settings = (ctypes.c_byte * 144)()
    ctypes.c_uint32.from_buffer(settings, 16).value = 0x2000  # stop everything when it closes
    windows.SetInformationJobObject(job, 9, settings, len(settings))
    windows.AssignProcessToJobObject(job, int(process._handle))
    return job


class LocalModel:
    def __init__(self, folder: Path) -> None:
        self.weights = next(iter(sorted(folder.glob("*.gguf"))), None)
        # The folder also has a file called llama-server-impl.dll.
        programs = [p for p in folder.glob("llama*/llama-server*") if p.stem == "llama-server"]
        self.program = programs[0] if programs else None
        self.process: subprocess.Popen | None = None
        self.url = ""

    def __bool__(self) -> bool:
        return bool(self.weights and self.program)

    async def start(self, patience: float = 90) -> bool:
        """True once it's ready for questions."""
        port = _free_port()
        # Half the threads are real cores. Using more makes it slower, and the rest of the
        # computer slower too.
        cores = max(2, (os.cpu_count() or 4) // 2)
        self.process = subprocess.Popen(
            [
                *(str(self.program), "--model", str(self.weights)),
                *("--host", "127.0.0.1", "--port", str(port)),
                *("--threads", str(cores), "--ctx-size", "4096", "--parallel", "2"),
                *(
                    "--load-mode",
                    "none",
                    "--cache-ram",
                    "0",
                ),  # it would keep up to 8 GB of old questions
                *("--chat-template-kwargs", '{"enable_thinking": false}'),
                *("--log-disable",),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.job = _end_together(self.process)
        self.url = f"http://127.0.0.1:{port}/v1"
        async with httpx.AsyncClient(timeout=2) as client:
            for _ in range(int(patience * 2)):
                if self.process.poll() is not None:
                    return False
                with contextlib.suppress(httpx.HTTPError):
                    if (await client.get(f"http://127.0.0.1:{port}/health")).status_code == 200:
                        return True
                await asyncio.sleep(0.5)
        self.stop()
        return False

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()
