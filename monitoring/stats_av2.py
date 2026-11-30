"""Cálculos estatísticos da AV2: percentis não paramétricos, KS, PSI e gráficos.

Implementa:
- Estatísticas não paramétricas de tempo de resposta (p50, p90, p95, p99, IQR, Tukey outliers e SLA);
- Teste de Kolmogorov-Smirnov (KS) de duas amostras para variáveis contínuas (range > 100);
- Population Stability Index (PSI) para variáveis categóricas / discretas (range <= 100);
- Exportação de gráficos estáticos (Boxplot, Gráfico de Violino, Percentis/SLA, ECDF-KS e PSI).
"""

import argparse
import json
import math
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
from scipy.stats import ks_2samp

from monitoring.report import percentile

DEFAULT_RESULTS_DIR = Path("monitoring/av2_results")
DEFAULT_CHARTS_DIR = Path("docs/images/av2")
DEFAULT_SLA_MS = 400.0
RISK_LEVEL_ORDER = ("BAIXO", "MEDIO", "ALTO", "INDETERMINADO")
PSI_EPSILON = 1e-6


def _finite_numbers(rows: list[dict], field: str) -> list[float]:
    return [
        float(r[field])
        for r in rows
        if isinstance(r.get(field), (int, float))
        and not isinstance(r.get(field), bool)
        and math.isfinite(r[field])
    ]


def nonparametric_latency_stats(
    values: list[float],
    *,
    sla_threshold_ms: float = DEFAULT_SLA_MS,
) -> dict[str, Any]:
    """Calcula estatísticas não paramétricas de latência com foco em p90, p95, p99 e SLA."""
    clean = sorted(float(v) for v in values if math.isfinite(v))
    if not clean:
        return {"count": 0}

    q1 = percentile(clean, 0.25)
    median = percentile(clean, 0.50)
    q3 = percentile(clean, 0.75)
    p10 = percentile(clean, 0.10)
    p90 = percentile(clean, 0.90)
    p95 = percentile(clean, 0.95)
    p99 = percentile(clean, 0.99)
    iqr = q3 - q1
    lower_fence = q1 - 1.5 * iqr
    upper_fence = q3 + 1.5 * iqr
    inside = [v for v in clean if lower_fence <= v <= upper_fence]
    outliers = [v for v in clean if v < lower_fence or v > upper_fence]
    within_sla = sum(v <= sla_threshold_ms for v in clean)

    return {
        "count": len(clean),
        "mean": round(sum(clean) / len(clean), 3),
        "min": round(clean[0], 3),
        "p10": round(p10, 3),
        "p25_q1": round(q1, 3),
        "p50_median": round(median, 3),
        "p75_q3": round(q3, 3),
        "p90": round(p90, 3),
        "p95": round(p95, 3),
        "p99": round(p99, 3),
        "max": round(clean[-1], 3),
        "iqr": round(iqr, 3),
        "lower_fence": round(lower_fence, 3),
        "upper_fence": round(upper_fence, 3),
        "lower_whisker": round(min(inside), 3) if inside else round(clean[0], 3),
        "upper_whisker": round(max(inside), 3) if inside else round(clean[-1], 3),
        "outliers_count": len(outliers),
        "outliers_pct": round(100.0 * len(outliers) / len(clean), 2),
        "outliers_min": round(min(outliers), 3) if outliers else None,
        "outliers_max": round(max(outliers), 3) if outliers else None,
        "sla_threshold_ms": sla_threshold_ms,
        "sla_p95_pass": bool(p95 <= sla_threshold_ms),
        "within_sla_count": within_sla,
        "within_sla_pct": round(100.0 * within_sla / len(clean), 2),
    }


