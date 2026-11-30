# Relatório de Monitoramento Estatístico e Drift — AV2 (Agente SIC-LAI)

Este documento apresenta os resultados e o manual de uso da atividade completa da **AV2** (incluindo os dois entregáveis extras: **Dashboard interativo em Streamlit** e análise com **Boxplot e Gráfico de Violino**) para o microserviço **Agente SIC-LAI**, que realiza triagem preditiva de risco de atraso em Pedidos de Acesso à Informação (PAI) no momento do protocolo (`t0`).

---

## 1. Resumo Executivo

- **Endpoint avaliado:** `POST /predict` (API FastAPI servida em `http://localhost:8000`, com logging em `logs/requests.jsonl` e métricas Prometheus em `GET /metrics`).
- **Volume coletado em execução real:** **240 requisições válidas** (120 no conjunto de **Referência** + 120 no conjunto de **Produção**), com **100% de respostas HTTP 200** e **240/240 eventos correlacionados** via `X-Request-ID` no log do servidor.
- **Execução real da arquitetura híbrida:** das 240 requisições, **196** foram resolvidas por heurísticas locais (`81,7%`), **20** por abstenção (`8,3%`) e **24** por inferência remota real no OpenRouter (`nvidia/nemotron-3.5-super-vl:free`, `10,0%`, com **0 fallbacks** e **100% de conformidade de JSON Schema**).
- **Latência (`POST /predict`, medição ponta a ponta no cliente):**
  - `p50` (mediana) = **1,58 ms** | `p90` = **684,99 ms** | **`p95` = 12.742,93 ms** | `p99` = **17.117,81 ms**.
  - Um contrato de SLA de **`p95 < 400 ms`** é **violado no agregado**, apesar de **90,0% (216/240)** das requisições terminarem abaixo de 6 ms, devido à cauda pesada gerada pelas chamadas ao LLM remoto.
- **Drift de entrada (`detalhamento_chars`, contínua $\rightarrow$ KS):** **`D = 0,8667`** ($p = 7,64 \times 10^{-47}$) — **drift significativo** confirmado.
- **Drift de saída (`nivel_risco`, categórica $\rightarrow$ PSI):** **`PSI = 0,8300`** (`>= 0,25`, sem necessidade de suavização de zeros) — **drift significativo** confirmado, com aumento expressivo de alertas `ALTO` (+30,83 p.p.) e abstenções `INDETERMINADO` (+10,00 p.p.).

---

## 2. Passo 1 — Estatísticas Não Paramétricas de Latência e SLA

### 2.1 Coleta e método de cálculo

Foram submetidas **240 requisições válidas** sequencialmente ao endpoint `POST /predict` através do script [`monitoring/run_av2_experiment.py`](../monitoring/run_av2_experiment.py), registrando tanto a latência ponta a ponta no cliente (`client_latency_ms`) quanto a latência ASGI medida pelo servidor (`http_latency_ms` no JSONL). Os percentis foram computados com interpolação linear inclusiva (equivalente a `PERCENTILE.INC` do Excel e ao padrão linear do NumPy), garantindo consistência com a Parte 1.

### 2.2 Resultados dos percentis não paramétricos

| Segmento (`POST /predict`) | N | Mín (ms) | Q1 / p25 | Mediana / p50 | Q3 / p75 | IQR | **p90** | **p95** | **p99** | Máx (ms) | Outliers Tukey |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Geral — Cliente (`client_latency_ms`)** | **240** | 0,60 | 0,93 | **1,58** | 2,66 | 1,74 | **684,99** | **12.742,93** | **17.117,81** | 28.329,24 | 25 (10,4%) |
| **Geral — Servidor (`http_latency_ms`)** | **240** | 0,17 | 0,28 | **0,47** | 0,82 | 0,54 | **681,94** | **12.741,65** | **17.116,09** | 28.328,44 | 25 (10,4%) |
| Conjunto de Referência (cliente) | 120 | 0,60 | 0,76 | 1,62 | 2,51 | 1,75 | 684,99 | 12.426,95 | 22.420,37 | 28.329,24 | 13 (10,8%) |
| Conjunto de Produção (cliente) | 120 | 0,60 | 0,97 | 1,53 | 2,87 | 1,89 | 876,48 | 12.858,55 | 16.297,65 | 17.294,31 | 12 (10,0%) |
| Origem: `heuristica` (local) | 196 | 0,61 | 0,91 | 1,46 | 2,39 | 1,48 | 2,92 | **3,20** | 3,74 | 5,39 | 1 (0,5%) |
| Origem: `abstencao` (local) | 20 | 0,60 | 0,80 | 1,48 | 2,89 | 2,08 | 3,32 | **3,54** | 3,54 | 3,54 | 0 (0,0%) |
| Origem: `modelo_remoto` (OpenRouter) | 24 | 6.801,34 | 11.720,95 | 12.772,31 | 15.424,72 | 3.703,77 | 17.158,54 | **22.763,74** | 27.271,17 | 28.329,24 | 2 (8,3%) |

