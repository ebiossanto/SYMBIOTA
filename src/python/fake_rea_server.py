"""fake_rea_server.py — Servidor REA de referência executável (MCP sobre stdio).

Uso:
    python fake_rea_server.py [--seed N] [--sample-size N]

Lê mensagens MCP (JSON-RPC 2.0, framing JSONL) de stdin e escreve
respostas em stdout. Útil para:
    - testar StdioMcpTransport ponta a ponta
    - inspecionar o protocolo manualmente

Exemplo manual:
    echo '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' | python fake_rea_server.py
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from mcp_client import FakeREAServer, ProcessStdioTransport


async def main(seed: int, sample_size: int) -> None:
    server = FakeREAServer(seed=seed, sample_size=sample_size)
    transport = ProcessStdioTransport()
    try:
        await transport.connect()
        while transport.is_connected:
            try:
                message = await transport.receive()
            except Exception:
                break
            response = await server.handle_message(message)
            if response is not None:
                await transport.send(response)
    finally:
        await transport.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Servidor REA de referência (MCP/stdio)")
    parser.add_argument("--seed", type=int, default=42, help="seed do gerador de sinais")
    parser.add_argument(
        "--sample-size", type=int, default=64, help="amostras de sinal por captura"
    )
    args = parser.parse_args()
    try:
        asyncio.run(main(args.seed, args.sample_size))
    except (KeyboardInterrupt, BrokenPipeError):
        sys.exit(0)
