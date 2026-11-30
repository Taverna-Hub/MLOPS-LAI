"""Testes unitários dos scripts e cálculos estatísticos da AV2 (Parte 2)."""

import json
import math
import tempfile
import unittest
from pathlib import Path

import httpx

from monitoring.generate_datasets import generate_all
from monitoring.run_av2_experiment import enrich_with_server_logs, submit_dataset
from src.agent.analyzer import _classificar_heuristicamente
from src.monitoring import new_record
from src.schemas import PedidoLAIRequest

try:
    from monitoring.stats_av2 import (
        analyze_experiment,
        compute_ks_test,
        compute_psi,
        export_charts,
        nonparametric_latency_stats,
    )

    HAS_ANALYTICS = True
except ImportError:
    HAS_ANALYTICS = False


class DatasetGenerationTests(unittest.TestCase):
    def test_datasets_have_at_least_100_valid_inputs_and_exact_routing(self):
        with tempfile.TemporaryDirectory() as tmp:
            ref_path, prod_path = generate_all(Path(tmp), seed=20261129)
            for path in (ref_path, prod_path):
                bundle = json.loads(path.read_text(encoding="utf-8"))
                cases = bundle["cases"]
                self.assertGreaterEqual(len(cases), 100)
                self.assertEqual(len(cases), 120)
                for case in cases:
                    self.assertEqual(case["expected_status"], 200)
                    pedido = PedidoLAIRequest(**case["payload"])
                    if case["kind"] == "abstencao":
                        self.assertTrue(
                            not pedido.orgao_destinatario.strip()
                            or len(pedido.detalhamento_solicitacao.strip()) < 5
                        )
                    elif case["kind"] == "modelo_remoto":
                        res = _classificar_heuristicamente(pedido)
                        self.assertEqual(res["nivel_risco"].value, "MEDIO")
                        self.assertNotIn("inss", pedido.orgao_destinatario.lower())
                    elif case["kind"] == "heuristica":
                        res = _classificar_heuristicamente(pedido)
                        self.assertEqual(res["nivel_risco"].value, case["expected_level"])