![Percentis não paramétricos e segmentação por origem](images/av2/latencia_percentis_sla.png)

### 2.3 Explicação do resultado e análise de SLA

1. **Por que a média engana em sistemas de ML/LLM:** A média global foi de **1.410,90 ms**, valor que não representa nem o caso típico local (~1,5 ms) nem o caso remoto (~12,8 s). Estatísticas não paramétricas (`p50`, `IQR`, `p90`, `p95`, `p99`) descrevem com fidelidade distribuições fortemente assimétricas e de cauda pesada (Beyer et al., 2016).
2. **Transição abrupta no `p90` e impacto no `p95`:** Como exatamente 10% dos pedidos (24/240) são demandas abertas encaminhadas ao OpenRouter, o percentil 90 (`684,99 ms`) cai na fronteira entre a última requisição local (`5,39 ms`) e a primeira requisição remota (`6.801,34 ms`). Já **`p95` (12.742,93 ms)** e **`p99` (17.117,81 ms)** refletem integralmente a latência do provedor externo.
3. **Avaliação contra um SLA de `p95 < 400 ms`:** Embora **90,0% (216/240)** das requisições tenham sido concluídas muito abaixo da meta — com 100% de conformidade nas rotas `heuristica` (`p95 = 3,20 ms`) e `abstencao` (`p95 = 3,54 ms`) — o SLA global de `p95 < 400 ms` é **descumprido** sempre que mais de 5% do tráfego aciona o LLM remoto de forma síncrona. Em produção, a engenharia de confiabilidade recomendaria **SLAs segregados** (triagem síncrona por regras < 50 ms vs. análise semântica assíncrona via fila/webhook para demandas abertas) ou uso de cache/modelo menor de baixa latência.
4. **Overhead de rede local:** A diferença entre `client_latency_ms` (`p50 = 1,58 ms`) e `http_latency_ms` (`p50 = 0,47 ms`) é de apenas ~1,1 ms (serialização HTTP em loopback), insignificante frente aos ~12,7 segundos de inferência remota.

### 2.4 Pontuação Extra — Boxplot e Gráfico de Violino

![Boxplot e Gráfico de Violino da latência em POST /predict](images/av2/latencia_boxplot_violino.png)

**Interpretação comparativa (Tukey, 1977; Hintze & Nelson, 1998):**

- **O que o Boxplot revela:** Em escala logarítmica, o boxplot evidencia uma caixa extremamente compacta entre `Q1 = 0,93 ms` e `Q3 = 2,66 ms` (`IQR = 1,74 ms`), com mediana em `1,58 ms` e bigode superior em `4,02 ms`. Todas as **24 chamadas ao modelo remoto** (`6.801 ms` a `28.329 ms`) — mais uma única chamada heurística em `5,39 ms` — aparecem marcadas como **25 outliers de Tukey (10,42%)** acima do limite superior (`Q3 + 1,5 × IQR = 5,27 ms`). O boxplot deixa claro que esses valores extremos não são "ruído de medição", e sim outra classe operacional de atendimento.
- **O que o Gráfico de Violino acrescenta:** O boxplot por si só resume os dados a cinco números e pontos isolados, ocultando a forma da densidade. O **gráfico de violino** (construído sobre $\log_{10}(\text{ms})$ para que a estimativa de densidade por kernel represente fielmente a cauda sem distorção) expõe de forma inequívoca a **distribuição bimodal em formato de ampulheta**:
  - **Moda inferior (~1,5 ms):** lóbulo muito largo concentrando 90% das requisições (execução 100% em CPU local);
  - **Região de densidade quase nula (~10 ms a ~5.000 ms):** pescoço estreito exatamente onde passam a linha do **SLA (`400 ms`)** e o **`p90` (`685 ms`)**, confirmando que praticamente nenhuma requisição leva um tempo intermediário;
  - **Moda superior (~12.700 ms):** segundo lóbulo bem definido ao redor da mediana das chamadas ao OpenRouter, atravessado diretamente pelo **`p95` (`12.743 ms`)**.

