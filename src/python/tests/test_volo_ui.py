# tests/test_volo_ui.py
"""Testes do VoloUIRenderer — Camada 4 (apresentação adaptativa)."""

import io
import re

import pytest

from volo_ui import (
    ColorLevel,
    Glyphs,
    TerminalCapabilities,
    VoloUIRenderer,
    visible_width,
)

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def make_ui(width=80, unicode_ok=True, color=ColorLevel.ANSI256) -> VoloUIRenderer:
    return VoloUIRenderer(
        TerminalCapabilities(
            width=width,
            height=24,
            color_level=color,
            unicode_support=unicode_ok,
            is_tty=True,
        )
    )


def render(ui, **overrides):
    kwargs = {
        "component_type": "gpu_legacy",
        "protocol": "Deterministic_Sync_Harness",
        "entropy": 2.0,
        "entropy_band": "stable",
        "buffer_size": 1024,
        "ui_mode": "Rich_Terminal_Glyphs",
    }
    kwargs.update(overrides)
    return ui.render(**kwargs)


# ------------------------------------------------------------
# Testes: Detecção de capacidades
# ------------------------------------------------------------
class TestCapabilitiesDetection:
    def test_detect_defaults_when_not_tty(self):
        caps = TerminalCapabilities.detect()
        assert caps.width >= 20
        assert caps.height >= 5
        assert caps.is_tty is False
        assert caps.supports_color is False

    def test_detect_non_tty_disables_unicode(self):
        stream = io.StringIO()  # StringIO não é TTY
        caps = TerminalCapabilities.detect(stream, env={})
        assert caps.is_tty is False
        assert caps.unicode_support is False

    def test_detect_no_color_env_wins(self):
        class FakeTTY(io.StringIO):
            encoding = "utf-8"

            def isatty(self) -> bool:
                return True

        caps = TerminalCapabilities.detect(
            FakeTTY(), env={"NO_COLOR": "1", "COLORTERM": "truecolor"}
        )
        assert caps.supports_color is False

    def test_detect_truecolor(self):
        class FakeTTY(io.StringIO):
            encoding = "utf-8"

            def isatty(self) -> bool:
                return True

        caps = TerminalCapabilities.detect(
            FakeTTY(), env={"COLORTERM": "truecolor", "TERM": "xterm-256color"}
        )
        assert caps.color_level is ColorLevel.TRUECOLOR
        assert caps.unicode_support is True

    def test_detect_ansi16(self):
        class FakeTTY(io.StringIO):
            encoding = "utf-8"

            def isatty(self) -> bool:
                return True

        caps = TerminalCapabilities.detect(FakeTTY(), env={"TERM": "xterm"})
        assert caps.color_level is ColorLevel.ANSI16

    def test_non_utf8_encoding_disables_unicode(self):
        """Console legado (cp1252) não pode receber glifos de moldura."""
        class LegacyTTY(io.StringIO):
            encoding = "cp1252"

            def isatty(self) -> bool:
                return True

        caps = TerminalCapabilities.detect(LegacyTTY(), env={"TERM": "xterm"})
        assert caps.unicode_support is False

    def test_invalid_dimensions_rejected(self):
        with pytest.raises(ValueError, match="width"):
            TerminalCapabilities(width=5)
        with pytest.raises(ValueError, match="height"):
            TerminalCapabilities(height=1)


# ------------------------------------------------------------
# Testes: Invariante de largura
# ------------------------------------------------------------
class TestWidthInvariant:
    @pytest.mark.parametrize("width", [20, 40, 60, 80, 120, 200])
    def test_no_line_exceeds_width(self, width):
        ui = make_ui(width=width)
        frame = render(ui)
        assert ui.validate_widths(frame), f"linha excedeu {width}"

    @pytest.mark.parametrize("entropy", [0.0, 1.5, 4.5, 6.0, 8.0, 100.0])
    def test_entropy_extremes_respect_width(self, entropy):
        ui = make_ui(width=32)
        frame = render(ui, entropy=entropy)
        assert ui.validate_widths(frame)

    def test_long_component_name_truncated(self):
        ui = make_ui(width=30)
        frame = render(ui, component_type="componente" * 20)
        assert ui.validate_widths(frame)
        assert "…" in frame or len(frame.splitlines()) == 1

    def test_matrix_mode_always_fits(self):
        ui = make_ui(width=24)
        frame = render(
            ui,
            ui_mode="Minimalist_Terminal_Matrix",
            component_type="chaos_bus",
            protocol="Asynchronous_Stochastic_Relaxation",
            entropy=5.0,
            entropy_band="chaotic",
        )
        assert ui.validate_widths(frame)
        assert len(frame.splitlines()) == 1