def compute_ks_test(ref_values: list[float], prod_values: list[float]) -> dict[str, Any]:
    """Computa a Distância de Kolmogorov-Smirnov (KS) de duas amostras e o ponto de distância máxima."""
    ref = np.sort(np.asarray([float(v) for v in ref_values if math.isfinite(v)], dtype=float))
    prod = np.sort(np.asarray([float(v) for v in prod_values if math.isfinite(v)], dtype=float))
    if len(ref) == 0 or len(prod) == 0:
        raise ValueError(
            "Ambos os conjuntos devem conter ao menos uma observação finita para o KS."
        )

    result = ks_2samp(ref, prod, alternative="two-sided")
    stat = float(result.statistic)
    p_value = float(result.pvalue)

    grid = np.unique(np.concatenate([ref, prod]))
    ecdf_ref = np.searchsorted(ref, grid, side="right") / len(ref)
    ecdf_prod = np.searchsorted(prod, grid, side="right") / len(prod)
    diffs = np.abs(ecdf_ref - ecdf_prod)
    idx_max = int(np.argmax(diffs))

    if p_value >= 0.05 or stat < 0.10:
        status = "estavel"
        interpretation = "Não há evidência estatística relevante de mudança distribucional entre referência e produção."
    elif stat < 0.25:
        status = "alerta"
        interpretation = (
            "Mudança distribucional moderada e estatisticamente significativa (p < 0,05); "
            "recomenda-se acompanhar a evolução da variável."
        )
    else:
        status = "drift_significativo"
        interpretation = (
            "Drift significativo confirmado (D >= 0,25 e p < 0,05): a distribuição em produção "
            "afastou-se substancialmente do conjunto de referência."
        )

    return {
        "metric": "KS",
        "statistic": round(stat, 6),
        "p_value": p_value,
        "n_ref": int(len(ref)),
        "n_prod": int(len(prod)),
        "ref_min": round(float(ref[0]), 3),
        "ref_median": round(float(np.median(ref)), 3),
        "ref_mean": round(float(np.mean(ref)), 3),
        "ref_p95": round(float(np.percentile(ref, 95)), 3),
        "ref_max": round(float(ref[-1]), 3),
        "prod_min": round(float(prod[0]), 3),
        "prod_median": round(float(np.median(prod)), 3),
        "prod_mean": round(float(np.mean(prod)), 3),
        "prod_p95": round(float(np.percentile(prod, 95)), 3),
        "prod_max": round(float(prod[-1]), 3),
        "max_diff_at": round(float(grid[idx_max]), 3),
        "ecdf_ref_at_max": round(float(ecdf_ref[idx_max]), 4),
        "ecdf_prod_at_max": round(float(ecdf_prod[idx_max]), 4),
        "status": status,
        "interpretation": interpretation,
    }


def compute_psi(
    ref_values: list[Any],
    prod_values: list[Any],
    *,
    categories: tuple[str, ...] | list[str] | None = None,
    eps: float = PSI_EPSILON,
) -> dict[str, Any]:
    """Computa o Population Stability Index (PSI) para variáveis categóricas/discretas."""
    ref_clean = [str(v) for v in ref_values if v is not None]
    prod_clean = [str(v) for v in prod_values if v is not None]
    if not ref_clean or not prod_clean:
        raise ValueError(
            "Ambos os conjuntos devem conter ao menos uma observação válida para o PSI."
        )

    ref_counts = Counter(ref_clean)
    prod_counts = Counter(prod_clean)

    observed = sorted(set(ref_counts) | set(prod_counts))
    if categories is not None:
        ordered = list(categories) + [c for c in observed if c not in categories]
    else:
        ordered = observed

    n_ref = len(ref_clean)
    n_prod = len(prod_clean)
    total_psi = 0.0
    zero_smoothed = False
    breakdown = []

    for cat in ordered:
        c_ref = ref_counts.get(cat, 0)
        c_prod = prod_counts.get(cat, 0)
        q_raw = c_ref / n_ref
        p_raw = c_prod / n_prod
        q = max(q_raw, eps)
        p = max(p_raw, eps)
        if q_raw == 0.0 or p_raw == 0.0:
            zero_smoothed = True
        contrib = (p - q) * math.log(p / q)
        total_psi += contrib
        breakdown.append(
            {
                "category": cat,
                "ref_count": c_ref,
                "prod_count": c_prod,
                "ref_pct": round(100.0 * q_raw, 2),
                "prod_pct": round(100.0 * p_raw, 2),
                "diff_pp": round(100.0 * (p_raw - q_raw), 2),
                "psi_contribution": round(contrib, 6),
            }
        )

    if total_psi < 0.10:
        status = "estavel"
        interpretation = "PSI < 0,10: população estável, sem mudança relevante de distribuição."
    elif total_psi < 0.25:
        status = "alerta"
        interpretation = "0,10 <= PSI < 0,25: mudança populacional moderada; recomenda-se investigação preventiva."
    else:
        status = "drift_significativo"
        interpretation = (
            "PSI >= 0,25: drift populacional significativo; o perfil de saídas em produção "
            "diverge substancialmente da referência."
        )

    return {
        "metric": "PSI",
        "psi": round(total_psi, 6),
        "n_ref": n_ref,
        "n_prod": n_prod,
        "eps": eps,
        "zero_smoothed": zero_smoothed,
        "status": status,
        "interpretation": interpretation,
        "breakdown": breakdown,
    }


