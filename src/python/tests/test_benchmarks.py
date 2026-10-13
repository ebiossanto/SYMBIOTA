# tests/test_benchmarks.py
"""Testes dos benchmarks — verifica o orçamento de latência p95 < 10ms."""

import json

import pytest

from benchmarks import (
    LATENCY_BUDGET_MS,
    BenchmarkResult,
    BenchmarkSuite,
    build_suite,
    main,
)


# ------------------------------------------------------------
# Testes: Estatística
# ------------------------------------------------------------
class TestBenchmarkStatistics:
    def test_percentiles_computed(self):
        result = BenchmarkResult(
            name="x",
            iterations=100,
            samples_ms=[float(i) for i in range(1, 101)],
        )
        assert result.p50_ms == pytest.approx(50.5, abs=1.0)
        assert result.p95_ms >= result.p50_ms
        assert result.max_ms == 100.0
        assert result.mean_ms == pytest.approx(50.5)

    def test_empty_result(self):
        result = BenchmarkResult(name="x", iterations=0)
        assert result.mean_ms == 0.0
        assert result.p95_ms == 0.0
        assert result.max_ms == 0.0
        assert result.within_budget() is True

    def test_budget_detection(self):
        fast = BenchmarkResult("fast", 10, [0.1] * 10)
        slow = BenchmarkResult("slow", 10, [50.0] * 10)
        assert fast.within_budget(10.0) is True
        assert slow.within_budget(10.0) is False

    def test_as_dict(self):
        result = BenchmarkResult("x", 3, [1.0, 2.0, 3.0])
        data = result.as_dict()
        assert data["iterations"] == 3
        assert data["within_budget"] is True
        json.dumps(data)  # serializável


@pytest.fixture(scope="class")
def benchmark_suite():
    """Suíte medida uma vez por classe (iterações reduzidas p/ CI)."""
    return build_suite(iterations=60)


# ------------------------------------------------------------
# Testes: Execução da suíte
# ------------------------------------------------------------
class TestSuiteExecution:
    def test_measure_records_result(self):
        suite = BenchmarkSuite(iterations=10, warmup=2)
        suite.measure("noop", lambda: None)
        assert len(suite.results) == 1
        assert suite.results[0].name == "noop"
        assert len(suite.results[0].samples_ms) == 10

    def test_warmup_does_not_pollute_samples(self):
        suite = BenchmarkSuite(iterations=5, warmup=100)
        suite.measure("noop", lambda: None)
        assert len(suite.results[0].samples_ms) == 5

    def test_measure_async(self):
        suite = BenchmarkSuite(iterations=5, warmup=1)

        async def op():
            return 1

        suite.measure_async("async_noop", op)
        assert len(suite.results[0].samples_ms) == 5

    def test_report_and_violations(self):
        suite = BenchmarkSuite(iterations=5, warmup=1, budget_ms=10.0)
        suite.results.append(BenchmarkResult("fast", 5, [0.1] * 5))
        suite.results.append(BenchmarkResult("slow", 5, [99.0] * 5))
        assert suite.all_within_budget is False
        assert len(suite.violations) == 1
        report = suite.report()
        assert "VIOLATION" in report
        assert "fast" in report and "slow" in report


# ------------------------------------------------------------
# Testes: Orçamento de latência (o alvo da Fase 4)
# ------------------------------------------------------------
class TestLatencyBudget:
    @pytest.mark.parametrize(
        "name",
        [
            "core.entropy",
            "core.adapt_interface",
            "adaptation.binding_cold",
            "adaptation.binding_cached",
            "adaptation.harness_spawn",
            "sandbox.execute",
            "ui.render_panel",
            "pipeline.full_cycle",
        ],
    )
    def test_each_operation_within_budget(self, benchmark_suite, name):
        result = next(r for r in benchmark_suite.results if r.name == name)
        assert result.within_budget(LATENCY_BUDGET_MS), (
            f"{name} excedeu orçamento: p95={result.p95_ms:.3f}ms "
            f"(limite {LATENCY_BUDGET_MS}ms)"
        )

    def test_full_suite_within_budget(self, benchmark_suite):
        assert benchmark_suite.all_within_budget, [
            v.name for v in benchmark_suite.violations
        ]

    def test_pipeline_end_to_end_is_fast(self, benchmark_suite):
        """Pipeline completo (sensor→núcleo→binding) abaixo de 10ms p95."""
        result = next(
            r for r in benchmark_suite.results if r.name == "pipeline.full_cycle"
        )
        assert result.p95_ms < 10.0
        assert result.mean_ms < 10.0

    def test_cache_is_faster_than_cold_generation(self, benchmark_suite):
        cold = next(
            r for r in benchmark_suite.results if r.name == "adaptation.binding_cold"
        )
        cached = next(
            r for r in benchmark_suite.results if r.name == "adaptation.binding_cached"
        )
        assert cached.p95_ms < cold.p95_ms


# ------------------------------------------------------------
# Testes: CLI
# ------------------------------------------------------------
class TestCli:
    def test_cli_json_output(self, capsys):
        exit_code = main(["--iterations", "10", "--warmup", "2", "--json"])
        captured = capsys.readouterr()
        assert exit_code == 0
        data = json.loads(captured.out)
        assert data["all_within_budget"] is True
        assert len(data["results"]) == 8

    def test_cli_text_report(self, capsys):
        exit_code = main(["--iterations", "10", "--warmup", "2"])
        captured = capsys.readouterr()
        assert exit_code == 0
        assert "orçamento" in captured.out
        assert "pipeline.full_cycle" in captured.out
