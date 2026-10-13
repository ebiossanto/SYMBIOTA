# tests/test_mcp_client.py
"""Testes do MCPClient — protocolo, transportes e integração com o núcleo."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

from mcp_client import (
    FakeREAServer,
    LoopbackMcpTransport,
    MCPClient,
    McpConnectionError,
    McpError,
    McpProtocolError,
    McpReaInterceptor,
    McpTimeoutError,
    McpValidationError,
    StdioMcpTransport,
    TcpMcpTransport,
)
from mutacore_engine import MutacoreEngine, ReaStream
from rea_interceptor import CHAOS_PROFILE, REAInterceptorConfig, feed_engine

SERVER_SCRIPT = Path(__file__).resolve().parent.parent / "fake_rea_server.py"


def run(coro):
    return asyncio.run(coro)


async def loopback_session(timeout: float = 5.0, server: FakeREAServer | None = None):
    """Cria par loopback + servidor em task, retornando (client, server_task)."""
    client_side, server_side = LoopbackMcpTransport.pair()
    server = server or FakeREAServer()
    task = asyncio.create_task(server.serve_transport(server_side))
    client = MCPClient(client_side, timeout=timeout)
    await client.connect()
    return client, server, task


async def shutdown(client, task):
    await client.close()
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001 — limpeza de task, não deve falhar o teste
        pass


# ------------------------------------------------------------
# Testes: Protocolo (loopback)
# ------------------------------------------------------------
class TestProtocol:
    def test_initialize_handshake(self):
        async def scenario():
            client, _, task = await loopback_session()
            info = await client.initialize()
            was_initialized = client.is_initialized
            await shutdown(client, task)
            return was_initialized, info

        was_initialized, info = run(scenario())
        assert was_initialized is True
        assert info["protocol_version"] == "1.0"
        assert "rea/capture" in info["capabilities"]

    def test_initialize_version_mismatch(self):
        server = FakeREAServer(protocol_version="99.0")

        async def scenario():
            client, _, task = await loopback_session(server=server)
            try:
                await client.initialize()
            finally:
                await shutdown(client, task)

        with pytest.raises(McpProtocolError, match="incompatível"):
            run(scenario())

    def test_ping(self):
        async def scenario():
            client, _, task = await loopback_session()
            ok = await client.ping()
            await shutdown(client, task)
            return ok

        assert run(scenario()) is True

    def test_method_not_found_maps_to_protocol_error(self):
        async def scenario():
            client, _, task = await loopback_session()
            try:
                await client.call("metodo/inexistente")
            finally:
                await shutdown(client, task)

        with pytest.raises(McpProtocolError, match="não encontrado"):
            run(scenario())

    def test_subscribe_capture_release_lifecycle(self):
        async def scenario():
            client, _, task = await loopback_session()
            session_id = await client.rea_subscribe("gpu_legacy")
            payload = await client.rea_capture()
            await client.rea_release()
            await shutdown(client, task)
            return session_id, payload, client

        session_id, payload, client = run(scenario())
        assert session_id.startswith("session-")
        assert client.session_id is None  # liberado
        assert payload["detected_type"]  # componente detectado
        assert isinstance(payload["signals"], list)

    def test_capture_returns_schema_valid_payload(self):
        import contracts

        async def scenario():
            client, _, task = await loopback_session()
            await client.rea_subscribe()
            payloads = [await client.rea_capture() for _ in range(5)]
            await shutdown(client, task)
            return payloads

        for payload in run(scenario()):
            contracts.validate_against_schema("rea_stream.schema.json", payload)

    def test_capture_validation_rejects_malformed(self):
        class BadServer(FakeREAServer):
            def _dispatch(self, method, params):
                if method == "rea/capture":
                    return {"detected_type": "broken"}  # falta signals/syscalls
                return super()._dispatch(method, params)

        async def scenario():
            client, _, task = await loopback_session(server=BadServer())
            try:
                await client.rea_capture()
            finally:
                await shutdown(client, task)

        with pytest.raises(McpValidationError, match="payload inválido"):
            run(scenario())

    def test_validation_disabled(self):
        class BadServer(FakeREAServer):
            def _dispatch(self, method, params):
                if method == "rea/capture":
                    return {"detected_type": "broken"}
                return super()._dispatch(method, params)

        async def scenario():
            client_side, server_side = LoopbackMcpTransport.pair()
            task = asyncio.create_task(BadServer().serve_transport(server_side))
            client = MCPClient(client_side, validate=False)
            await client.connect()
            try:
                return await client.rea_capture()
            finally:
                await shutdown(client, task)

        assert run(scenario()) == {"detected_type": "broken"}

    def test_context_manager(self):
        async def scenario():
            client, _, _ = await loopback_session()
            async with client:
                await client.initialize()
            return client._transport.is_connected

        assert run(scenario()) is False

    def test_invalid_session_rejected(self):
        async def scenario():
            client_side, server_side = LoopbackMcpTransport.pair()
            task = asyncio.create_task(FakeREAServer().serve_transport(server_side))
            client = MCPClient(client_side)
            await client.connect()
            try:
                client.session_id = "session-invalida"
                await client.rea_capture()
            finally:
                await shutdown(client, task)

        with pytest.raises(McpProtocolError, match="sessão inválida"):
            run(scenario())


# ------------------------------------------------------------
# Testes: Transportes
# ------------------------------------------------------------
class TestTransports:
    def test_loopback_pair_bidirectional(self):
        async def scenario():
            a, b = LoopbackMcpTransport.pair()
            await a.connect()
            await a.send({"msg": "de a"})
            received = await b.receive(timeout=1.0)
            await a.close()
            return received

        assert run(scenario()) == {"msg": "de a"}

    def test_send_before_connect_raises(self):
        async def scenario():
            a, _ = LoopbackMcpTransport.pair()
            await a.send({"x": 1})

        with pytest.raises(McpConnectionError):
            run(scenario())

    def test_stdio_transport_end_to_end(self):
        """Ponta a ponta: spawn do servidor de referência via subprocesso."""

        async def scenario():
            transport = StdioMcpTransport(
                [sys.executable, str(SERVER_SCRIPT), "--seed", "7", "--sample-size", "32"],
                timeout=15.0,
            )
            client = MCPClient(transport, timeout=15.0)
            try:
                await client.connect()
                info = await client.initialize()
                await client.rea_subscribe()
                payload = await client.rea_capture()
                await client.rea_release()
                return info, payload
            finally:
                await client.close()

        info, payload = run(scenario())
        assert info["server_name"] == "fake-rea-server"
        assert payload["signals"] and len(payload["signals"]) == 32

    def test_stdio_bad_command_raises_connection_error(self):
        transport = StdioMcpTransport(["/caminho/inexistente/xyz"], timeout=5.0)
        with pytest.raises(McpConnectionError, match="falha ao spawnar"):
            run(transport.connect())

    def test_tcp_transport_end_to_end(self):
        """Servidor TCP em thread-free asyncio: porta efêmera local."""

        async def scenario():
            server = FakeREAServer(seed=3, sample_size=16)
            # Sobe servidor em porta local
            tcp_server = await asyncio.start_server(
                lambda r, w: _serve_streams(server, r, w), "127.0.0.1", 0
            )
            port = tcp_server.sockets[0].getsockname()[1]
            try:
                transport = TcpMcpTransport("127.0.0.1", port, timeout=5.0)
                client = MCPClient(transport, timeout=5.0)
                try:
                    await client.connect()
                    await client.initialize()
                    await client.rea_subscribe()
                    payload = await client.rea_capture()
                    return payload
                finally:
                    await client.close()
            finally:
                tcp_server.close()
                await tcp_server.wait_closed()

        payload = run(scenario())
        assert len(payload["signals"]) == 16

    def test_tcp_connection_refused(self):
        transport = TcpMcpTransport("127.0.0.1", 1, timeout=2.0)
        with pytest.raises(McpConnectionError):
            run(transport.connect())

    def test_timeout_on_silent_server(self):
        """Cliente propaga o timeout ao transporte (servidor mudo → McpTimeoutError)."""

        class SilentTransport(LoopbackMcpTransport):
            async def send(self, message):
                # Aceita a requisição e descarta (simula sink)
                pass

            async def receive(self, timeout=None):
                # Simula servidor mudo: respeita o timeout como os transportes reais
                await asyncio.sleep(timeout if timeout is not None else 10)
                raise McpTimeoutError("servidor mudo")

        async def scenario():
            client_side, _ = LoopbackMcpTransport.pair()
            transport = SilentTransport()
            client = MCPClient(transport, timeout=0.2)
            await transport.connect()
            try:
                await client.ping()
            finally:
                await client.close()

        with pytest.raises(McpTimeoutError, match="servidor mudo"):
            run(scenario())


async def _serve_streams(server: FakeREAServer, reader, writer) -> None:
    """Adapta StreamReader/Writer TCP para o loop de serviço do servidor."""
    try:
        while True:
            line = await reader.readline()
            if not line:
                break
            message = json.loads(line.decode("utf-8"))
            response = await server.handle_message(message)
            if response is not None:
                writer.write(
                    (json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8")
                )
                await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        writer.close()


# ------------------------------------------------------------
# Testes: Integração MCP → núcleo homeostático
# ------------------------------------------------------------
class TestEngineIntegration:
    def test_mcp_interceptor_feeds_engine(self):
        """Pipeline completo: servidor MCP → interceptor → núcleo → contrato."""

        async def scenario():
            client, _, task = await loopback_session(
                server=FakeREAServer(seed=11, sample_size=64)
            )
            interceptor = McpReaInterceptor(client, config=REAInterceptorConfig(sample_size=64))
            engine = MutacoreEngine()
            try:
                harnesses = await feed_engine(interceptor, engine, cycles=4)
                return harnesses, engine, interceptor
            finally:
                await shutdown(client, task)

        harnesses, engine, interceptor = run(scenario())
        assert len(harnesses) == 4
        assert interceptor.is_running is False
        contract = engine.get_active_contract()
        assert contract.entropy_band in ("stable", "chaotic")  # round-robin dos presets

    def test_mcp_interceptor_chaos_end_to_end(self):
        """Servidor entregando perfil caótico → contrato assíncrono."""

        class ChaosServer(FakeREAServer):
            def __init__(self):
                super().__init__(seed=5, sample_size=64)
                self._generator.profiles = (CHAOS_PROFILE,)

        async def scenario():
            client, _, task = await loopback_session(server=ChaosServer())
            interceptor = McpReaInterceptor(
                client, config=REAInterceptorConfig(sample_size=64)
            )
            engine = MutacoreEngine()
            try:
                harnesses = await feed_engine(interceptor, engine, cycles=3)
                return harnesses, engine
            finally:
                await shutdown(client, task)

        harnesses, engine = run(scenario())
        assert len(harnesses) == 3
        assert engine.get_active_contract().protocol == "Asynchronous_Stochastic_Relaxation"

    def test_capture_payload_builds_rea_stream(self):
        async def scenario():
            client, _, task = await loopback_session(server=FakeREAServer(seed=2, sample_size=32))
            interceptor = McpReaInterceptor(client, config=REAInterceptorConfig(sample_size=32))
            try:
                async with interceptor:
                    return await interceptor.intercept_once()
            finally:
                await shutdown(client, task)

        stream = run(scenario())
        assert isinstance(stream, ReaStream)
        assert len(stream.signals) == 32
        assert stream.memory_signature  # sha256 determinístico

    def test_server_outage_contained(self):
        """Isolamento (invariante #7): queda do servidor não derruba o núcleo."""

        async def scenario():
            client, _, task = await loopback_session(server=FakeREAServer(seed=1, sample_size=32))
            interceptor = McpReaInterceptor(client, config=REAInterceptorConfig(sample_size=32))
            engine = MutacoreEngine()
            try:
                # Mata o servidor logo no início
                task.cancel()
                harnesses = await feed_engine(interceptor, engine, cycles=5)
                return harnesses, engine
            finally:
                await shutdown(client, task)

        harnesses, engine = run(scenario())
        # Núcleo preservado: sem harnesses, mas operacional
        assert harnesses == []
        contract = engine.adapt_interface(
            {"component_type": "post_outage", "structural_entropy": 0.0}
        )
        assert contract.entropy_band == "stable"

    def test_interceptor_stats_over_mcp(self):
        async def scenario():
            client, _, task = await loopback_session(server=FakeREAServer(seed=4, sample_size=16))
            interceptor = McpReaInterceptor(client, config=REAInterceptorConfig(sample_size=16))
            try:
                async with interceptor:
                    streams = [s async for s in interceptor.stream(count=3)]
                return streams, interceptor.get_stats()
            finally:
                await shutdown(client, task)

        streams, stats = run(scenario())
        assert len(streams) == 3
        assert stats.streams_produced == 3
        assert stats.streams_rejected == 0
        assert stats.signals_captured == 3 * 16

    def test_interceptor_establishes_session(self):
        """_on_start executa handshake MCP: initialize + subscribe (hooks async)."""

        async def scenario():
            client, _, task = await loopback_session(server=FakeREAServer(seed=6, sample_size=16))
            interceptor = McpReaInterceptor(client, config=REAInterceptorConfig(sample_size=16))
            observed = {}
            try:
                await interceptor.start()
                observed["session"] = client.session_id
                observed["initialized"] = client.is_initialized
                await interceptor.stop()
                observed["released"] = client.session_id is None
                return observed
            finally:
                await shutdown(client, task)

        observed = run(scenario())
        assert observed["initialized"] is True
        assert observed["session"] is not None
        assert observed["released"] is True

    def test_strict_mode_propagates_sensor_failure(self):
        """strict=True propaga falha de inicialização do sensor."""
        from rea_interceptor import REAInterceptionError

        async def scenario():
            client, _, task = await loopback_session()
            task.cancel()  # derruba o servidor antes do handshake
            interceptor = McpReaInterceptor(client, config=REAInterceptorConfig(sample_size=16))
            engine = MutacoreEngine()
            try:
                return await feed_engine(interceptor, engine, cycles=2, strict=True)
            finally:
                await shutdown(client, task)

        with pytest.raises(REAInterceptionError):
            run(scenario())


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
