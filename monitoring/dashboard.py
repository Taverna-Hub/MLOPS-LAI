"""Dashboard interativo em Streamlit para monitoramento estatístico do Agente SIC-LAI (AV2).

Apresenta:
- Estatísticas não paramétricas de latência (p50, p90, p95, p99, IQR, outliers e SLA);
- Boxplot e Gráfico de Violino interativos com explicação de bimodalidade/cauda pesada;
- Drift de entrada via Distância de Kolmogorov-Smirnov (KS) em `detalhamento_chars`;
- Drift de saída via Population Stability Index (PSI) em `nivel_risco` e variáveis complementares.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from monitoring.stats_av2 import (
    DEFAULT_RESULTS_DIR,
    DEFAULT_SLA_MS,
    analyze_experiment,
    compute_ks_test,
    nonparametric_latency_stats,
)

STATUS_LABELS = {
    "estavel": ("Estável", "success"),
    "alerta": ("Alerta moderado", "warning"),
    "drift_significativo": ("Drift significativo", "error"),
}


def load_results(results_dir: Path) -> tuple[list[dict], list[dict], dict]:
    ref_path = results_dir / "reference_results.json"
    prod_path = results_dir / "production_results.json"
    meta_path = results_dir / "experiment_metadata.json"

    ref_rows = json.loads(ref_path.read_text(encoding="utf-8"))
    prod_rows = json.loads(prod_path.read_text(encoding="utf-8"))
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    return ref_rows, prod_rows, meta


def render_status_banner(status_key: str, text: str) -> None:
    label, kind = STATUS_LABELS.get(status_key, (status_key, "info"))
    getattr(st, kind)(f"**{label}** — {text}")


def build_boxplot_figure(
    df: pd.DataFrame,
    latency_col: str,
    sla_ms: float,
    p95_val: float,
    log_scale: bool,
    group_by_source: bool,
) -> go.Figure:
    fig = go.Figure()
    if group_by_source:
        for source, grp in df.groupby("source_label"):
            fig.add_trace(
                go.Box(
                    y=grp[latency_col],
                    name=f"{source} (n={len(grp)})",
                    boxpoints="outliers",
                    jitter=0.25,
                    marker_size=5,
                )
            )
    else:
        fig.add_trace(
            go.Box(
                y=df[latency_col],
                name=f"POST /predict (n={len(df)})",
                boxpoints="outliers",
                jitter=0.25,
                marker_color="#2b6cb0",
                line_color="#1a365d",
            )
        )

    fig.add_hline(
        y=sla_ms,
        line_dash="dash",
        line_color="#dd6b20",
        annotation_text=f"SLA = {sla_ms:.0f} ms",
        annotation_position="top left",
    )
    fig.add_hline(
        y=p95_val,
        line_dash="dot",
        line_color="#c53030",
        annotation_text=f"p95 = {p95_val:.1f} ms",
        annotation_position="bottom right",
    )
    fig.update_layout(
        title="Boxplot da Latência — POST /predict",
        yaxis_title=f"{latency_col} (ms)",
        yaxis_type="log" if log_scale else "linear",
        height=440,
        margin=dict(l=40, r=20, t=50, b=40),
        showlegend=group_by_source,
    )
    return fig


def build_violin_figure(
    df: pd.DataFrame,
    latency_col: str,
    sla_ms: float,
    p90_val: float,
    p95_val: float,
    log_scale: bool,
    group_by_source: bool,
) -> go.Figure:
    fig = go.Figure()
    if group_by_source:
        for source, grp in df.groupby("source_label"):
            y_vals = (
                np.log10(np.maximum(grp[latency_col].to_numpy(dtype=float), 0.1))
                if log_scale
                else grp[latency_col]
            )
            fig.add_trace(
                go.Violin(
                    y=y_vals,
                    name=f"{source} (n={len(grp)})",
                    box_visible=True,
                    meanline_visible=True,
                    points="outliers",
                )
            )
    else:
        y_vals = (
            np.log10(np.maximum(df[latency_col].to_numpy(dtype=float), 0.1))
            if log_scale
            else df[latency_col]
        )
        fig.add_trace(
            go.Violin(
                y=y_vals,
                name=f"POST /predict (n={len(df)})",
                box_visible=True,
                meanline_visible=True,
                points="outliers",
                line_color="#234e52",
                fillcolor="rgba(49, 151, 149, 0.55)",
            )
        )

    def _tr(v: float) -> float:
        return float(np.log10(max(v, 0.1))) if log_scale else float(v)

    fig.add_hline(
        y=_tr(sla_ms),
        line_dash="dash",
        line_color="#dd6b20",
        annotation_text=f"SLA = {sla_ms:.0f} ms",
        annotation_position="top left",
    )
    fig.add_hline(
        y=_tr(p90_val),
        line_dash="dashdot",
        line_color="#805ad5",
        annotation_text=f"p90 = {p90_val:.1f} ms",
        annotation_position="bottom left",
    )
    fig.add_hline(
        y=_tr(p95_val),
        line_dash="dot",
        line_color="#c53030",
        annotation_text=f"p95 = {p95_val:.1f} ms",
        annotation_position="top right",
    )

    layout_kwargs = dict(
        title="Gráfico de Violino (Densidade Estimada)" + (" — em log10(ms)" if log_scale else ""),
        yaxis_title="log10(ms)" if log_scale else f"{latency_col} (ms)",
        height=440,
        margin=dict(l=40, r=20, t=50, b=40),
        showlegend=group_by_source,
    )
    if log_scale:
        layout_kwargs["yaxis"] = dict(
            tickvals=[0, 1, 2, 3, 4],
            ticktext=["1 ms", "10 ms", "100 ms", "1.000 ms", "10.000 ms"],
            title=f"{latency_col} (escala log10)",
        )
    fig.update_layout(**layout_kwargs)
    return fig


def build_ecdf_ks_figure(
    ref_vals: list[float], prod_vals: list[float], ks_res: dict, var_name: str
) -> go.Figure:
    ref_sorted = np.sort(np.asarray(ref_vals, dtype=float))
    prod_sorted = np.sort(np.asarray(prod_vals, dtype=float))
    y_ref = np.arange(1, len(ref_sorted) + 1) / len(ref_sorted)
    y_prod = np.arange(1, len(prod_sorted) + 1) / len(prod_sorted)

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=ref_sorted,
            y=y_ref,
            mode="lines",
            line_shape="hv",
            name=f"ECDF Referência (n={len(ref_sorted)})",
            line=dict(color="#2b6cb0", width=2.5),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=prod_sorted,
            y=y_prod,
            mode="lines",
            line_shape="hv",
            name=f"ECDF Produção (n={len(prod_sorted)})",
            line=dict(color="#dd6b20", width=2.5),
        )
    )
    x_ks = ks_res["max_diff_at"]
    fig.add_trace(
        go.Scatter(
            x=[x_ks, x_ks],
            y=[ks_res["ecdf_ref_at_max"], ks_res["ecdf_prod_at_max"]],
            mode="lines+markers",
            name=f"Distância KS (D = {ks_res['statistic']:.4f})",
            line=dict(color="#c53030", width=3, dash="dash"),
            marker=dict(size=8),
        )
    )
    fig.update_layout(
        title=f"Curvas ECDF & Distância KS — {var_name}",
        xaxis_title=var_name,
        yaxis_title="Probabilidade acumulada (ECDF)",
        height=420,
        margin=dict(l=40, r=20, t=50, b=40),
    )
    return fig


def build_histogram_figure(
    ref_vals: list[float], prod_vals: list[float], var_name: str
) -> go.Figure:
    fig = go.Figure()
    fig.add_trace(
        go.Histogram(
            x=ref_vals,
            name=f"Referência (n={len(ref_vals)})",
            opacity=0.65,
            marker_color="#2b6cb0",
            nbinsx=22,
        )
    )
    fig.add_trace(
        go.Histogram(
            x=prod_vals,
            name=f"Produção (n={len(prod_vals)})",
            opacity=0.60,
            marker_color="#dd6b20",
            nbinsx=22,
        )
    )
    fig.update_layout(
        barmode="overlay",
        title=f"Distribuição Comparativa — {var_name}",
        xaxis_title=var_name,
        yaxis_title="Frequência",
        height=420,
        margin=dict(l=40, r=20, t=50, b=40),
    )
    return fig


def build_psi_figures(psi_res: dict, var_name: str) -> tuple[go.Figure, go.Figure]:
    df_b = pd.DataFrame(psi_res["breakdown"])

    fig_dist = go.Figure()
    fig_dist.add_trace(
        go.Bar(
            x=df_b["category"],
            y=df_b["ref_pct"],
            name="Referência (%)",
            marker_color="#2b6cb0",
            text=[f"{v:.1f}%" for v in df_b["ref_pct"]],
            textposition="outside",
        )
    )
    fig_dist.add_trace(
        go.Bar(
            x=df_b["category"],
            y=df_b["prod_pct"],
            name="Produção (%)",
            marker_color="#dd6b20",
            text=[f"{v:.1f}%" for v in df_b["prod_pct"]],
            textposition="outside",
        )
    )
    fig_dist.update_layout(
        barmode="group",
        title=f"Proporções por Classe — {var_name}",
        xaxis_title=var_name,
        yaxis_title="Proporção (%)",
        height=420,
        margin=dict(l=40, r=20, t=50, b=40),
    )

    fig_contrib = go.Figure()
    fig_contrib.add_trace(
        go.Bar(
            y=df_b["category"],
            x=df_b["psi_contribution"],
            orientation="h",
            marker_color="#805ad5",
            text=[f"{v:.4f}" for v in df_b["psi_contribution"]],
            textposition="outside",
            name="Contribuição PSI",
        )
    )
    fig_contrib.add_vline(
        x=0.10, line_dash="dash", line_color="#d69e2e", annotation_text="Alerta (0,10)"
    )
    fig_contrib.add_vline(
        x=0.25, line_dash="dot", line_color="#c53030", annotation_text="Crítico (0,25)"
    )
    fig_contrib.update_layout(
        title=f"Contribuição ao PSI (Total = {psi_res['psi']:.4f})",
        xaxis_title="Contribuição individual",
        height=420,
        margin=dict(l=40, r=40, t=50, b=40),
    )
    return fig_dist, fig_contrib


def main() -> None:
    st.set_page_config(
        page_title="Agente SIC-LAI — Monitoramento AV2",
        page_icon="📊",
        layout="wide",
    )

    st.title("📊 Agente SIC-LAI — Monitoramento Estatístico & Drift (AV2)")
    st.caption(
        "Análise não paramétrica de latência (`POST /predict`), Boxplot & Violino, "
        "Kolmogorov-Smirnov (entrada) e Population Stability Index (saída)."
    )

    with st.sidebar:
        st.header("Configurações da Análise")
        results_dir_str = st.text_input(
            "Diretório dos resultados AV2",
            value=os.environ.get("AV2_RESULTS_DIR", str(DEFAULT_RESULTS_DIR)),
        )
        results_dir = Path(results_dir_str)

        sla_ms = st.number_input(
            "Meta de SLA no p95 (ms)",
            min_value=1.0,
            max_value=60000.0,
            value=float(DEFAULT_SLA_MS),
            step=50.0,
            help="Contratos de SLA frequentemente estabelecem um teto para o percentil 95 (ex.: 400 ms).",
        )

        latency_col = st.radio(
            "Métrica de tempo de resposta",
            options=["client_latency_ms", "http_latency_ms"],
            format_func=lambda c: (
                "Latência no cliente (client_latency_ms)"
                if c == "client_latency_ms"
                else "Latência ASGI no servidor (http_latency_ms)"
            ),
        )

        scale_mode = st.radio(
            "Escala dos gráficos de latência",
            options=["Logarítmica (recomendada)", "Linear", "Zoom local (< 50 ms)"],
        )
        group_by_source = st.checkbox(
            "Segmentar Boxplot/Violino por origem do resultado", value=False
        )

        st.divider()
        st.markdown("**Uploads opcionais (substituem o diretório acima)**")
        up_ref = st.file_uploader("reference_results.json", type=["json"])
        up_prod = st.file_uploader("production_results.json", type=["json"])

    if up_ref is not None and up_prod is not None:
        ref_rows = json.loads(up_ref.getvalue().decode("utf-8"))
        prod_rows = json.loads(up_prod.getvalue().decode("utf-8"))
        meta = {}
    else:
        if not (results_dir / "reference_results.json").exists():
            st.error(
                f"Arquivos de resultados não encontrados em `{results_dir}`. "
                "Execute `python -m monitoring.run_av2_experiment` primeiro."
            )
            return
        ref_rows, prod_rows, meta = load_results(results_dir)

    analysis = analyze_experiment(ref_rows, prod_rows, sla_threshold_ms=sla_ms)
    all_rows = ref_rows + prod_rows
    df_all = pd.DataFrame(all_rows)
    df_all["source_label"] = df_all.apply(
        lambda r: r.get("result_source") or r.get("expected_source") or "desconhecido", axis=1
    )

    # Caso http_latency_ms não esteja presente em um upload externo, volta para client_latency_ms
    if latency_col not in df_all.columns or df_all[latency_col].dropna().empty:
        st.warning(f"Campo `{latency_col}` indisponível nos dados; exibindo `client_latency_ms`.")
        latency_col = "client_latency_ms"

    lat_bucket = analysis["latency"][latency_col]
    lat_all = lat_bucket["all"]

    tab1, tab2, tab3, tab4 = st.tabs(
        [
            "⏱️ Latência, SLA, Boxplot & Violino",
            "📈 Drift de Entrada (KS)",
            "🎯 Drift de Saída (PSI)",
            "📚 Metodologia, Dados & Referências",
        ]
    )

    with tab1:
        st.subheader("1. Estatísticas Não Paramétricas de Latência — `POST /predict`")

        c1, c2, c3, c4, c5, c6 = st.columns(6)
        c1.metric(
            "Pedidos válidos",
            f"{analysis['counts']['http_200_total']}/{analysis['counts']['total']}",
        )
        c2.metric("Mediana (p50)", f"{lat_all['p50_median']:.2f} ms")
        c3.metric("p90", f"{lat_all['p90']:.2f} ms")
        c4.metric("p95", f"{lat_all['p95']:.2f} ms")
        c5.metric("p99", f"{lat_all['p99']:.2f} ms")
        c6.metric("Dentro do SLA", f"{lat_all['within_sla_pct']:.1f}%")

        if lat_all["sla_p95_pass"]:
            st.success(
                f"**SLA atendido:** `p95 = {lat_all['p95']:.2f} ms <= {sla_ms:.0f} ms` "
                f"({lat_all['within_sla_count']}/{lat_all['count']} requisições abaixo da meta)."
            )
        else:
            st.error(
                f"**SLA violado no p95:** `p95 = {lat_all['p95']:.2f} ms > {sla_ms:.0f} ms`. "
                f"Embora {lat_all['within_sla_pct']:.1f}% dos pedidos sejam atendidos abaixo de {sla_ms:.0f} ms, "
                "a parcela de chamadas ao modelo remoto no OpenRouter puxa a cauda superior acima do contrato."
            )

        df_plot = df_all.dropna(subset=[latency_col]).copy()
        if scale_mode == "Zoom local (< 50 ms)":
            df_plot = df_plot[df_plot[latency_col] < 50.0]
            log_scale = False
            plot_stats = nonparametric_latency_stats(
                df_plot[latency_col].tolist(), sla_threshold_ms=sla_ms
            )
            p90_line = plot_stats.get("p90", lat_all["p90"])
            p95_line = plot_stats.get("p95", lat_all["p95"])
        else:
            log_scale = scale_mode.startswith("Logarítmica")
            p90_line = lat_all["p90"]
            p95_line = lat_all["p95"]

        col_box, col_vio = st.columns(2)
        with col_box:
            st.plotly_chart(
                build_boxplot_figure(
                    df_plot, latency_col, sla_ms, p95_line, log_scale, group_by_source
                ),
                use_container_width=True,
            )
        with col_vio:
            st.plotly_chart(
                build_violin_figure(
                    df_plot, latency_col, sla_ms, p90_line, p95_line, log_scale, group_by_source
                ),
                use_container_width=True,
            )

        with st.expander("Interpretação do Boxplot e do Gráfico de Violino", expanded=True):
            st.markdown(
                f"""