class ExperimentRunnerTests(unittest.TestCase):
    def test_submit_dataset_and_log_enrichment(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ds_path = tmp_path / "mini.json"
            ds_path.write_text(
                json.dumps(
                    {
                        "dataset": "mini",
                        "cases": [
                            {
                                "name": "mini-001",
                                "dataset": "mini",
                                "kind": "heuristica",
                                "expected_status": 200,
                                "expected_level": "BAIXO",
                                "payload": {
                                    "protocolo": "MINI-001",
                                    "data_registro": "2026-11-16T10:00:00-03:00",
                                    "orgao_destinatario": "Universidade Federal de Exemplo",
                                    "origem_solicitacao": "Internet",
                                    "forma_resposta": "E-mail",
                                    "resumo_solicitacao": "Calendário acadêmico",
                                    "detalhamento_solicitacao": "Solicito cópia em PDF do calendário acadêmico vigente.",
                                },
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            def handler(request: httpx.Request) -> httpx.Response:
                return httpx.Response(
                    200,
                    headers={"x-request-id": "req-abc-123"},
                    json={
                        "protocolo": "MINI-001",
                        "nivel_risco": "BAIXO",
                        "score_risco": 0.12,
                        "fatores_risco": ["Informação ostensiva"],
                        "recomendacao_sic": "Enviar link.",
                        "tempo_processamento_ms": 0.4,
                    },
                )

            with httpx.Client(
                base_url="http://test", transport=httpx.MockTransport(handler)
            ) as client:
                rows = submit_dataset(client, ds_path, remote_delay=0.0)

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["status_code"], 200)
            self.assertEqual(rows[0]["nivel_risco"], "BAIXO")
            self.assertEqual(rows[0]["request_id"], "req-abc-123")

            log_path = tmp_path / "requests.jsonl"
            rec = new_record("POST") | {
                "timestamp": "2026-11-29T12:00:00.000000+00:00",
                "request_id": "req-abc-123",
                "endpoint": "/predict",
                "status_code": 200,
                "http_latency_ms": 0.9,
                "result_source": "heuristica",
                "request_bytes": 321,
            }
            log_path.write_text(json.dumps(rec) + "\n", encoding="utf-8")
            matched = enrich_with_server_logs(rows, [log_path])
            self.assertEqual(len(matched), 1)
            self.assertEqual(rows[0]["http_latency_ms"], 0.9)
            self.assertEqual(rows[0]["result_source"], "heuristica")


@unittest.skipUnless(HAS_ANALYTICS, "Dependências opcionais [analytics] não instaladas")
class Av2StatisticsTests(unittest.TestCase):
    def test_nonparametric_latency_percentiles_and_sla(self):
        values = list(range(1, 101))  # 1..100
        stats = nonparametric_latency_stats(values, sla_threshold_ms=95.0)
        self.assertEqual(stats["count"], 100)
        self.assertAlmostEqual(stats["p50_median"], 50.5)
        self.assertAlmostEqual(stats["p90"], 90.1)
        self.assertAlmostEqual(stats["p95"], 95.05)
        self.assertAlmostEqual(stats["p99"], 99.01)
        self.assertFalse(stats["sla_p95_pass"])
        self.assertEqual(stats["within_sla_count"], 95)

        stats_pass = nonparametric_latency_stats(values, sla_threshold_ms=96.0)
        self.assertTrue(stats_pass["sla_p95_pass"])

    def test_ks_identical_and_shifted_distributions(self):
        ref = [float(i) for i in range(100, 300, 2)]
        same = compute_ks_test(ref, ref)
        self.assertEqual(same["statistic"], 0.0)
        self.assertEqual(same["status"], "estavel")

        shifted = compute_ks_test(ref, [v + 400.0 for v in ref])
        self.assertEqual(shifted["statistic"], 1.0)
        self.assertLess(shifted["p_value"], 1e-6)
        self.assertEqual(shifted["status"], "drift_significativo")

    def test_psi_identical_shifted_and_zero_smoothing(self):
        ref = ["BAIXO"] * 50 + ["MEDIO"] * 30 + ["ALTO"] * 20
        same = compute_psi(ref, ref)
        self.assertEqual(same["psi"], 0.0)
        self.assertFalse(same["zero_smoothed"])
        self.assertEqual(same["status"], "estavel")

        prod = ["BAIXO"] * 10 + ["MEDIO"] * 30 + ["ALTO"] * 60
        expected = (0.1 - 0.5) * math.log(0.1 / 0.5) + (0.6 - 0.2) * math.log(0.6 / 0.2)
        shifted = compute_psi(ref, prod)
        self.assertAlmostEqual(shifted["psi"], expected, places=5)
        self.assertEqual(shifted["status"], "drift_significativo")

        with_new_cat = compute_psi(ref, prod + ["INDETERMINADO"] * 5)
        self.assertTrue(with_new_cat["zero_smoothed"])
        self.assertTrue(math.isfinite(with_new_cat["psi"]))

    def test_analyze_experiment_and_export_charts(self):
        ref_rows = [
            {
                "case": f"ref-{i}",
                "dataset": "reference",
                "status_code": 200,
                "expected_source": "heuristica",
                "result_source": "heuristica",
                "orgao_destinatario": "UFEX",
                "origem_solicitacao": "Internet",
                "forma_resposta": "E-mail",
                "resumo_chars": 30 + (i % 10),
                "detalhamento_chars": 150 + i * 2,
                "request_bytes": 350 + i * 2,
                "nivel_risco": "BAIXO" if i < 60 else ("MEDIO" if i < 90 else "ALTO"),
                "score_risco": 0.12 if i < 60 else (0.58 if i < 90 else 0.88),
                "client_latency_ms": 2.0 + (i % 5) * 0.2,
                "http_latency_ms": 0.8 + (i % 5) * 0.1,
            }
            for i in range(100)
        ]
        prod_rows = [
            {
                "case": f"prod-{i}",
                "dataset": "production",
                "status_code": 200,
                "expected_source": "modelo_remoto" if i >= 90 else "heuristica",
                "result_source": "modelo_remoto" if i >= 90 else "heuristica",
                "orgao_destinatario": "Ministério da Saúde",
                "origem_solicitacao": "Internet",
                "forma_resposta": "Sistema",
                "resumo_chars": 50 + (i % 15),
                "detalhamento_chars": 450 + i * 3,
                "request_bytes": 650 + i * 3,
                "nivel_risco": "ALTO" if i < 65 else ("MEDIO" if i < 85 else "INDETERMINADO"),
                "score_risco": 0.88 if i < 65 else (0.50 if i < 85 else 0.0),
                "client_latency_ms": 3500.0 + i * 20.0 if i >= 90 else 2.2 + (i % 5) * 0.2,
                "http_latency_ms": 3480.0 + i * 20.0 if i >= 90 else 0.9 + (i % 5) * 0.1,
            }
            for i in range(100)
        ]
        analysis = analyze_experiment(ref_rows, prod_rows, sla_threshold_ms=400.0)
        self.assertEqual(analysis["counts"]["total"], 200)
        self.assertEqual(
            analysis["drift"]["primary_input"]["result"]["status"], "drift_significativo"
        )
        self.assertEqual(
            analysis["drift"]["primary_output"]["result"]["status"], "drift_significativo"
        )

        with tempfile.TemporaryDirectory() as tmp:
            charts = export_charts(ref_rows, prod_rows, analysis, Path(tmp))
            self.assertEqual(len(charts), 4)
            for path in charts:
                self.assertTrue(path.exists())
                self.assertGreater(path.stat().st_size, 1000)

    def test_versioned_av2_results_and_charts_reconcile(self):
        results_dir = Path("monitoring/av2_results")
        ref_rows = json.loads((results_dir / "reference_results.json").read_text(encoding="utf-8"))
        prod_rows = json.loads(
            (results_dir / "production_results.json").read_text(encoding="utf-8")
        )
        saved = json.loads((results_dir / "av2_analysis.json").read_text(encoding="utf-8"))

        self.assertGreaterEqual(len(ref_rows), 100)
        self.assertGreaterEqual(len(prod_rows), 100)
        recomputed = analyze_experiment(ref_rows, prod_rows, sla_threshold_ms=400.0)
        self.assertEqual(recomputed["counts"], saved["counts"])
        self.assertEqual(
            recomputed["latency"]["client_latency_ms"]["all"]["p95"],
            saved["latency"]["client_latency_ms"]["all"]["p95"],
        )
        self.assertEqual(
            recomputed["drift"]["primary_input"]["result"]["statistic"],
            saved["drift"]["primary_input"]["result"]["statistic"],
        )
        self.assertEqual(
            recomputed["drift"]["primary_output"]["result"]["psi"],
            saved["drift"]["primary_output"]["result"]["psi"],
        )
        for chart_name in (
            "latencia_boxplot_violino.png",
            "latencia_percentis_sla.png",
            "drift_ks_detalhamento_chars.png",
            "drift_psi_nivel_risco.png",
        ):
            chart_path = Path("docs/images/av2") / chart_name
            self.assertTrue(chart_path.exists(), f"Gráfico ausente: {chart_path}")
            self.assertGreater(chart_path.stat().st_size, 5000)


if __name__ == "__main__":
    unittest.main()