---

## 3. Passo 2 — Conjuntos de Referência e Produção

Como o Agente SIC-LAI combina regras especializadas de domínio com um modelo pré-treinado remoto (sem etapa própria de treinamento supervisionado), conforme orientado no enunciado, construímos de forma determinística (`seed = 20261129`, script [`monitoring/generate_datasets.py`](../monitoring/generate_datasets.py)) dois conjuntos versionados com **120 entradas válidas cada** (100% fictícias e anonimizadas, sem dados pessoais nem campos posteriores a `t0`):

| Característica | Conjunto de Referência (`reference.json`) | Conjunto de Produção (`production.json`) |
| --- | --- | --- |
| Total de pedidos válidos (HTTP 200) | **120** | **120** |
| Perfil simulado | Operação baseline curada em `t0`: textos concisos, órgãos equilibrados, baixa abstenção | Período de pico de auditorias/controle social: pedidos mais extensos e complexos + aumento de registros incompletos via aplicativo móvel |
| Rotas planejadas | 48 `BAIXO`, 36 `MEDIO` (INSS), 20 `ALTO`, 4 `abstencao`, 12 `modelo_remoto` | 20 `BAIXO`, 26 `MEDIO` (INSS), 46 `ALTO`, 16 `abstencao`, 12 `modelo_remoto` |
| `detalhamento_chars` (min / mediana / média / máx) | `1` / `231,5` / `225,9` / `341` | `0` / `816,0` / `689,7` / `1.169` |

---

## 4. Passo 3 — Monitoramento de Drift: KS (Entrada) e PSI (Saída)

### 4.1 Variável de Entrada (Contínua) — Distância de Kolmogorov-Smirnov (KS)

- **Variável monitorada:** `detalhamento_chars` (M11 no guia da Parte 1) — número de caracteres do campo `detalhamento_solicitacao`. Trata-se de variável inteira não-negativa com amplitude observada de `0` a `1.169` (`range > 100`), enquadrando-se no critério do enunciado para tratamento como **variável contínua** e aplicação do teste **KS de duas amostras** (`scipy.stats.ks_2samp`):

$$D_{KS} = \sup_{x} \left| F_{\text{ref}}(x) - F_{\text{prod}}(x) \right|$$

| Métrica KS (`detalhamento_chars`) | Valor observado |
| --- | ---: |
| Amostra de referência ($n_{\text{ref}}$) | 120 |
| Amostra de produção ($n_{\text{prod}}$) | 120 |
| **Estatística KS ($D$)** | **0,8667** |
| **p-valor (bilateral)** | **$7,64 \times 10^{-47}$** |
| Ponto de distância máxima (`max_diff_at`) | **341 caracteres** |
| $\text{ECDF}_{\text{ref}}(341)$ vs. $\text{ECDF}_{\text{prod}}(341)$ | `1,0000` vs. `0,1333` |
| Diagnóstico | **Drift significativo (`D >= 0,25` e `p < 0,05`)** |

![Distribuição e curvas ECDF com distância KS em detalhamento_chars](images/av2/drift_ks_detalhamento_chars.png)

**Interpretação:** O teste rejeita categoricamente a hipótese nula de igualdade entre as distribuições ($D = 0,8667$, $p = 7,64 \times 10^{-47}$). Enquanto 100% dos pedidos do conjunto de referência têm até `341` caracteres (mediana de `231,5` caracteres), apenas `13,33%` dos pedidos em produção estão nessa faixa — correspondendo exatamente aos 16 pedidos muito curtos/incompletos que caem em abstenção — enquanto os outros `86,67%` superam `341` caracteres (mediana de `816` caracteres, atingindo `1.169`). Em operação real, esse tipo de drift de entrada impactaria tanto a complexidade de triagem quanto o consumo de tokens de entrada (`prompt_tokens`) e a latência do LLM.