- **Natureza bimodal / cauda pesada:** O endpoint `POST /predict` opera em arquitetura híbrida. A maior parte das requisições (regras específicas e abstenções) conclui em poucos milissegundos (`p50 = {lat_all["p50_median"]:.2f} ms`, `IQR = {lat_all["iqr"]:.2f} ms`), enquanto a fração enviada ao modelo remoto OpenRouter forma uma segunda moda na casa de segundos.
- **O que o Boxplot mostra:** A caixa compacta entre `Q1 = {lat_all["p25_q1"]:.2f} ms` e `Q3 = {lat_all["p75_q3"]:.2f} ms` e os **{lat_all["outliers_count"]} outliers de Tukey ({lat_all["outliers_pct"]:.1f}%)** acima do limite superior (`{lat_all["upper_fence"]:.2f} ms`). Como o boxplot resume apenas quartis e pontos extremos, ele não mostra a forma da densidade dentro da caixa nem na cauda.
- **O que o Gráfico de Violino acrescenta:** Ao combinar a caixa com a estimativa de densidade por kernel (KDE), o violino revela visualmente a **bimodalidade** — uma concentração muito densa próxima de ~1–5 ms e um segundo bojo (lóbulo) na região de milhares de milissegundos correspondente às chamadas remotas ao LLM.
- **Implicação prática de SLA:** Se o contrato exigir `p95 < {sla_ms:.0f} ms`, basta que mais de **5%** do tráfego vá ao provedor remoto para que o `p95` salte de poucos milissegundos para vários segundos. Em produção, recomenda-se separar SLAs por rota (síncrona local vs. inferência LLM assíncrona) ou adotar cache/timeout mais agressivo.
                """
            )

        st.markdown(
            "#### Tabela de Estatísticas Não Paramétricas (Geral, por Conjunto e por Origem)"
        )
        rows_table = []
        for label, st_dict in [
            ("Geral (Ref + Prod)", lat_bucket["all"]),
            ("Conjunto de Referência", lat_bucket["reference"]),
            ("Conjunto de Produção", lat_bucket["production"]),
            *[(f"Origem: {k}", v) for k, v in lat_bucket["by_source"].items()],
        ]:
            if st_dict.get("count", 0) == 0:
                continue
            rows_table.append(
                {
                    "Segmento": label,
                    "N": st_dict["count"],
                    "Mín (ms)": st_dict["min"],
                    "Q1 / p25": st_dict["p25_q1"],
                    "Mediana / p50": st_dict["p50_median"],
                    "Q3 / p75": st_dict["p75_q3"],
                    "IQR": st_dict["iqr"],
                    "p90": st_dict["p90"],
                    "p95": st_dict["p95"],
                    "p99": st_dict["p99"],
                    "Máx (ms)": st_dict["max"],
                    "Outliers": st_dict["outliers_count"],
                }
            )
        st.dataframe(pd.DataFrame(rows_table), use_container_width=True, hide_index=True)

    with tab2:
        st.subheader("2. Drift de Entrada — Teste de Kolmogorov-Smirnov (KS)")
        ks_primary = analysis["drift"]["primary_input"]["result"]
        st.markdown(
            "**Variável selecionada na Parte 1 (M11):** `detalhamento_chars` "
            "(inteiro não-negativo com amplitude superior a 100 $\\rightarrow$ tratada como contínua)."
        )

        render_status_banner(ks_primary["status"], ks_primary["interpretation"])

        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric("Estatística KS (D)", f"{ks_primary['statistic']:.4f}")
        k2.metric("p-valor", f"{ks_primary['p_value']:.2e}")
        k3.metric("Mediana Ref.", f"{ks_primary['ref_median']:.0f} chars")
        k4.metric("Mediana Prod.", f"{ks_primary['prod_median']:.0f} chars")
        k5.metric("Distância máx. em", f"{ks_primary['max_diff_at']:.0f} chars")

        ref_det = [r["detalhamento_chars"] for r in ref_rows]
        prod_det = [r["detalhamento_chars"] for r in prod_rows]

        col_h, col_e = st.columns(2)
        with col_h:
            st.plotly_chart(
                build_histogram_figure(ref_det, prod_det, "detalhamento_chars"),
                use_container_width=True,
            )
        with col_e:
            st.plotly_chart(
                build_ecdf_ks_figure(ref_det, prod_det, ks_primary, "detalhamento_chars"),
                use_container_width=True,
            )

        with st.expander("Outras variáveis contínuas monitoradas (KS complementar)"):
            sec_ks = analysis["drift"]["secondary_ks"]
            sec_var = st.selectbox("Inspecionar variável contínua", list(sec_ks.keys()))
            sec_res = sec_ks[sec_var]
            render_status_banner(sec_res["status"], sec_res["interpretation"])
            st.json(sec_res)
            rv = [r[sec_var] for r in ref_rows if r.get(sec_var) is not None]
            pv = [r[sec_var] for r in prod_rows if r.get(sec_var) is not None]
            if rv and pv:
                st.plotly_chart(
                    build_ecdf_ks_figure(rv, pv, compute_ks_test(rv, pv), sec_var),
                    use_container_width=True,
                )

    with tab3:
        st.subheader("3. Drift de Saída — Population Stability Index (PSI)")
        psi_primary = analysis["drift"]["primary_output"]["result"]
        st.markdown(
            "**Variável selecionada na Parte 1 (M16):** `nivel_risco` "
            "(categórica com 4 classes: `BAIXO`, `MEDIO`, `ALTO`, `INDETERMINADO`)."
        )

        render_status_banner(psi_primary["status"], psi_primary["interpretation"])

        p1, p2, p3, p4 = st.columns(4)
        p1.metric("PSI Total", f"{psi_primary['psi']:.4f}")
        p2.metric("Amostra Referência", psi_primary["n_ref"])
        p3.metric("Amostra Produção", psi_primary["n_prod"])
        p4.metric("Suavização ε aplicada", "Sim" if psi_primary["zero_smoothed"] else "Não")

        fig_dist, fig_contrib = build_psi_figures(psi_primary, "nivel_risco")
        col_d, col_c = st.columns(2)
        with col_d:
            st.plotly_chart(fig_dist, use_container_width=True)
        with col_c:
            st.plotly_chart(fig_contrib, use_container_width=True)

        st.markdown("#### Detalhamento do Cálculo por Categoria")
        df_psi = pd.DataFrame(psi_primary["breakdown"]).rename(
            columns={
                "category": "Classe",
                "ref_count": "Ref. (N)",
                "prod_count": "Prod. (N)",
                "ref_pct": "Ref. (%)",
                "prod_pct": "Prod. (%)",
                "diff_pp": "Δ (p.p.)",
                "psi_contribution": "Contribuição PSI",
            }
        )
        st.dataframe(df_psi, use_container_width=True, hide_index=True)

        with st.expander("Outras variáveis categóricas monitoradas (PSI complementar)"):
            sec_psi = analysis["drift"]["secondary_psi"]
            sec_cat = st.selectbox("Inspecionar variável categórica", list(sec_psi.keys()))
            res_cat = sec_psi[sec_cat]
            render_status_banner(res_cat["status"], res_cat["interpretation"])
            fd, fc = build_psi_figures(res_cat, sec_cat)
            sc1, sc2 = st.columns(2)
            sc1.plotly_chart(fd, use_container_width=True)
            sc2.plotly_chart(fc, use_container_width=True)

    with tab4:
        st.subheader("4. Metodologia, Evidências e Referências Bibliográficas")
        if meta:
            st.markdown("#### Metadados da Rodada Executada")
            st.json(meta)

        st.markdown("#### Fórmulas Utilizadas")
        st.latex(r"D_{KS} = \sup_{x} \left| F_{\text{ref}}(x) - F_{\text{prod}}(x) \right|")
        st.latex(r"\text{PSI} = \sum_{i=1}^{k} (P_i - Q_i) \cdot \ln\left(\frac{P_i}{Q_i}\right)")

        st.markdown("#### Referências Bibliográficas")
        st.markdown(
            """