def _segment_latency(rows: list[dict], field: str, sla_threshold_ms: float) -> dict[str, dict]:
    sources = sorted(
        {r.get("result_source") or r.get("expected_source") or "desconhecido" for r in rows}
    )
    segmented: dict[str, dict] = {}
    for src in sources:
        vals = _finite_numbers(
            [
                r
                for r in rows
                if (r.get("result_source") or r.get("expected_source") or "desconhecido") == src
            ],
            field,
        )
        if vals:
            segmented[src] = nonparametric_latency_stats(vals, sla_threshold_ms=sla_threshold_ms)
    return segmented


def analyze_experiment(
    ref_rows: list[dict],
    prod_rows: list[dict],
    *,
    sla_threshold_ms: float = DEFAULT_SLA_MS,
) -> dict[str, Any]:
    """Executa toda a bateria estatística da AV2 sobre os conjuntos de referência e produção."""
    all_rows = ref_rows + prod_rows

    client_all = _finite_numbers(all_rows, "client_latency_ms")
    client_ref = _finite_numbers(ref_rows, "client_latency_ms")
    client_prod = _finite_numbers(prod_rows, "client_latency_ms")

    server_all = _finite_numbers(all_rows, "http_latency_ms")
    server_ref = _finite_numbers(ref_rows, "http_latency_ms")
    server_prod = _finite_numbers(prod_rows, "http_latency_ms")

    primary_input_ks = compute_ks_test(
        _finite_numbers(ref_rows, "detalhamento_chars"),
        _finite_numbers(prod_rows, "detalhamento_chars"),
    )
    primary_output_psi = compute_psi(
        [r.get("nivel_risco") for r in ref_rows],
        [r.get("nivel_risco") for r in prod_rows],
        categories=RISK_LEVEL_ORDER,
    )

    secondary_ks = {
        "resumo_chars": compute_ks_test(
            _finite_numbers(ref_rows, "resumo_chars"),
            _finite_numbers(prod_rows, "resumo_chars"),
        ),
        "client_latency_ms": compute_ks_test(client_ref, client_prod),
    }
    if _finite_numbers(ref_rows, "request_bytes") and _finite_numbers(prod_rows, "request_bytes"):
        secondary_ks["request_bytes"] = compute_ks_test(
            _finite_numbers(ref_rows, "request_bytes"),
            _finite_numbers(prod_rows, "request_bytes"),
        )

    secondary_psi = {
        "orgao_destinatario": compute_psi(
            [r.get("orgao_destinatario") for r in ref_rows],
            [r.get("orgao_destinatario") for r in prod_rows],
        ),
        "origem_solicitacao": compute_psi(
            [r.get("origem_solicitacao") for r in ref_rows],
            [r.get("origem_solicitacao") for r in prod_rows],
        ),
        "forma_resposta": compute_psi(
            [r.get("forma_resposta") for r in ref_rows],
            [r.get("forma_resposta") for r in prod_rows],
        ),
        "result_source": compute_psi(
            [r.get("result_source") or r.get("expected_source") for r in ref_rows],
            [r.get("result_source") or r.get("expected_source") for r in prod_rows],
        ),
        "score_risco_categorico": compute_psi(
            [
                f"{r['score_risco']:.2f}"
                for r in ref_rows
                if isinstance(r.get("score_risco"), (int, float))
            ],
            [
                f"{r['score_risco']:.2f}"
                for r in prod_rows
                if isinstance(r.get("score_risco"), (int, float))
            ],
        ),
    }

    return {
        "counts": {
            "total": len(all_rows),
            "reference": len(ref_rows),
            "production": len(prod_rows),
            "http_200_total": sum(r.get("status_code") == 200 for r in all_rows),
            "reference_sources": dict(
                Counter(r.get("result_source") or r.get("expected_source") for r in ref_rows)
            ),
            "production_sources": dict(
                Counter(r.get("result_source") or r.get("expected_source") for r in prod_rows)
            ),
        },
        "latency": {
            "client_latency_ms": {
                "all": nonparametric_latency_stats(client_all, sla_threshold_ms=sla_threshold_ms),
                "reference": nonparametric_latency_stats(
                    client_ref, sla_threshold_ms=sla_threshold_ms
                ),
                "production": nonparametric_latency_stats(
                    client_prod, sla_threshold_ms=sla_threshold_ms
                ),
                "by_source": _segment_latency(all_rows, "client_latency_ms", sla_threshold_ms),
            },
            "http_latency_ms": {
                "all": nonparametric_latency_stats(server_all, sla_threshold_ms=sla_threshold_ms)
                if server_all
                else {"count": 0},
                "reference": nonparametric_latency_stats(
                    server_ref, sla_threshold_ms=sla_threshold_ms
                )
                if server_ref
                else {"count": 0},
                "production": nonparametric_latency_stats(
                    server_prod, sla_threshold_ms=sla_threshold_ms
                )
                if server_prod
                else {"count": 0},
                "by_source": _segment_latency(all_rows, "http_latency_ms", sla_threshold_ms)
                if server_all
                else {},
            },
        },
        "drift": {
            "primary_input": {
                "variable": "detalhamento_chars",
                "type": "continua (inteiro não-negativo, range > 100)",
                "result": primary_input_ks,
            },
            "primary_output": {
                "variable": "nivel_risco",
                "type": "categórica (4 classes)",
                "result": primary_output_psi,
            },
            "secondary_ks": secondary_ks,
            "secondary_psi": secondary_psi,
        },
    }


