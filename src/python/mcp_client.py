"""mcp_client.py — Camada 1 (Sensor Layer): MCP Client.

Comunicação com servidor REA externo via protocolo **MCP** (JSON-RPC 2.0,
framing JSONL — uma mensagem JSON por linha).

Métodos do protocolo:
    initialize      — handshake (negocia protocol_version e capabilities)
    ping            — health check
    rea/subscribe   — inicia sessão de interceptação → session_id
    rea/capture     — captura única → payload ReaStream (validado pelo schema)
    rea/release     — encerra sessão

Sessões independentes por componente (spec: "Cada novo componente
descoberto gera um ecossistema de binds isolado em sessões
independentes") — `rea/subscribe` isola o estado no servidor.

Arquitetura:
    Transporte (JSONL) → MCPClient (protocolo) → McpReaInterceptor
                                                       ↓
                                            MutacoreEngine.run()
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from abc import ABC, abstractmethod
from typing import Any, Optional, Sequence

from contracts import REA_STREAM_SCHEMA, validate_against_schema
from rea_interceptor import (
    REAInterceptor,
    REAInterceptorConfig,
    REAInterceptionError,
    SimulatedReaInterceptor,
)

logger = logging.getLogger(__name__)


# ------------------------------------------------------------
# Erros de domínio
# ------------------------------------------------------------
class McpError(REAInterceptionError):
    """Erro base do cliente MCP.

    Herda de `REAInterceptionError` — toda falha de sensor compartilha
    a mesma raiz, permitindo contenção uniforme pelo pipeline.
    """


class McpConnectionError(McpError):
    """Falha de conexão/transporte."""


class McpProtocolError(McpError):
    """Violação do protocolo (id mismatch, erro JSON-RPC, framing)."""


class McpTimeoutError(McpError):
    """Timeout aguardando resposta do servidor."""


class McpValidationError(McpError):
    """Payload recebido não conforma com o schema ReaStream."""


# ------------------------------------------------------------
# Transportes (framing JSONL)
# ------------------------------------------------------------
class McpTransport(ABC):
    """Transporte de mensagens JSONL (send/receive de dicts)."""

    @abstractmethod
    async def connect(self) -> None: ...

    @abstractmethod
    async def send(self, message: dict[str, Any]) -> None: ...

    @abstractmethod
    async def receive(self, timeout: Optional[float] = None) -> dict[str, Any]: ...

    @abstractmethod
    async def close(self) -> None: ...

    @property
    @abstractmethod
    def is_connected(self) -> bool: ...


class LoopbackMcpTransport(McpTransport):
    """Par de transportes em memória (testes e laboratório)."""

    def __init__(self, peer: "LoopbackMcpTransport | None" = None) -> None:
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._peer = peer
        self._connected = False

    @classmethod
    def pair(cls) -> tuple["LoopbackMcpTransport", "LoopbackMcpTransport"]:
        a: LoopbackMcpTransport = cls()
        b: LoopbackMcpTransport = cls(a)
        a._peer = b
        return a, b

    async def connect(self) -> None:
        self._connected = True
        if self._peer is not None:
            self._peer._connected = True

    async def send(self, message: dict[str, Any]) -> None:
        if not self._connected or self._peer is None:
            raise McpConnectionError("loopback não conectado")
        await self._peer._queue.put(message)

    async def receive(self, timeout: Optional[float] = None) -> dict[str, Any]:
        if not self._connected:
            raise McpConnectionError("loopback não conectado")
        try:
            if timeout is None:
                return await self._queue.get()
            return await asyncio.wait_for(self._queue.get(), timeout)
        except asyncio.TimeoutError as exc:
            raise McpTimeoutError(f"timeout ({timeout}s) aguardando mensagem") from exc

    async def close(self) -> None:
        self._connected = False
        if self._peer is not None:
            self._peer._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected


class StdioMcpTransport(McpTransport):
    """Transporte stdio: subprocesso com framing JSONL em stdin/stdout."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        timeout: float = 10.0,
    ) -> None:
        if len(command) < 1:
            raise ValueError("command deve ter ao menos um elemento")
        self._command = list(command)
        self._timeout = timeout
        self._proc: Optional[asyncio.subprocess.Process] = None

    async def connect(self) -> None:
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self._command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except (OSError, ValueError) as exc:
            raise McpConnectionError(f"falha ao spawnar '{self._command[0]}': {exc}") from exc

    async def send(self, message: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise McpConnectionError("stdio não conectado")
        line = json.dumps(message, ensure_ascii=False) + "\n"
        self._proc.stdin.write(line.encode("utf-8"))
        await self._proc.stdin.drain()

    async def receive(self, timeout: Optional[float] = None) -> dict[str, Any]:
        if self._proc is None or self._proc.stdout is None:
            raise McpConnectionError("stdio não conectado")
        effective = timeout if timeout is not None else self._timeout
        try:
            line = await asyncio.wait_for(self._proc.stdout.readline(), effective)
        except asyncio.TimeoutError as exc:
            raise McpTimeoutError(f"timeout ({effective}s) lendo stdout") from exc
        if not line:
            raise McpConnectionError("servidor encerrou o canal")
        try:
            message: dict[str, Any] = json.loads(line.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise McpProtocolError(f"mensagem não-JSON do servidor: {exc}") from exc
        return message

    async def close(self) -> None:
        if self._proc is None:
            return
        try:
            if self._proc.stdin is not None:
                self._proc.stdin.close()
            await asyncio.wait_for(self._proc.wait(), self._timeout)
        except (asyncio.TimeoutError, ProcessLookupError):
            self._proc.kill()
        finally:
            self._proc = None

    @property
    def is_connected(self) -> bool:
        return self._proc is not None and self._proc.returncode is None


class TcpMcpTransport(McpTransport):
    """Transporte TCP (asyncio streams) com framing JSONL."""

    def __init__(self, host: str, port: int, *, timeout: float = 10.0) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None

    async def connect(self) -> None:
        try:
            self._reader, self._writer = await asyncio.open_connection(
                self._host, self._port
            )
        except OSError as exc:
            raise McpConnectionError(
                f"falha ao conectar {self._host}:{self._port}: {exc}"
            ) from exc

    async def send(self, message: dict[str, Any]) -> None:
        if self._writer is None:
            raise McpConnectionError("tcp não conectado")
        line = json.dumps(message, ensure_ascii=False) + "\n"
        self._writer.write(line.encode("utf-8"))
        await self._writer.drain()

    async def receive(self, timeout: Optional[float] = None) -> dict[str, Any]:
        if self._reader is None:
            raise McpConnectionError("tcp não conectado")
        effective = timeout if timeout is not None else self._timeout
        try:
            line = await asyncio.wait_for(self._reader.readline(), effective)
        except asyncio.TimeoutError as exc:
            raise McpTimeoutError(f"timeout ({effective}s) lendo socket") from exc
        if not line:
            raise McpConnectionError("servidor encerrou a conexão")
        try:
            message: dict[str, Any] = json.loads(line.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise McpProtocolError(f"mensagem não-JSON do servidor: {exc}") from exc
        return message

    async def close(self) -> None:
        if self._writer is None:
            return
        self._writer.close()
        try:
            await asyncio.wait_for(self._writer.wait_closed(), self._timeout)
        except asyncio.TimeoutError:
            pass
        finally:
            self._writer = None
            self._reader = None

    @property
    def is_connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()


class ProcessStdioTransport(McpTransport):
    """Transporte sobre stdio do processo ATUAL (lado servidor).

    Usado pelo servidor de referência executável (`fake_rea_server.py`)
    e por qualquer processo que fale MCP em seus próprios stdio.

    Implementação: leitura de `sys.stdin` via `run_in_executor` — simples
    e portável (Windows `connect_read_pipe` + protocolo custom falha no
    ProactorEventLoop). Adequado ao padrão linha-a-linha do protocolo.
    """

    def __init__(self, *, timeout: float = 10.0) -> None:
        self._timeout = timeout
        self._connected = False

    async def connect(self) -> None:
        self._connected = True

    async def send(self, message: dict[str, Any]) -> None:
        if not self._connected:
            raise McpConnectionError("stdio do processo não conectado")
        sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    async def receive(self, timeout: Optional[float] = None) -> dict[str, Any]:
        if not self._connected:
            raise McpConnectionError("stdio do processo não conectado")
        effective = timeout if timeout is not None else self._timeout
        loop = asyncio.get_event_loop()
        try:
            text = await asyncio.wait_for(
                loop.run_in_executor(None, sys.stdin.readline), effective
            )
        except asyncio.TimeoutError as exc:
            raise McpTimeoutError(f"timeout ({effective}s) lendo stdin") from exc
        if not text:
            raise McpConnectionError("canal stdin encerrado")
        try:
            message: dict[str, Any] = json.loads(text)
        except json.JSONDecodeError as exc:
            raise McpProtocolError(f"mensagem não-JSON: {exc}") from exc
        return message

    async def close(self) -> None:
        self._connected = False
        try:
            sys.stdout.flush()
        except (OSError, ValueError):
            pass

    @property
    def is_connected(self) -> bool:
        return self._connected


# ------------------------------------------------------------
# Cliente MCP
# ------------------------------------------------------------
class MCPClient:
    """Cliente do protocolo MCP (JSON-RPC 2.0 / JSONL).

    Request/response estrito: uma chamada em voo por vez (protegido
    por lock) — suficiente para o padrão de polling do Sensor Layer
    e sem complexidade de correlação de IDs fora de ordem.
    """

    PROTOCOL_VERSION = "1.0"
    CLIENT_NAME = "symbiota-mutacore"

    def __init__(
        self,
        transport: McpTransport,
        *,
        timeout: float = 10.0,
        validate: bool = True,
    ) -> None:
        self._transport = transport
        self._timeout = timeout
        self._validate = validate
        self._next_id = 0
        self._call_lock = asyncio.Lock()
        self._initialized = False
        self.session_id: Optional[str] = None
        self.server_info: dict[str, Any] = {}

    # --------------------------------------------------------
    # Ciclo de vida
    # --------------------------------------------------------
    async def __aenter__(self) -> "MCPClient":
        await self.connect()
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.close()

    async def connect(self) -> None:
        await self._transport.connect()
        self._initialized = False
        self.session_id = None
        self.server_info = {}

    async def initialize(self) -> dict[str, Any]:
        """Handshake: negocia versão de protocolo e capabilities."""
        result = await self.call(
            "initialize",
            {
                "protocol_version": self.PROTOCOL_VERSION,
                "client_name": self.CLIENT_NAME,
            },
        )
        if not isinstance(result, dict):
            raise McpProtocolError("initialize: resultado deve ser objeto")
        server_version = result.get("protocol_version")
        if server_version != self.PROTOCOL_VERSION:
            raise McpProtocolError(
                f"versão de protocolo incompatível: servidor={server_version!r} "
                f"cliente={self.PROTOCOL_VERSION!r}"
            )
        self._initialized = True
        self.server_info = result
        return result

    async def close(self) -> None:
        if self._transport.is_connected:
            try:
                await self._transport.close()
            except Exception:
                logger.exception("[MCP] falha ao fechar transporte")
        self._initialized = False
        self.session_id = None

    @property
    def is_initialized(self) -> bool:
        return self._initialized

    # --------------------------------------------------------
    # JSON-RPC core
    # --------------------------------------------------------
    async def call(self, method: str, params: Optional[dict[str, Any]] = None) -> Any:
        """Chamada JSON-RPC request/response."""
        if not self._transport.is_connected:
            raise McpConnectionError("transporte não conectado")

        async with self._call_lock:
            self._next_id += 1
            request_id = self._next_id
            request = {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method,
                "params": params or {},
            }
            await self._transport.send(request)
            response = await self._transport.receive(self._timeout)

        return self._handle_response(request_id, method, response)

    def _handle_response(self, request_id: int, method: str, response: dict[str, Any]) -> Any:
        if response.get("jsonrpc") != "2.0":
            raise McpProtocolError(f"resposta sem 'jsonrpc: 2.0': {response!r}")
        if response.get("id") != request_id:
            raise McpProtocolError(
                f"id mismatch: esperado {request_id}, recebido {response.get('id')!r}"
            )
        if "error" in response:
            error = response["error"]
            raise McpProtocolError(
                f"erro JSON-RPC em '{method}': "
                f"[{error.get('code')}] {error.get('message')}"
            )
        return response.get("result")

    # --------------------------------------------------------
    # Métodos REA
    # --------------------------------------------------------
    async def ping(self) -> bool:
        """Health check do servidor."""
        result = await self.call("ping")
        return bool(isinstance(result, dict) and result.get("pong"))

    async def rea_subscribe(self, profile: Optional[str] = None) -> str:
        """Inicia sessão de interceptação isolada; retorna session_id."""
        params = {"profile": profile} if profile else {}
        result = await self.call("rea/subscribe", params)
        if not isinstance(result, dict) or "session_id" not in result:
            raise McpProtocolError(f"rea/subscribe: resultado inválido: {result!r}")
        self.session_id = str(result["session_id"])
        return self.session_id

    async def rea_capture(self) -> dict[str, Any]:
        """Captura um ReaStream bruto (validado pelo schema)."""
        params = {"session_id": self.session_id} if self.session_id else {}
        result = await self.call("rea/capture", params)
        if not isinstance(result, dict):
            raise McpProtocolError(f"rea/capture: resultado deve ser objeto: {result!r}")
        if self._validate:
            try:
                validate_against_schema(REA_STREAM_SCHEMA, result)
            except Exception as exc:
                raise McpValidationError(f"rea/capture: payload inválido: {exc}") from exc
        return result

    async def rea_release(self) -> None:
        """Encerra a sessão ativa."""
        if self.session_id is None:
            return
        await self.call("rea/release", {"session_id": self.session_id})
        self.session_id = None


# ------------------------------------------------------------
# Servidor REA de referência (laboratório / testes)
# ------------------------------------------------------------
class FakeREAServer:
    """Implementação de referência do servidor REA sobre MCP.

    Usa `SimulatedReaInterceptor` como fonte de sinais — permite
    testar o cliente ponta a ponta sem hardware ou rede real.
    """

    def __init__(
        self,
        *,
        seed: int = 42,
        sample_size: int = 64,
        protocol_version: str = MCPClient.PROTOCOL_VERSION,
    ) -> None:
        self._generator = SimulatedReaInterceptor(
            seed=seed,
            config=REAInterceptorConfig(sample_size=sample_size),
        )
        self._protocol_version = protocol_version
        self._sessions: set[str] = set()
        self._session_counter = 0

    async def handle_message(self, message: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Processa uma mensagem JSON-RPC e retorna a resposta (ou None)."""
        request_id = message.get("id")
        method = message.get("method")

        try:
            result = self._dispatch(method, message.get("params") or {})
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        except _ServerError as exc:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": exc.code, "message": exc.message},
            }
        except Exception as exc:  # pragma: no cover — defensivo
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32603, "message": f"erro interno: {exc}"},
            }

    def _dispatch(self, method: Any, params: dict[str, Any]) -> Any:
        if method == "initialize":
            return {
                "protocol_version": self._protocol_version,
                "server_name": "fake-rea-server",
                "capabilities": ["ping", "rea/subscribe", "rea/capture", "rea/release"],
            }
        if method == "ping":
            return {"pong": True}
        if method == "rea/subscribe":
            self._session_counter += 1
            session_id = f"session-{self._session_counter:04d}"
            self._sessions.add(session_id)
            return {"session_id": session_id}
        if method == "rea/capture":
            self._require_session(params)
            return self._generator.capture_raw_sync()
        if method == "rea/release":
            release_id: Any = params.get("session_id")
            self._sessions.discard(release_id)
            return {"released": release_id}
        raise _ServerError(-32601, f"método não encontrado: {method!r}")

    def _require_session(self, params: dict[str, Any]) -> None:
        session_id = params.get("session_id")
        if session_id is not None and session_id not in self._sessions:
            raise _ServerError(-32000, f"sessão inválida: {session_id!r}")

    async def serve_transport(self, transport: McpTransport) -> None:
        """Loop de serviço: recebe mensagens até o transporte fechar."""
        await transport.connect()
        try:
            while transport.is_connected:
                try:
                    message = await transport.receive()
                except McpError:
                    break
                response = await self.handle_message(message)
                if response is not None:
                    await transport.send(response)
        finally:
            await transport.close()


class _ServerError(Exception):
    """Erro interno do servidor de referência."""

    def __init__(self, code: int, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


# ------------------------------------------------------------
# Integração: MCPClient como backend do REAInterceptor
# ------------------------------------------------------------
class McpReaInterceptor(REAInterceptor):
    """REAInterceptor cuja fonte é um servidor REA externo via MCP.

    Compõe com o pipeline existente: `feed_engine(mcp_interceptor, engine)`.
    Falhas de comunicação são contidas pelo stream (invariante #7).
    """

    def __init__(
        self,
        client: MCPClient,
        *,
        config: Optional[REAInterceptorConfig] = None,
        profile: Optional[str] = None,
    ) -> None:
        super().__init__(config)
        self.client = client
        self.profile = profile

    async def _on_start(self) -> None:
        if not self.client.is_initialized:
            await self.client.initialize()
        if self.client.session_id is None:
            await self.client.rea_subscribe(self.profile)

    async def _on_stop(self) -> None:
        if self.client.session_id is not None:
            try:
                await self.client.rea_release()
            except McpError:
                logger.warning("[MCP] falha ao liberar sessão (ignorada)")

    async def _capture_raw(self) -> dict[str, Any]:
        return await self.client.rea_capture()


__all__ = [
    "MCPClient",
    "McpTransport",
    "LoopbackMcpTransport",
    "StdioMcpTransport",
    "TcpMcpTransport",
    "ProcessStdioTransport",
    "FakeREAServer",
    "McpReaInterceptor",
    "McpError",
    "McpConnectionError",
    "McpProtocolError",
    "McpTimeoutError",
    "McpValidationError",
]
