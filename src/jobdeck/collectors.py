import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import psutil

HISTORY = 600


@dataclass
class ProcessSample:
    pid: int
    name: str
    cpu_percent: float
    rss_bytes: int
    threads: int


@dataclass
class GpuSample:
    index: int
    name: str
    utilization: float | None
    memory_used: int | None
    memory_total: int | None
    temperature: float | None
    power_w: float | None
    power_limit_w: float | None
    process_memory: dict[int, int] = field(default_factory=dict)


@dataclass
class HostSample:
    time: float
    cpu_percent: float
    per_core: list[float]
    cores: int
    load: tuple[float, float, float] | None
    memory_total: int
    memory_used: int
    memory_available: int
    disk_total: int
    disk_used: int
    disk_free: int
    read_rate: float | None
    write_rate: float | None
    processes: dict[int, ProcessSample]
    gpus: list[GpuSample] | None
    gpu_error: str | None


class Nvml:
    def __init__(self):
        self.module = None
        self.error = None
        try:
            import pynvml

            pynvml.nvmlInit()
            self.module = pynvml
        except Exception as error:
            self.error = f"no NVIDIA GPU telemetry ({type(error).__name__})"

    def sample(self) -> list[GpuSample] | None:
        if self.module is None:
            return None
        nv = self.module
        found = []
        for index in range(nv.nvmlDeviceGetCount()):
            handle = nv.nvmlDeviceGetHandleByIndex(index)
            found.append(
                GpuSample(
                    index=index,
                    name=_safe(lambda: _text(nv.nvmlDeviceGetName(handle))) or "GPU",
                    utilization=_safe(
                        lambda: nv.nvmlDeviceGetUtilizationRates(handle).gpu
                    ),
                    memory_used=_safe(lambda: nv.nvmlDeviceGetMemoryInfo(handle).used),
                    memory_total=_safe(
                        lambda: nv.nvmlDeviceGetMemoryInfo(handle).total
                    ),
                    temperature=_safe(
                        lambda: nv.nvmlDeviceGetTemperature(
                            handle, nv.NVML_TEMPERATURE_GPU
                        )
                    ),
                    power_w=_safe(lambda: nv.nvmlDeviceGetPowerUsage(handle) / 1000),
                    power_limit_w=_safe(
                        lambda: nv.nvmlDeviceGetEnforcedPowerLimit(handle) / 1000
                    ),
                    process_memory={
                        p.pid: p.usedGpuMemory or 0
                        for p in _safe(
                            lambda: nv.nvmlDeviceGetComputeRunningProcesses(handle)
                        )
                        or []
                    },
                )
            )
        return found


def _safe(call):
    try:
        return call()
    except Exception:
        return None


def _text(value) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


class HostCollector:
    def __init__(self, root: Path, interval_s: float = 1.0):
        self.root = root
        self.interval_s = interval_s
        self.history: deque[HostSample] = deque(maxlen=HISTORY)
        self.nvml = Nvml()
        self.watched: set[int] = set()
        self._processes: dict[int, psutil.Process] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_io = None
        self.peak_memory: dict[int, int] = {}
        psutil.cpu_percent(percpu=True)

    def watch(self, pids: set[int]) -> None:
        with self._lock:
            self.watched = set(pids)

    def latest(self) -> HostSample | None:
        with self._lock:
            return self.history[-1] if self.history else None

    def series(self) -> list[HostSample]:
        with self._lock:
            return list(self.history)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            sample = self.sample()
            with self._lock:
                self.history.append(sample)
            self._stop.wait(self.interval_s)

    def _cached(self, process: psutil.Process) -> psutil.Process:
        return self._processes.setdefault(process.pid, process)

    def _tree(self, pid: int) -> list[psutil.Process]:
        try:
            root = self._cached(psutil.Process(pid))
            return [root, *(self._cached(c) for c in root.children(recursive=True))]
        except psutil.Error:
            self._processes.pop(pid, None)
            return []

    def _process(self, pid: int) -> ProcessSample | None:
        tree = self._tree(pid)
        if not tree:
            return None
        cpu = rss = threads = 0
        name = None
        for member in tree:
            try:
                with member.oneshot():
                    cpu += member.cpu_percent()
                    rss += member.memory_info().rss
                    threads += member.num_threads()
                    if member.name().startswith("python"):
                        name = name or " ".join(member.cmdline()[2:4])
            except psutil.Error:
                continue
        self.peak_memory[pid] = max(self.peak_memory.get(pid, 0), rss)
        return ProcessSample(pid, name or tree[0].name(), cpu, rss, threads)

    def sample(self) -> HostSample:
        now = time.time()
        per_core = psutil.cpu_percent(percpu=True)
        memory = psutil.virtual_memory()
        disk = psutil.disk_usage(str(self.root if self.root.exists() else Path.cwd()))
        io = _safe(psutil.disk_io_counters)
        read_rate = write_rate = None
        if io is not None and self._last_io is not None:
            then, previous = self._last_io
            span = max(now - then, 1e-6)
            read_rate = (io.read_bytes - previous.read_bytes) / span
            write_rate = (io.write_bytes - previous.write_bytes) / span
        if io is not None:
            self._last_io = (now, io)
        with self._lock:
            watched = set(self.watched)
        processes = {
            pid: sample for pid in watched if (sample := self._process(pid)) is not None
        }
        load = _safe(os.getloadavg)
        return HostSample(
            time=now,
            cpu_percent=sum(per_core) / max(len(per_core), 1),
            per_core=per_core,
            cores=len(per_core),
            load=tuple(load) if load else None,
            memory_total=memory.total,
            memory_used=memory.total - memory.available,
            memory_available=memory.available,
            disk_total=disk.total,
            disk_used=disk.used,
            disk_free=disk.free,
            read_rate=read_rate,
            write_rate=write_rate,
            processes=processes,
            gpus=self.nvml.sample(),
            gpu_error=self.nvml.error,
        )
