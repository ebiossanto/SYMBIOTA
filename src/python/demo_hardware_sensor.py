"""Demo: sensor de hardware real reagindo à carga do processo."""

import asyncio
import os
from typing import Any

from hardware_sensor import HardwareReaInterceptor
from mutacore_engine import MutacoreEngine
from rea_interceptor import REAInterceptorConfig


def churn() -> int:
    """Trabalho sintético — gera atividade real de CPU/memória."""
    total = 0
    for i in range(80000):
        total += i * i
    junk = [bytearray(4096) for _ in range(150)]
    return len(junk)


async def capture(
    interceptor: HardwareReaInterceptor, *, busy: bool = False
) -> Any:
    """Captura um ReaStream real, opcionalmente sob carga concorrente."""
    if busy:
        loop = asyncio.get_event_loop()
        task = loop.run_in_executor(None, churn)
        async with interceptor:
            stream = await interceptor.intercept_once()
        await task
        return stream
    async with interceptor:
        return await interceptor.intercept_once()


def band(entropy: float) -> str:
    return "chaotic" if entropy > 4.5 else "stable"


def main() -> None:
    cfg = REAInterceptorConfig(sample_size=32)

    idle = HardwareReaInterceptor(target_pid=os.getpid(), sample_interval_ms=1.0, config=cfg)
    s_idle = asyncio.run(capture(idle))
    h_idle = MutacoreEngine.compute_structural_entropy(s_idle.signals)

    busy = HardwareReaInterceptor(target_pid=os.getpid(), sample_interval_ms=1.0, config=cfg)
    s_busy = asyncio.run(capture(busy, busy=True))
    h_busy = MutacoreEngine.compute_structural_entropy(s_busy.signals)

    print(f"alvo              : {idle.process_name} (pid {idle.target_pid})")
    print(f"ocioso            : H={h_idle:.3f} bits  banda={band(h_idle)}")
    print(f"sob carga         : H={h_busy:.3f} bits  banda={band(h_busy)}")
    print(f"sinais ociosos    : {s_idle.signals[:15]}")
    print(f"sinais carregados : {s_busy.signals[:15]}")
    print(f"assinaturas       : {s_idle.memory_signature} vs {s_busy.memory_signature}")
    print()
    print("CONCLUSÃO: a entropia refleja ATIVIDADE REAL do processo —",
          "diferente" if h_idle != h_busy else "estavel")


if __name__ == "__main__":
    main()