---

### 4.2 Variável de Saída (Categórica) — Population Stability Index (PSI)

- **Variável monitorada:** `nivel_risco` (M16 no guia da Parte 1) — variável categórica com 4 classes (`BAIXO`, `MEDIO`, `ALTO`, `INDETERMINADO`). Conforme definido na Parte 1, `nivel_risco` mede diretamente o volume de priorização e o risco de saturação operacional da fila do SIC. Aplicamos o **Population Stability Index (PSI)** (Siddiqi, 2006; Yurdakul, 2018):

$$\text{PSI} = \sum_{i=1}^{k} (P_i - Q_i) \cdot \ln\left(\frac{P_i}{Q_i}\right)$$

onde $Q_i$ é a proporção da classe $i$ na referência e $P_i$ é a proporção em produção (com suavização $\epsilon = 10^{-6}$ aplicada apenas caso alguma categoria apresente contagem zero; aqui todas as 4 classes tiveram contagem positiva em ambos os conjuntos, portanto `zero_smoothed = false`).

| Classe (`nivel_risco`) | Ref. (N) | Prod. (N) | Ref. (%) | Prod. (%) | Δ (p.p.) | Contribuição PSI |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `BAIXO` | 58 | 20 | 48,33% | 16,67% | −31,67 | **0,3372** |
| `MEDIO` | 38 | 27 | 31,67% | 22,50% | −9,17 | 0,0313 |
| `ALTO` | 20 | 57 | 16,67% | 47,50% | +30,83 | **0,3229** |
| `INDETERMINADO` | 4 | 16 | 3,33% | 13,33% | +10,00 | 0,1386 |
| **Total** | **120** | **120** | **100,00%** | **100,00%** | — | **0,8300** |

![Distribuição comparativa e contribuição individual ao PSI em nivel_risco](images/av2/drift_psi_nivel_risco.png)

**Interpretação:**
- Pelos limiares clássicos da literatura (`< 0,10` estável; `0,10–0,25` mudança moderada/alerta; `>= 0,25` drift significativo), o valor **`PSI = 0,8300`** indica **drift severo de saída**.
- O principal alerta operacional é o salto da classe **`ALTO` de 16,67% para 47,50%** (+30,83 p.p., quase metade da fila marcada como prioritária), o que caracteriza exatamente o risco de **saturação da equipe do SIC** descrito na seção 2.5 do Entendimento do Negócio (`docs/LAI_Entendimento_Negocio.pdf`). Além disso, as abstenções (`INDETERMINADO`) quadruplicaram (de `3,33%` para `13,33%`), sinalizando degradação na qualidade do preenchimento dos pedidos.
- Um achado importante do experimento real: entre as 12 demandas abertas enviadas ao modelo remoto **Nemotron** em cada conjunto, **10 de 12** na referência foram avaliadas pelo LLM como `BAIXO` (e 2 como `MEDIO`), enquanto em produção **11 de 12** foram classificadas pelo LLM como `ALTO` (e 1 como `MEDIO`) — mostrando que tanto as regras locais quanto o modelo remoto responderam de maneira coerente ao aumento de complexidade textual.

### 4.3 Variáveis complementares monitoradas

O script e o dashboard também calculam automaticamente métricas secundárias para diagnóstico integrado:

| Variável | Tipo / Métrica | Estatística | Status | Observação |
| --- | --- | ---: | --- | --- |
| `request_bytes` (M13) | Contínua — KS | `D = 0,8667` (`p = 7,64e-47`) | Drift significativo | Acompanha diretamente o crescimento de `detalhamento_chars`. |
| `resumo_chars` (M10) | Contínua — KS | `D = 0,1583` (`p = 0,0987`) | Estável | Assuntos sumários mantiveram extensão semelhante. |
| `client_latency_ms` (M02) | Contínua — KS | `D = 0,1917` (`p = 0,0241`) | Alerta moderado | Pequena variação na cauda local/remota entre rodadas; mesma proporção de 10% remotos. |
| `result_source` (M07) | Categórica — PSI | `PSI = 0,1509` | Alerta moderado | Impulsionado pelo salto de `abstencao` (3,3% $\rightarrow$ 13,3%). |
| `forma_resposta` (M14) | Categórica — PSI | `PSI = 0,2816` | Drift significativo | Migração de `E-mail` (65% $\rightarrow$ 41,7%) para `Sistema` (29,2% $\rightarrow$ 55%). |
| `origem_solicitacao` (M14) | Categórica — PSI | `PSI = 2,6207` (`ε` aplicado) | Drift significativo | Surgimento do canal `Aplicativo Móvel` (0% $\rightarrow$ 20,8%) em produção. |
| `orgao_destinatario` (M14) | Categórica — PSI | `PSI = 0,9762` (`ε` aplicado) | Drift significativo | Maior concentração em órgãos de alta complexidade (Saúde, Fazenda, Transportes). |