1. **Massey, F. J. Jr. (1951).** *The Kolmogorov-Smirnov Test for Goodness of Fit.* Journal of the American Statistical Association, 46(253), 68–78.
2. **Siddiqi, N. (2006).** *Credit Risk Scorecards: Developing and Implementing Intelligent Credit Scoring.* Wiley (definição prática e limiares clássicos do Population Stability Index).
3. **Yurdakul, B. (2018).** *Statistical Properties of Population Stability Index.* Dissertação de Doutorado, Western Michigan University.
4. **Tukey, J. W. (1977).** *Exploratory Data Analysis.* Addison-Wesley (definição de quartis, IQR, bigodes e outliers de Boxplot).
5. **Hintze, J. L., & Nelson, R. D. (1998).** *Violin Plots: A Box Plot-Density Trace Synergism.* The American Statistician, 52(2), 181–184.
6. **Beyer, B., Jones, C., Petoff, J., & Murphy, N. R. (2016).** *Site Reliability Engineering: How Google Runs Production Systems.* O'Reilly Media (SLIs, SLOs, SLAs e monitoramento por percentis de cauda p95/p99).
7. **SciPy Developers.** *`scipy.stats.ks_2samp` — Two-sample Kolmogorov-Smirnov test documentation.* https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.ks_2samp.html
            """
        )

        st.markdown("#### Amostra dos Dados Coletados")
        dataset_filter = st.multiselect(
            "Filtrar conjunto",
            options=["reference", "production"],
            default=["reference", "production"],
        )
        cols_show = [
            c
            for c in [
                "dataset",
                "case",
                "status_code",
                "source_label",
                "orgao_destinatario",
                "detalhamento_chars",
                "nivel_risco",
                "score_risco",
                "client_latency_ms",
                "http_latency_ms",
                "remote_latency_ms",
            ]
            if c in df_all.columns
        ]
        st.dataframe(
            df_all[df_all["dataset"].isin(dataset_filter)][cols_show],
            use_container_width=True,
            hide_index=True,
        )


if __name__ == "__main__":
    main()