# ------------------------------------------------------------
# Testes: Degradação
# ------------------------------------------------------------
class TestDegradation:
    def test_ascii_mode_has_no_unicode(self):
        ui = make_ui(unicode_ok=False)
        frame = render(ui)
        for glyph in "─│┌┐└┘█░•":
            assert glyph not in frame

    def test_unicode_mode_has_box_glyphs(self):
        ui = make_ui(unicode_ok=True)
        frame = render(ui)
        assert "─" in frame

    def test_no_color_emits_no_ansi(self):
        ui = make_ui(color=ColorLevel.NONE)
        frame = render(ui, entropy=6.0, entropy_band="chaotic")
        assert ANSI_RE.search(frame) is None

    def test_color_mode_emits_ansi(self):
        ui = make_ui(color=ColorLevel.ANSI256)
        frame = render(ui, entropy=6.0, entropy_band="chaotic")
        assert ANSI_RE.search(frame) is not None
        # ANSI não conta na largura
        assert ui.validate_widths(frame)

    def test_narrow_terminal_forces_matrix(self):
        ui = make_ui(width=40)
        frame = render(ui, ui_mode="Rich_Terminal_Glyphs")
        # Matrix mode: 1 linha
        assert len(frame.splitlines()) == 1

    def test_wide_terminal_keeps_panel(self):
        ui = make_ui(width=100)
        frame = render(ui, ui_mode="Rich_Terminal_Glyphs")
        assert len(frame.splitlines()) > 3


# ------------------------------------------------------------
# Testes: Conteúdo
# ------------------------------------------------------------
class TestContent:
    def test_panel_contains_contract_fields(self):
        ui = make_ui()
        frame = render(ui)
        assert "gpu_legacy" in frame
        assert "Deterministic_Sync_Harness" in frame
        assert "1024" in frame
        assert "stable" in frame

    def test_matrix_contains_short_protocol(self):
        ui = make_ui()
        frame = render(
            ui,
            ui_mode="Minimalist_Terminal_Matrix",
            protocol="Asynchronous_Stochastic_Relaxation",
        )
        assert "async-stochastic" in frame
        assert "[MUTACORE]" in frame

    def test_sync_protocol_short_name(self):
        ui = make_ui()
        frame = render(ui, ui_mode="Minimalist_Terminal_Matrix")
        assert "sync-deterministic" in frame

    def test_entropy_bar_proportional(self):
        ui = make_ui(width=80)
        low = render(ui, entropy=0.0)
        high = render(ui, entropy=8.0)
        g = ui.glyphs
        assert low.count(g.bar_empty) > high.count(g.bar_empty)

    def test_harness_count_displayed(self):
        ui = make_ui(width=120)
        frame = render(ui, ui_mode="Minimalist_Terminal_Matrix")
        assert "harnesses=0" in frame

    def test_chaotic_band_marked(self):
        ui = make_ui(color=ColorLevel.NONE)
        frame = render(ui, entropy_band="chaotic", entropy=6.0)
        assert "chaotic" in frame


# ------------------------------------------------------------
# Testes: Utilitários
# ------------------------------------------------------------
class TestUtilities:
    def test_visible_width_ignores_ansi(self):
        assert visible_width("\x1b[31mabc\x1b[0m") == 3

    def test_glyph_sets_differ(self):
        assert Glyphs.unicode_set().tl != Glyphs.ascii_set().tl
        assert Glyphs.ascii_set().tl == "+"

    def test_fit_truncates_plain(self):
        line = "x" * 100
        fitted = VoloUIRenderer._fit(line, 20)
        assert visible_width(fitted) <= 20

    def test_fit_preserves_ansi_reset(self):
        line = "\x1b[31m" + "x" * 100 + "\x1b[0m"
        fitted = VoloUIRenderer._fit(line, 20)
        assert visible_width(fitted) <= 20
        assert fitted.endswith("\x1b[0m")

    def test_capabilities_as_dict(self):
        caps = TerminalCapabilities(width=100, height=30)
        data = caps.as_dict()
        assert data["width"] == 100
        assert data["color_level"] == 0

    def test_render_with_custom_width_argument(self):
        ui = make_ui(width=100)
        frame = render(ui, width=40)
        assert ui.validate_widths(frame, limit=40)