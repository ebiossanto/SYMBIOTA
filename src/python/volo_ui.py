"""volo_ui.py — Camada 4 (Volo-UI): Renderizador Reativo de Terminal.

Monta a interface de interação visual baseada estritamente nas restrições
físicas do terminal e na complexidade do hardware detectado
(spec: docs/SYMBIOTA.md, seção 1 — "Volo-UI (Apresentação)").

Degradação honesta:
    - Sem TTY / sem cor  → sem sequências ANSI
    - Sem unicode        → ASCII puro (glyphs mínimos)
    - Terminal estreito  → layout compacto (matriz minimalista)

Invariante central: **nenhuma linha renderizada excede a largura do
terminal** (testável e verificado por `validate_widths()`).
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from dataclasses import dataclass
from enum import IntEnum
from typing import Any, Iterable, Optional, Sequence

logger_names = ("stdout",)


class ColorLevel(IntEnum):
    """Nível de suporte a cor detectado no terminal."""

    NONE = 0
    ANSI16 = 1
    ANSI256 = 2
    TRUECOLOR = 3


@dataclass(frozen=True)
class TerminalCapabilities:
    """Restrições físicas do terminal (fonte da verdade da renderização)."""

    width: int = 80
    height: int = 24
    color_level: ColorLevel = ColorLevel.NONE
    unicode_support: bool = False
    is_tty: bool = False

    def __post_init__(self) -> None:
        if self.width < 20:
            raise ValueError(f"width deve ser >= 20, recebido: {self.width}")
        if self.height < 5:
            raise ValueError(f"height deve ser >= 5, recebido: {self.height}")

    @classmethod
    def detect(
        cls,
        stream: Any = None,
        env: Optional[dict[str, str]] = None,
    ) -> "TerminalCapabilities":
        """Detecta capacidades reais do terminal.

        Usa tamanho real (`shutil.get_terminal_size`), `isatty()` do stream
        e variáveis de ambiente (`COLORTERM`, `TERM`, `NO_COLOR`). Sem TTY
        assume nível ANSI mínimo — renderização segura para pipes/CI.
        """
        environ = os.environ if env is None else env
        stream = stream if stream is not None else sys.stdout

        size = shutil.get_terminal_size(fallback=(80, 24))
        try:
            is_tty = bool(stream.isatty())
        except (AttributeError, ValueError):
            is_tty = False

        color_level = ColorLevel.NONE
        if is_tty and "NO_COLOR" not in environ:
            colorterm = environ.get("COLORTERM", "").lower()
            term = environ.get("TERM", "").lower()
            if "truecolor" in colorterm or "24bit" in colorterm:
                color_level = ColorLevel.TRUECOLOR
            elif "256" in term:
                color_level = ColorLevel.ANSI256
            elif term and term != "dumb":
                color_level = ColorLevel.ANSI16

        unicode_ok = is_tty and _encoding_supports(stream)
        if is_tty:
            locale_ok = (
                "utf" in environ.get("LC_ALL", "").lower()
                or "utf" in environ.get("LC_CTYPE", "").lower()
                or environ.get("TERM", "") != "dumb"
            )
            unicode_ok = unicode_ok and locale_ok
        # Em CI/sem TTY, assume ASCII para saída determinística
        if not is_tty:
            unicode_ok = False

        return cls(
            width=max(20, size.columns),
            height=max(5, size.lines),
            color_level=color_level,
            unicode_support=unicode_ok,
            is_tty=is_tty,
        )

    @property
    def supports_color(self) -> bool:
        return self.color_level > ColorLevel.NONE

    def as_dict(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "color_level": int(self.color_level),
            "unicode_support": self.unicode_support,
            "is_tty": self.is_tty,
        }


@dataclass(frozen=True)
class Glyphs:
    """Conjunto de glifos conforme suporte a unicode."""

    tl: str
    tr: str
    bl: str
    br: str
    h: str
    v: str
    bullet: str
    bar_full: str
    bar_empty: str

    @classmethod
    def unicode_set(cls) -> "Glyphs":
        return cls(
            tl="┌", tr="┐", bl="└", br="┘",
            h="─", v="│", bullet="•",
            bar_full="█", bar_empty="░",
        )

    @classmethod
    def ascii_set(cls) -> "Glyphs":
        return cls(
            tl="+", tr="+", bl="+", br="+",
            h="-", v="|", bullet="*",
            bar_full="#", bar_empty=".",
        )


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _encoding_supports(stream: Any) -> bool:
    """Verifica se o encoding do stream representa glifos de moldura."""
    encoding = getattr(stream, "encoding", None)
    if not encoding:
        return False
    try:
        "─•█".encode(encoding)
    except (UnicodeEncodeError, LookupError, TypeError):
        return False
    return True


def visible_width(line: str) -> int:
    """Largura visível de uma linha (ignora sequências ANSI)."""
    return len(_ANSI_RE.sub("", line))


class VoloUIRenderer:
    """Renderizador reativo do MUTACORE.

    Escolhe o modo de apresentação a partir do contrato ativo:
        - banda caótica  → Minimalist_Terminal_Matrix (matriz densa, 1 linha)
        - banda estável  → Rich_Terminal_Glyphs (painel completo)
    e degrada conforme as capacidades físicas do terminal.
    """

    VERSION = "1.4"

    def __init__(self, capabilities: Optional[TerminalCapabilities] = None) -> None:
        self.capabilities = capabilities or TerminalCapabilities.detect()
        self.glyphs = (
            Glyphs.unicode_set()
            if self.capabilities.unicode_support
            else Glyphs.ascii_set()
        )

    # --------------------------------------------------------
    # Cores
    # --------------------------------------------------------
    def _paint(self, text: str, color_code: str) -> str:
        if not self.capabilities.supports_color:
            return text
        return f"\x1b[{color_code}m{text}\x1b[0m"

    # --------------------------------------------------------
    # Renderização
    # --------------------------------------------------------
    def render(
        self,
        *,
        component_type: str,
        protocol: str,
        entropy: float,
        entropy_band: str,
        buffer_size: int,
        ui_mode: str,
        harnesses: Sequence[Any] = (),
        width: Optional[int] = None,
    ) -> str:
        """Renderiza um quadro completo respeitando o terminal."""
        limit = max(20, width or self.capabilities.width)
        matrix_mode = ui_mode == "Minimalist_Terminal_Matrix" or limit < 60

        if matrix_mode:
            lines = self._render_matrix(
                component_type=component_type,
                protocol=protocol,
                entropy=entropy,
                entropy_band=entropy_band,
                buffer_size=buffer_size,
                harnesses=harnesses,
                limit=limit,
            )
        else:
            lines = self._render_panel(
                component_type=component_type,
                protocol=protocol,
                entropy=entropy,
                entropy_band=entropy_band,
                buffer_size=buffer_size,
                harnesses=harnesses,
                limit=limit,
            )
        return "\n".join(lines)

    def _render_matrix(
        self,
        *,
        component_type: str,
        protocol: str,
        entropy: float,
        entropy_band: str,
        buffer_size: int,
        harnesses: Sequence[Any],
        limit: int,
    ) -> list[str]:
        """Matriz minimalista: uma linha densa, ideal para ambientes caóticos."""
        short_protocol = (
            "async-stochastic"
            if protocol.startswith("Asynchronous")
            else "sync-deterministic"
        )
        color = (
            self._paint("!", "33") if entropy_band == "chaotic" else self._paint("~", "32")
        )
        body = (
            f"[MUTACORE] {component_type} | {short_protocol} | "
            f"buf={buffer_size}B | H={entropy:.2f} {entropy_band} | "
            f"harnesses={len(harnesses)}"
        )
        return [self._fit(f"{color} {body}", limit)]

    def _render_panel(
        self,
        *,
        component_type: str,
        protocol: str,
        entropy: float,
        entropy_band: str,
        buffer_size: int,
        harnesses: Sequence[Any],
        limit: int,
    ) -> list[str]:
        """Painel rico com moldura, para ambientes estáveis e terminais largos."""
        g = self.glyphs
        inner = limit - 4  # spaces + 2 borders

        title = f" MUTACORE v{self.VERSION} "
        rows: list[tuple[str, str]] = [
            ("Component", component_type),
            ("Protocol", protocol),
            ("Buffer", f"{buffer_size} B"),
            ("Entropy", f"{entropy:.2f} bits [{entropy_band}]"),
            ("Terminal", self._terminal_summary()),
        ]
        active = [h for h in harnesses if getattr(h, "status", "") == "active"]
        rows.append(("Harness", f"{len(active)}/{len(harnesses)} active"))

        lines: list[str] = [self._frame_top(title, inner, g)]
        for label, value in rows:
            colored_value = (
                self._paint(value, "33") if label == "Entropy" and entropy_band == "chaotic"
                else value
            )
            lines.append(self._frame_row(f"{label:<10}: {colored_value}", inner, g))
        lines.append(self._entropy_bar(entropy, entropy_band, inner, g))
        lines.append(self._frame_bottom(inner, g))
        return lines

    # --------------------------------------------------------
    # Componentes de frame
    # --------------------------------------------------------
    def _frame_top(self, title: str, inner: int, g: Glyphs) -> str:
        visible_title = title[: max(0, inner - 2)]
        pad = inner - visible_width(visible_title)
        left = 2
        right = max(0, pad - left)
        return f"{g.tl}{g.h * left}{visible_title}{g.h * right}{g.tr}"

    def _frame_row(self, content: str, inner: int, g: Glyphs) -> str:
        return self._frame_row_plain(content, inner, g)

    def _frame_row_plain(self, content: str, inner: int, g: Glyphs) -> str:
        # Trunca pelo tamanho VISÍVEL (ANSI não conta) e complete com espaços
        visible = _ANSI_RE.sub("", content)
        if len(visible) > inner:
            content = visible[: inner - 1] + "…"
            visible = content
        pad = inner - len(visible)
        return f"{g.v} {content}{' ' * max(0, pad)}{g.v}"

    def _frame_bottom(self, inner: int, g: Glyphs) -> str:
        return f"{g.bl}{g.h * inner}{g.br}"

    def _entropy_bar(
        self, entropy: float, entropy_band: str, inner: int, g: Glyphs
    ) -> str:
        """Barra de entropia proporcional (0..8 bits mapeado na largura)."""
        bar_width = min(28, max(6, inner - 14))
        ratio = min(1.0, entropy / 8.0)
        filled = int(round(bar_width * ratio))
        bar = g.bar_full * filled + g.bar_empty * (bar_width - filled)
        return self._frame_row_plain(f"{'Entropy':<10}: [{bar}] {entropy:.2f}", inner, g)

    def _terminal_summary(self) -> str:
        c = self.capabilities
        color = {0: "none", 1: "16", 2: "256", 3: "true"}.get(int(c.color_level), "?")
        uni = "unicode" if c.unicode_support else "ascii"
        return f"{c.width}x{c.height} tty={int(c.is_tty)} {color} {uni}"

    # --------------------------------------------------------
    # Utilidades
    # --------------------------------------------------------
    @staticmethod
    def _fit(line: str, limit: int) -> str:
        """Garante que a linha visível não exceda `limit`."""
        if visible_width(line) <= limit:
            return line
        plain = _ANSI_RE.sub("", line)
        if plain == line:  # sem ANSI: corte simples
            return plain[: limit - 1] + "…" if limit > 1 else plain[:limit]
        # Com ANSI: reaplica os códigos de estilo no trecho cortado.
        # Não se usa slice por contagem — isso cortaria sequences ao meio.
        codes = "".join(m.group(0) for m in _ANSI_RE.finditer(line))
        codes = codes.replace("\x1b[0m", "")  # reset vai para o final
        if limit <= 1:
            return codes + plain[:limit] + "\x1b[0m"
        return codes + plain[: limit - 1] + "…\x1b[0m"

    def validate_widths(self, frame: str, limit: Optional[int] = None) -> bool:
        """Verifica o invariante: nenhuma linha excede a largura do terminal."""
        bound = limit or self.capabilities.width
        return all(visible_width(line) <= bound for line in frame.splitlines())


__all__ = [
    "VoloUIRenderer",
    "TerminalCapabilities",
    "Glyphs",
    "ColorLevel",
    "visible_width",
]