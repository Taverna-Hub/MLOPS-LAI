"""Submete os conjuntos de referência e produção ao endpoint POST /predict e registra os resultados.

Registra o tempo de resposta ponta a ponta de cada requisição no cliente (`client_latency_ms`),
os campos de entrada e saída da API e, quando disponível, enriquece cada linha com os metadados
do servidor em `logs/requests.jsonl` correlacionados por `X-Request-ID`.
"""

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from monitoring.report import read_records

DEFAULT_REF_PATH = Path("monitoring/datasets/reference.json")
DEFAULT_PROD_PATH = Path("monitoring/datasets/production.json")
DEFAULT_OUTPUT_DIR = Path("monitoring/av2_results")


def submit_dataset(
    client: httpx.Client,
    dataset_path: Path,
    *,
    remote_delay: float = 2.0,
) -> list[dict]:
    """Envia todos os casos de um conjunto JSON ao endpoint POST /predict."""
    bundle = json.loads(dataset_path.read_text(encoding="utf-8"))
    dataset_name = bundle["dataset"]
    cases = bundle["cases"]
    rows: list[dict] = []

    for idx, case in enumerate(cases, start=1):
        payload = case["payload"]
        started = time.perf_counter()
        row = {
            "index": idx,
            "case": case["name"],
            "dataset": dataset_name,
            "expected_source": case["kind"],
            "expected_status": case["expected_status"],
            "expected_level": case.get("expected_level"),
            "orgao_destinatario": payload["orgao_destinatario"],
            "origem_solicitacao": payload["origem_solicitacao"],
            "forma_resposta": payload["forma_resposta"],
            "resumo_chars": len(payload["resumo_solicitacao"]),
            "detalhamento_chars": len(payload["detalhamento_solicitacao"]),
            "status_code": None,
            "request_id": None,
            "client_latency_ms": None,
            "nivel_risco": None,
            "score_risco": None,
            "fatores_count": None,
            "tempo_processamento_ms": None,
            "error": None,
        }
        try:
            response = client.post("/predict", json=payload)
            elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
            row["status_code"] = response.status_code
            row["request_id"] = response.headers.get("x-request-id")
            row["client_latency_ms"] = elapsed_ms
            if response.status_code == 200:
                body = response.json()
                row["nivel_risco"] = body.get("nivel_risco")
                row["score_risco"] = body.get("score_risco")
                row["fatores_count"] = len(body.get("fatores_risco", []))
                row["tempo_processamento_ms"] = body.get("tempo_processamento_ms")
            else:
                row["error"] = f"HTTP {response.status_code}"
        except httpx.RequestError as exc:
            row["client_latency_ms"] = round((time.perf_counter() - started) * 1000, 3)
            row["error"] = type(exc).__name__

        rows.append(row)
        print(
            f"[{dataset_name} {idx:03d}/{len(cases):03d}] {case['name']} "
            f"status={row['status_code']} level={row['nivel_risco']} "
            f"client_ms={row['client_latency_ms']}",
            flush=True,
        )

        if case["kind"] == "modelo_remoto" and remote_delay > 0:
            time.sleep(remote_delay)

    return rows


def enrich_with_server_logs(rows: list[dict], log_paths: list[Path]) -> list[dict]:
    """Correlaciona cada linha do cliente com o evento correspondente no JSONL do servidor."""
    existing = [p for p in log_paths if p.exists()]
    if not existing:
        return []
    ids = {r["request_id"] for r in rows if r.get("request_id")}
    if not ids:
        return []
    records = read_records(existing, ids=ids)
    by_id = {rec["request_id"]: rec for rec in records}
    server_fields = (
        "timestamp",
        "http_latency_ms",
        "analysis_ms",
        "remote_latency_ms",
        "request_bytes",
        "result_source",
        "remote_attempted",
        "remote_status_code",
        "remote_error",
        "schema_valid",
        "requested_model",
        "served_model",
        "provider",
        "prompt_tokens",
        "completion_tokens",
        "reasoning_tokens",
        "cost_usd",
    )
    for row in rows:
        rec = by_id.get(row.get("request_id"))
        if rec is None:
            continue
        for field in server_fields:
            row[field] = rec.get(field)
    return records


def run_experiment(
    *,
    base_url: str = "http://localhost:8000",
    ref_path: Path = DEFAULT_REF_PATH,
    prod_path: Path = DEFAULT_PROD_PATH,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    log_paths: list[Path] | None = None,
    remote_delay: float = 2.0,
    timeout: float = 180.0,
) -> dict:
    """Executa a submissão dos dois conjuntos e persiste resultados e metadados."""
    output_dir.mkdir(parents=True, exist_ok=True)
    log_paths = log_paths or [Path("logs/requests.jsonl")]

    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout) as client:
        health = client.get("/health")
        health.raise_for_status()
        health_info = health.json()

        metrics_before = client.get("/metrics")
        metrics_before.raise_for_status()
        (output_dir / "metrics_before.prom").write_text(metrics_before.text, encoding="utf-8")

        ref_rows = submit_dataset(client, ref_path, remote_delay=remote_delay)
        prod_rows = submit_dataset(client, prod_path, remote_delay=remote_delay)

        metrics_after = client.get("/metrics")
        metrics_after.raise_for_status()
        (output_dir / "metrics_after.prom").write_text(metrics_after.text, encoding="utf-8")

    all_rows = ref_rows + prod_rows
    matched_records = enrich_with_server_logs(all_rows, log_paths)

    (output_dir / "reference_results.json").write_text(
        json.dumps(ref_rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output_dir / "production_results.json").write_text(
        json.dumps(prod_rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if matched_records:
        (output_dir / "requests_av2.jsonl").write_text(
            "\n".join(json.dumps(rec, ensure_ascii=False) for rec in matched_records) + "\n",
            encoding="utf-8",
        )

    finished_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    metadata = {
        "started_at_utc": started_at,
        "finished_at_utc": finished_at,
        "base_url": base_url,
        "health": health_info,
        "reference_dataset": str(ref_path),
        "production_dataset": str(prod_path),
        "reference_count": len(ref_rows),
        "production_count": len(prod_rows),
        "reference_ok": sum(r["status_code"] == 200 for r in ref_rows),
        "production_ok": sum(r["status_code"] == 200 for r in prod_rows),
        "matched_server_logs": len(matched_records),
        "remote_delay_seconds": remote_delay,
    }
    (output_dir / "experiment_metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--reference", type=Path, default=DEFAULT_REF_PATH)
    parser.add_argument("--production", type=Path, default=DEFAULT_PROD_PATH)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--log", nargs="+", type=Path, default=[Path("logs/requests.jsonl")])
    parser.add_argument("--remote-delay", type=float, default=2.0)
    parser.add_argument("--timeout", type=float, default=180.0)
    args = parser.parse_args()

    meta = run_experiment(
        base_url=args.base_url,
        ref_path=args.reference,
        prod_path=args.production,
        output_dir=args.output_dir,
        log_paths=args.log,
        remote_delay=args.remote_delay,
        timeout=args.timeout,
    )
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    failures = (meta["reference_count"] - meta["reference_ok"]) + (
        meta["production_count"] - meta["production_ok"]
    )
    raise SystemExit(1 if failures else 0)


if __name__ == "__main__":
    main()