def export_charts(
    ref_rows: list[dict],
    prod_rows: list[dict],
    analysis: dict[str, Any],
    charts_dir: Path = DEFAULT_CHARTS_DIR,
) -> list[Path]:
    """Gera gráficos estáticos PNG para o relatório Markdown da AV2."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    charts_dir.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update(
        {
            "figure.facecolor": "white",
            "axes.facecolor": "#fafafa",
            "axes.edgecolor": "#cccccc",
            "axes.grid": True,
            "grid.alpha": 0.35,
            "font.size": 10,
        }
    )

    all_rows = ref_rows + prod_rows
    lat_all = _finite_numbers(all_rows, "client_latency_ms")
    lat_stats = analysis["latency"]["client_latency_ms"]["all"]
    sla_ms = lat_stats["sla_threshold_ms"]

    created: list[Path] = []

    # 1. Boxplot e Gráfico de Violino (Extra +25 pts) — visão geral (escala log) e por origem
    fig, axes = plt.subplots(1, 2, figsize=(13, 5.4), dpi=160)

    # Painel esquerdo: Boxplot horizontal/vertical em escala log10 para enxergar corpo + cauda
    bp = axes[0].boxplot(
        [lat_all],
        positions=[1],
        widths=0.42,
        patch_artist=True,
        showfliers=True,
        boxprops={"facecolor": "#2b6cb0", "alpha": 0.72, "edgecolor": "#1a365d"},
        medianprops={"color": "#f6ad55", "linewidth": 2.2},
        whiskerprops={"color": "#1a365d", "linewidth": 1.4},
        capprops={"color": "#1a365d", "linewidth": 1.4},
        flierprops={
            "marker": "o",
            "markerfacecolor": "#e53e3e",
            "markeredgecolor": "#9b2c2c",
            "markersize": 5,
            "alpha": 0.7,
        },
    )
    _ = bp
    axes[0].set_yscale("log")
    axes[0].axhline(
        sla_ms, color="#dd6b20", linestyle="--", linewidth=1.6, label=f"SLA = {sla_ms:.0f} ms"
    )
    axes[0].axhline(
        lat_stats["p95"],
        color="#c53030",
        linestyle=":",
        linewidth=1.6,
        label=f"p95 = {lat_stats['p95']:.1f} ms",
    )
    axes[0].set_xticks([1])
    axes[0].set_xticklabels([f"POST /predict (n={len(lat_all)})"])
    axes[0].set_ylabel("Tempo de resposta no cliente (ms, escala log)")
    axes[0].set_title("Boxplot da Latência — POST /predict")
    axes[0].legend(loc="upper left", fontsize=8.5)

    # Painel direito: Gráfico de Violino em escala log10 (transforma log10 para KDE fiel à cauda)
    log_vals = np.log10(np.maximum(np.asarray(lat_all), 0.1))
    vp = axes[1].violinplot(
        [log_vals], positions=[1], widths=0.65, showmeans=False, showmedians=True, showextrema=True
    )
    for body in vp["bodies"]:
        body.set_facecolor("#319795")
        body.set_edgecolor("#234e52")
        body.set_alpha(0.68)
    for key in ("cmedians", "cmins", "cmaxes", "cbars"):
        if key in vp:
            vp[key].set_color("#1d4044")
            vp[key].set_linewidth(1.5)

    axes[1].axhline(
        math.log10(sla_ms),
        color="#dd6b20",
        linestyle="--",
        linewidth=1.6,
        label=f"SLA = {sla_ms:.0f} ms",
    )
    axes[1].axhline(
        math.log10(max(lat_stats["p90"], 0.1)),
        color="#805ad5",
        linestyle="-.",
        linewidth=1.4,
        label=f"p90 = {lat_stats['p90']:.1f} ms",
    )
    axes[1].axhline(
        math.log10(max(lat_stats["p95"], 0.1)),
        color="#c53030",
        linestyle=":",
        linewidth=1.6,
        label=f"p95 = {lat_stats['p95']:.1f} ms",
    )
    tick_powers = [0, 1, 2, 3, 4]
    axes[1].set_yticks(tick_powers)
    axes[1].set_yticklabels([f"{10**p:g}" for p in tick_powers])
    axes[1].set_xticks([1])
    axes[1].set_xticklabels([f"POST /predict (n={len(lat_all)})"])
    axes[1].set_ylabel("Tempo de resposta no cliente (ms, escala log)")
    axes[1].set_title("Gráfico de Violino (Densidade Bimodal em Log10)")
    axes[1].legend(loc="upper left", fontsize=8.5)

    fig.suptitle(
        "Análise Não Paramétrica da Latência — Boxplot vs. Violino", fontsize=12, fontweight="bold"
    )
    fig.tight_layout()
    p1 = charts_dir / "latencia_boxplot_violino.png"
    fig.savefig(p1)
    plt.close(fig)
    created.append(p1)

    # 2. Percentis de latência (p25, p50, p75, p90, p95, p99) e comparação por origem
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.8), dpi=160)
    pct_labels = ["p25", "p50", "p75", "p90", "p95", "p99"]
    pct_vals = [
        lat_stats["p25_q1"],
        lat_stats["p50_median"],
        lat_stats["p75_q3"],
        lat_stats["p90"],
        lat_stats["p95"],
        lat_stats["p99"],
    ]
    colors = ["#4299e1", "#3182ce", "#2b6cb0", "#805ad5", "#e53e3e", "#9b2c2c"]
    bars = axes[0].bar(pct_labels, pct_vals, color=colors, edgecolor="#1a202c", alpha=0.88)
    axes[0].set_yscale("log")
    axes[0].axhline(
        sla_ms, color="#dd6b20", linestyle="--", linewidth=1.6, label=f"SLA = {sla_ms:.0f} ms"
    )
    for bar, val in zip(bars, pct_vals):
        axes[0].text(
            bar.get_x() + bar.get_width() / 2,
            val * 1.18,
            f"{val:.1f}",
            ha="center",
            va="bottom",
            fontsize=8.5,
            fontweight="bold",
        )
    axes[0].set_ylabel("Latência no cliente (ms, escala log)")
    axes[0].set_title("Percentis Não Paramétricos — POST /predict")
    axes[0].legend(loc="upper left", fontsize=8.5)

    by_source = analysis["latency"]["client_latency_ms"]["by_source"]
    src_names = list(by_source.keys())
    src_p50 = [by_source[s]["p50_median"] for s in src_names]
    src_p95 = [by_source[s]["p95"] for s in src_names]
    x = np.arange(len(src_names))
    w = 0.35
    axes[1].bar(x - w / 2, src_p50, w, label="p50 (mediana)", color="#319795", edgecolor="#1d4044")
    axes[1].bar(x + w / 2, src_p95, w, label="p95", color="#dd6b20", edgecolor="#7b341e")
    axes[1].set_yscale("log")
    axes[1].axhline(
        sla_ms, color="#c53030", linestyle="--", linewidth=1.4, label=f"SLA = {sla_ms:.0f} ms"
    )
    axes[1].set_xticks(x)
    axes[1].set_xticklabels(src_names)
    axes[1].set_ylabel("Latência no cliente (ms, escala log)")
    axes[1].set_title("Latência por Origem do Resultado (p50 vs. p95)")
    axes[1].legend(loc="upper left", fontsize=8.5)

    fig.tight_layout()
    p2 = charts_dir / "latencia_percentis_sla.png"
    fig.savefig(p2)
    plt.close(fig)
    created.append(p2)

    # 3. Drift de Entrada — KS em detalhamento_chars (Histograma + ECDF)
    ref_det = np.sort(np.asarray(_finite_numbers(ref_rows, "detalhamento_chars"), dtype=float))
    prod_det = np.sort(np.asarray(_finite_numbers(prod_rows, "detalhamento_chars"), dtype=float))
    ks_res = analysis["drift"]["primary_input"]["result"]

    fig, axes = plt.subplots(1, 2, figsize=(13, 4.8), dpi=160)
    bins = np.linspace(0, max(float(ref_det.max()), float(prod_det.max())) * 1.05, 22)
    axes[0].hist(
        ref_det,
        bins=bins,
        alpha=0.60,
        label=f"Referência (n={len(ref_det)})",
        color="#2b6cb0",
        edgecolor="white",
    )
    axes[0].hist(
        prod_det,
        bins=bins,
        alpha=0.55,
        label=f"Produção (n={len(prod_det)})",
        color="#dd6b20",
        edgecolor="white",
    )
    axes[0].axvline(
        ks_res["ref_median"],
        color="#1a365d",
        linestyle="--",
        linewidth=1.4,
        label=f"Mediana Ref = {ks_res['ref_median']:.0f}",
    )
    axes[0].axvline(
        ks_res["prod_median"],
        color="#9c4221",
        linestyle=":",
        linewidth=1.6,
        label=f"Mediana Prod = {ks_res['prod_median']:.0f}",
    )
    axes[0].set_xlabel("detalhamento_chars (caracteres)")
    axes[0].set_ylabel("Frequência")
    axes[0].set_title("Distribuição de Entrada — detalhamento_chars")
    axes[0].legend(fontsize=8.5)

    y_ref = np.arange(1, len(ref_det) + 1) / len(ref_det)
    y_prod = np.arange(1, len(prod_det) + 1) / len(prod_det)
    axes[1].step(
        ref_det, y_ref, where="post", label="ECDF Referência", color="#2b6cb0", linewidth=2.0
    )
    axes[1].step(
        prod_det, y_prod, where="post", label="ECDF Produção", color="#dd6b20", linewidth=2.0
    )
    x_ks = ks_res["max_diff_at"]
    y1, y2 = ks_res["ecdf_ref_at_max"], ks_res["ecdf_prod_at_max"]
    axes[1].vlines(
        x_ks,
        min(y1, y2),
        max(y1, y2),
        colors="#c53030",
        linestyles="--",
        linewidth=2.2,
        label=f"KS D = {ks_res['statistic']:.4f}",
    )
    axes[1].scatter([x_ks, x_ks], [y1, y2], color="#c53030", zorder=5, s=30)
    axes[1].set_xlabel("detalhamento_chars (caracteres)")
    axes[1].set_ylabel("Probabilidade acumulada (ECDF)")
    axes[1].set_title(
        f"Kolmogorov-Smirnov: D = {ks_res['statistic']:.4f} (p = {ks_res['p_value']:.2e})"
    )
    axes[1].legend(loc="lower right", fontsize=8.5)

    fig.tight_layout()
    p3 = charts_dir / "drift_ks_detalhamento_chars.png"
    fig.savefig(p3)
    plt.close(fig)
    created.append(p3)

    # 4. Drift de Saída — PSI em nivel_risco
    psi_res = analysis["drift"]["primary_output"]["result"]
    cats = [b["category"] for b in psi_res["breakdown"]]
    ref_pcts = [b["ref_pct"] for b in psi_res["breakdown"]]
    prod_pcts = [b["prod_pct"] for b in psi_res["breakdown"]]
    contribs = [b["psi_contribution"] for b in psi_res["breakdown"]]

    fig, axes = plt.subplots(1, 2, figsize=(13, 4.8), dpi=160)
    x = np.arange(len(cats))
    w = 0.36
    b_ref = axes[0].bar(
        x - w / 2, ref_pcts, w, label="Referência (%)", color="#2b6cb0", edgecolor="#1a365d"
    )
    b_prod = axes[0].bar(
        x + w / 2, prod_pcts, w, label="Produção (%)", color="#dd6b20", edgecolor="#7b341e"
    )
    for bar in list(b_ref) + list(b_prod):
        h = bar.get_height()
        axes[0].text(
            bar.get_x() + bar.get_width() / 2,
            h + 0.8,
            f"{h:.1f}%",
            ha="center",
            va="bottom",
            fontsize=8,
        )
    axes[0].set_xticks(x)
    axes[0].set_xticklabels(cats)
    axes[0].set_ylabel("Proporção (%)")
    axes[0].set_ylim(0, max(ref_pcts + prod_pcts) * 1.18)
    axes[0].set_title("Distribuição de Saída — nivel_risco")
    axes[0].legend(fontsize=8.5)

    axes[1].barh(cats, contribs, color="#805ad5", edgecolor="#44337a", alpha=0.85)
    for idx_c, val in enumerate(contribs):
        axes[1].text(val + 0.004, idx_c, f"{val:.4f}", va="center", fontsize=8.5, fontweight="bold")
    axes[1].axvline(
        0.10, color="#d69e2e", linestyle="--", linewidth=1.4, label="Limiar alerta (0,10)"
    )
    axes[1].axvline(
        0.25, color="#c53030", linestyle=":", linewidth=1.6, label="Limiar crítico (0,25)"
    )
    axes[1].set_xlabel("Contribuição individual ao PSI")
    axes[1].set_xlim(0, max(max(contribs) * 1.3, 0.28))
    axes[1].set_title(f"Population Stability Index — PSI Total = {psi_res['psi']:.4f}")
    axes[1].legend(loc="lower right", fontsize=8.5)

    fig.tight_layout()
    p4 = charts_dir / "drift_psi_nivel_risco.png"
    fig.savefig(p4)
    plt.close(fig)
    created.append(p4)

    return created


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS_DIR)
    parser.add_argument("--charts-dir", type=Path, default=DEFAULT_CHARTS_DIR)
    parser.add_argument("--sla-ms", type=float, default=DEFAULT_SLA_MS)
    parser.add_argument("--no-charts", action="store_true")
    args = parser.parse_args()

    ref_rows = json.loads((args.results_dir / "reference_results.json").read_text(encoding="utf-8"))
    prod_rows = json.loads(
        (args.results_dir / "production_results.json").read_text(encoding="utf-8")
    )

    analysis = analyze_experiment(ref_rows, prod_rows, sla_threshold_ms=args.sla_ms)
    out_json = args.results_dir / "av2_analysis.json"
    out_json.write_text(json.dumps(analysis, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if not args.no_charts:
        charts = export_charts(ref_rows, prod_rows, analysis, args.charts_dir)
        print("Gráficos exportados:", ", ".join(str(c) for c in charts))

    print(json.dumps(analysis, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