---

## 5. Manual Detalhado de Uso (Scripts e Dashboard Streamlit)

Todos os artefatos de código foram organizados em `monitoring/` e os resultados da rodada real estão versionados em `monitoring/av2_results/` para reprodução imediata, tanto via **Docker Compose** (sem instalar Python no host) quanto localmente com **`uv`**.

### 5.1 Estrutura dos arquivos da AV2

| Arquivo | Finalidade |
| --- | --- |
| [`monitoring/generate_datasets.py`](../monitoring/generate_datasets.py) | Gera os conjuntos determinísticos `reference.json` e `production.json` (120 pedidos válidos cada). |
| [`monitoring/datasets/reference.json`](../monitoring/datasets/reference.json) | Conjunto de referência curado (120 inputs válidos). |
| [`monitoring/datasets/production.json`](../monitoring/datasets/production.json) | Conjunto de produção simulada (120 inputs válidos). |
| [`monitoring/run_av2_experiment.py`](../monitoring/run_av2_experiment.py) | Envia os dois conjuntos para `POST /predict`, mede latência no cliente e cruza com `logs/requests.jsonl`. |
| [`monitoring/stats_av2.py`](../monitoring/stats_av2.py) | Calcula percentis não paramétricos, SLA, KS, PSI e exporta os gráficos PNG (`Boxplot`, `Violino`, `ECDF-KS`, `PSI`). |
| [`monitoring/dashboard.py`](../monitoring/dashboard.py) | **Dashboard interativo em Streamlit** (extra +25 pts) com filtros, SLA configurável e gráficos Plotly. |
| [`monitoring/av2_results/`](../monitoring/av2_results/) | Evidências da rodada real (`reference_results.json`, `production_results.json`, `requests_av2.jsonl`, `av2_analysis.json`, `experiment_metadata.json`). |

### 5.2 Execução rápida somente com Docker (recomendado)

1. **Subir a API e o Dashboard Streamlit:**
   ```bash
   cp .env.example .env   # preencha OPENROUTER_API_KEY para inferência remota real
   docker compose up --build -d --wait sic-lai-service
   docker compose up --build -d sic-lai-dashboard
   ```
   - API FastAPI: `http://localhost:8000/docs`
   - **Dashboard Streamlit:** **`http://localhost:8501`**

2. **(Opcional) Regerar os datasets de referência e produção:**
   ```bash
   docker compose exec -T sic-lai-service /app/.venv/bin/python -m monitoring.generate_datasets
   ```

3. **(Opcional) Reexecutar os 240 pedidos ao vivo contra o servidor:**
   ```bash
   docker compose exec -T sic-lai-service /app/.venv/bin/python -m monitoring.run_av2_experiment --remote-delay 1.5
   ```
   *Parâmetros principais:* `--base-url` (padrão `http://localhost:8000`), `--reference`, `--production`, `--output-dir` (padrão `monitoring/av2_results`), `--remote-delay` (pausa entre chamadas ao OpenRouter em segundos).

4. **Recalcular estatísticas (percentis, KS, PSI) e regerar os gráficos PNG:**
   ```bash
   docker compose exec -T sic-lai-dashboard /app/.venv/bin/python -m monitoring.stats_av2 --sla-ms 400
   ```
   *Parâmetros principais:* `--results-dir` (padrão `monitoring/av2_results`), `--charts-dir` (padrão `docs/images/av2`), `--sla-ms` (padrão `400.0`), `--no-charts` (apenas JSON/stdout).

### 5.3 Execução local com `uv` (fora do Docker)

```bash
uv sync --frozen --extra dev --extra analytics

# Terminal 1 — Servidor FastAPI
uv run uvicorn src.app:app --host 0.0.0.0 --port 8000

# Terminal 2 — Datasets, experimento, estatísticas e dashboard
uv run python -m monitoring.generate_datasets
uv run python -m monitoring.run_av2_experiment --remote-delay 1.5
uv run --extra analytics python -m monitoring.stats_av2 --sla-ms 400
uv run --extra analytics streamlit run monitoring/dashboard.py
```

Atalhos equivalentes estão disponíveis no [`justfile`](../justfile): `just av2-datasets`, `just av2-experiment`, `just av2-stats` e `just dashboard`.

### 5.4 Recursos do Dashboard Streamlit (`monitoring/dashboard.py`)

Ao abrir `http://localhost:8501`, o usuário encontra quatro abas e controles laterais:
- **Controles laterais:** ajuste interativo da meta de **SLA no `p95` (ms)**, alternância entre `client_latency_ms` e `http_latency_ms`, alternância entre escala **Logarítmica / Linear / Zoom local (< 50 ms)**, opção de segmentar **Boxplot e Violino** por `result_source`, e upload de novos arquivos JSON de referência/produção.
- **Aba 1 (`Latência, SLA, Boxplot & Violino`):** KPIs (`p50`, `p90`, `p95`, `p99`, `% dentro do SLA`), gráficos interativos Boxplot + Violino em Plotly, explicação da bimodalidade e tabela completa por segmento.
- **Aba 2 (`Drift de Entrada (KS)`):** estatística $D$, p-valor, histograma comparativo, gráfico ECDF com marcação da distância máxima $D$ e seletor de variáveis contínuas complementares.
- **Aba 3 (`Drift de Saída (PSI)`):** PSI total com semáforo de alerta (`< 0,10` / `0,10–0,25` / `>= 0,25`), barras comparativas de proporção, gráfico de contribuição por classe, tabela detalhada e seletor de variáveis categóricas complementares.
- **Aba 4 (`Metodologia, Dados & Referências`):** metadados da execução, fórmulas matemáticas, tabela filtrável dos registros coletados e bibliografia.

---

## 6. Referências Bibliográficas

1. **Beyer, B., Jones, C., Petoff, J., & Murphy, N. R. (2016).** *Site Reliability Engineering: How Google Runs Production Systems.* O'Reilly Media. (Definição de SLIs, SLOs, SLAs e uso de percentis de cauda `p95`/`p99` em serviços distribuídos.)
2. **Hintze, J. L., & Nelson, R. D. (1998).** *Violin Plots: A Box Plot-Density Trace Synergism.* The American Statistician, 52(2), 181–184. DOI: `10.1080/00031305.1998.10480559`.
3. **Massey, F. J. Jr. (1951).** *The Kolmogorov-Smirnov Test for Goodness of Fit.* Journal of the American Statistical Association, 46(253), 68–78. DOI: `10.1080/01621459.1951.10500769`.
4. **Siddiqi, N. (2006).** *Credit Risk Scorecards: Developing and Implementing Intelligent Credit Scoring.* John Wiley & Sons. (Formulação operacional e faixas de interpretação do Population Stability Index.)
5. **Tukey, J. W. (1977).** *Exploratory Data Analysis.* Addison-Wesley. (Definição clássica de quartis, amplitude interquartil — IQR, bigodes e regra de detecção de outliers em boxplots.)
6. **Yurdakul, B. (2018).** *Statistical Properties of Population Stability Index.* Dissertação de Doutorado, Western Michigan University.
7. **Chapman, P., Clinton, J., Kerber, R., Khabaza, T., Reinartz, T., Shearer, C., & Wirth, R. (2000).** *CRISP-DM 1.0: Step-by-step data mining guide.* SPSS Inc.
8. **SciPy Developers.** *`scipy.stats.ks_2samp` — Two-sample Kolmogorov-Smirnov test.* Documentação oficial: <https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.ks_2samp.html>.
9. **Brasil (2011).** *Lei nº 12.527, de 18 de novembro de 2011 (Lei de Acesso à Informação — LAI)* e *Decreto nº 7.724/2012*.
