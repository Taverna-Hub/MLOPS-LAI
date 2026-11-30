"""Gera conjuntos reproduzíveis de referência e produção (120 pedidos válidos cada) para a AV2.

Todos os pedidos são inteiramente fictícios, anonimizados e estritamente aderentes ao contrato
do momento t0 (sem campos de vazamento temporal). Cada conjunto contém 120 entradas válidas
para o endpoint POST /predict, exercitando todas as rotas da arquitetura híbrida:
heurísticas locais (BAIXO, MEDIO/INSS, ALTO), abstenção (INDETERMINADO) e inferência remota
no OpenRouter (demandas abertas).
"""

import argparse
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_SEED = 20261129
DEFAULT_OUTPUT_DIR = Path("monitoring/datasets")

BRT = timezone(timedelta(hours=-3))

ORGAOS_BAIXO = [
    "Universidade Federal de Exemplo (UFEX)",
    "Universidade Federal do Litoral Fictício (UFLF)",
    "Ministério da Educação",
    "Controladoria-Geral da União (CGU)",
    "Instituto Brasileiro de Geografia e Estatística (IBGE)",
    "Agência Nacional de Telecomunicações (ANATEL)",
    "Ministério da Gestão e da Inovação em Serviços Públicos",
]

ORGAOS_MEDIO_INSS = [
    "Instituto Nacional do Seguro Social (INSS)",
    "INSS - Superintendência Regional Nordeste",
    "INSS - Superintendência Regional Sudeste",
    "INSS - Superintendência Regional Sul",
]

ORGAOS_ALTO = [
    "Ministério da Saúde",
    "Ministério da Fazenda",
    "Departamento Nacional de Infraestrutura de Transportes (DNIT)",
    "Ministério dos Transportes",
    "Fundo Nacional de Desenvolvimento da Educação (FNDE)",
    "Ministério do Desenvolvimento Social",
]

ORGAOS_ABERTOS = [
    "Instituto Brasileiro do Meio Ambiente e dos Recursos Naturais Renováveis (IBAMA)",
    "Agência Nacional de Vigilância Sanitária (ANVISA)",
    "Agência Nacional de Aviação Civil (ANAC)",
    "Instituto do Patrimônio Histórico e Artístico Nacional (IPHAN)",
    "Instituto Chico Mendes de Conservação da Biodiversidade (ICMBio)",
    "Banco Central do Brasil (BCB)",
    "Agência Nacional de Energia Elétrica (ANEEL)",
    "Agência Nacional de Águas e Saneamento Básico (ANA)",
    "Comissão de Valores Mobiliários (CVM)",
    "Instituto Nacional de Estudos e Pesquisas Educacionais Anísio Teixeira (INEP)",
    "Agência Nacional de Transportes Terrestres (ANTT)",
    "Instituto Nacional de Metrologia, Qualidade e Tecnologia (INMETRO)",
]

ORGAOS_ABSTENCAO = [
    "Ministério da Justiça e Segurança Pública",
    "Agência Nacional de Saúde Suplementar (ANS)",
    "Ministério do Trabalho e Emprego",
    "Correios",
    "Banco do Brasil",
    "",
]

TEMPLATES_BAIXO = [
    (
        "Calendário acadêmico vigente",
        "Solicito cópia em PDF do calendário acadêmico aprovado para o semestre letivo atual, "
        "indicando as datas de matrícula, recesso e encerramento de período.",
    ),
    (
        "Link público de portaria institucional",
        "Gostaria de obter o link público no portal da transparência referente à portaria "
        "que organiza o horário de atendimento presencial da unidade.",
    ),
    (
        "Cópia de edital de seleção pública",
        "Solicito acesso ao edital vigente de seleção simplificada e eventuais retificações "
        "disponibilizadas em publicação regular no sítio eletrônico oficial.",
    ),
    (
        "Resolução normativa de governança",
        "Peço a íntegra em cópia em PDF da resolução mais recente que define o regimento "
        "interno do conselho deliberativo do órgão.",
    ),
    (
        "Consulta a documentos de transparência ativa",
        "Solicito indicação do endereço no portal da transparência onde constam as portarias "
        "de nomeação de comissão técnica publicadas no último trimestre.",
    ),
]

TEMPLATES_MEDIO_INSS = [
    (
        "Estatísticas de agendamento de perícia médica",
        "Solicito as estatísticas consolidadas dos últimos 6 meses sobre o tempo médio de espera "
        "para agendamento de perícia médica nas agências de abrangência regional.",
    ),
    (
        "Tabela consolidada de atendimentos presenciais",
        "Peço tabela consolidada com o quantitativo mensal de atendimentos presenciais e remotos "
        "realizados pela unidade regional no semestre anterior.",
    ),
    (
        "Tempo médio de análise de requerimentos",
        "Solicito informação sobre o tempo médio de análise administrativa de requerimentos "
        "protocolados nos últimos 6 meses, agrupado por tipo de serviço.",
    ),
    (
        "Fluxo operacional de atendimento ao segurado",
        "Gostaria de saber quais etapas compõem o fluxo interno de triagem de exigências "
        "documentais e o prazo médio observado pela gerência executiva regional.",
    ),
]

TEMPLATES_ALTO = [
    (
        "Microdados de contratos e despesas públicas",
        "Solicito microdados completos de todas as notas fiscais, termos aditivos e empenhos "
        "executados nos anos de 2020 a 2024, em formato descompactado para conferência.",
    ),
    (
        "Compilação de relatórios de auditoria interna",
        "Requeiro a compilação integral dos relatórios de auditoria e tabelas orçamentárias "
        "de execução de convênios firmados no histórico completo dos últimos cinco exercícios.",
    ),
    (
        "Dados brutos de aquisição de insumos hospitalares",
        "Solicito dados brutos e histórico completo de compras emergenciais, incluindo todas "
        "as notas fiscais liquidadas e respectivos termos aditivos nos anos de 2020 a 2024.",
    ),
    (
        "Tabelas orçamentárias e prestação de contas detalhada",
        "Peço a extração de tabelas orçamentárias detalhadas por rubrica, acompanhadas da "
        "compilação de relatórios de auditoria e justificativas técnicas de remanejamento.",
    ),
]

# Demandas abertas: sem palavras-chave de ALTO/BAIXO e órgãos sem "universidade", "saúde" ou "inss"
TEMPLATES_ABERTOS_REF = [
    (
        "Etapas para autorização de visita técnica",
        "Solicito informar quais documentos são necessários para pedir autorização de visita "
        "técnica a uma unidade gerida pelo órgão e qual setor acompanha a análise.",
    ),
    (
        "Critérios de priorização de fiscalização ambiental",
        "Gostaria de compreender quais critérios técnicos orientam a programação anual de "
        "vistorias de campo e como demandas externas são enquadradas na fila.",
    ),
    (
        "Fluxo de avaliação de novos protocolos regulatórios",
        "Solicito esclarecimentos sobre as fases administrativas adotadas na revisão de normas "
        "técnicas setoriais e o canal adequado para envio de contribuições.",
    ),
    (
        "Procedimento de credenciamento de laboratórios externos",
        "Peço informações sobre os requisitos operacionais para credenciamento de laboratórios "
        "parceiros e os prazos usuais de avaliação documental.",
    ),
    (
        "Política de preservação de acervos digitais",
        "Solicito informações sobre as diretrizes adotadas para digitalização, catalogação e "
        "guarda de acervos sob responsabilidade da instituição.",
    ),
    (
        "Governança de sistemas de monitoramento hidrológico",
        "Gostaria de saber qual coordenação mantém as estações telemétricas federais e com que "
        "periodicidade ocorre a validação das leituras divulgadas.",
    ),
]

TEMPLATES_ABERTOS_PROD = [
    (
        "Integração intersetorial em processos de licenciamento complexo",
        "Solicito detalhamento completo do fluxo de coordenação entre as diretorias técnicas "
        "envolvidas na análise de processos de licenciamento que demandam parecer conjunto de "
        "mais de uma superintendência estadual, indicando como são tratados pedidos de "
        "complementação documental, quais marcos internos controlam o andamento e de que maneira "
        "a ouvidoria acompanha situações com prorrogação de prazo em projetos de grande porte.",
    ),
    (
        "Rastreabilidade de inspeções sanitárias em múltiplas unidades federativas",
        "Gostaria de obter explicação detalhada sobre como o órgão consolida resultados de "
        "inspeções conduzidas em parceria com vigilâncias locais quando há divergência de "
        "enquadramento técnico entre equipes de campo e áreas centrais, incluindo o fluxo de "
        "revisão de pareceres, o registro de pendências abertas e os critérios de escalonamento "
        "para comitês temáticos especializados.",
    ),
    (
        "Critérios técnicos de avaliação de segurança operacional em concessões",
        "Peço esclarecimentos aprofundados acerca da metodologia empregada para avaliar planos "
        "de mitigação apresentados por operadores regulados após ocorrências recorrentes, "
        "descrevendo as etapas de verificação em campo, os indicadores internos utilizados pela "
        "área finalística para acompanhar ações corretivas e o papel das câmaras técnicas.",
    ),
    (
        "Fluxo de homologação de equipamentos e ensaios laboratoriais",
        "Solicito descrição circunstanciada de todo o percurso administrativo necessário para "
        "análise de conformidade de equipamentos importados com certificação estrangeira, "
        "especificando como ocorre o reconhecimento de ensaios realizados fora do país, quais "
        "unidades internas emitem manifestação e quais fatores costumam prolongar a tramitação.",
    ),
    (
        "Acompanhamento de planos de manejo e consulta a comunidades locais",
        "Requeiro esclarecimentos detalhados sobre as etapas de elaboração, revisão técnica e "
        "aprovação de planos de manejo em áreas protegidas quando há necessidade de articulação "
        "com conselhos consultivos e órgãos parceiros, indicando prazos internos de referência "
        "e mecanismos de registro de manifestações recebidas durante o processo.",
    ),
    (
        "Supervisão prudencial e tratamento de consultas de mercado",
        "Solicito explicação abrangente sobre o procedimento interno utilizado para triagem e "
        "distribuição de consultas técnicas encaminhadas por agentes regulados sobre interpretação "
        "de obrigações de prestação de informações periódicas, detalhando instâncias de revisão "
        "jurídica e critérios para publicação de orientações gerais ao mercado.",
    ),
]

COMPLEMENTOS_REF = [
    " Caso exista orientação já publicada em página institucional, o link direto atende ao pedido.",
    " Solicito resposta em formato aberto ou texto simples para facilitar a leitura.",
    " O recorte refere-se apenas ao exercício corrente, sem necessidade de dados pessoais.",
    " Peço indicar a unidade responsável caso o tema seja tratado por área descentralizada.",
    " A informação será utilizada para fins de acompanhamento acadêmico e controle social.",
]

COMPLEMENTOS_PROD = [
    (
        " Adicionalmente, solicito que a resposta discrimine separadamente os registros por "
        "unidade da federação, mês de competência, natureza da ação administrativa e situação "
        "do encaminhamento interno, acompanhada de nota metodológica sobre eventuais lacunas."
    ),
    (
        " Caso parte dos documentos esteja sob guarda de superintendências regionais ou sistemas "
        "legados distintos, peço consolidar os levantamentos em arquivo único estruturado com "
        "dicionário de variáveis e explicação dos filtros aplicados na extração."
    ),
    (
        " Requeiro ainda a indicação expressa de todos os processos administrativos correlatos "
        "tramitados entre 2021 e 2025, com resumo das justificativas técnicas apresentadas em "
        "cada etapa de revisão, bem como eventuais recomendações de controle interno pendentes."
    ),
    (
        " Por fim, solicito informar o cronograma de atualização dessas bases, a unidade técnica "
        "custodiante de cada fonte consultada e os critérios adotados para anonimização de "
        "campos sensíveis antes da disponibilização ao cidadão requerente."
    ),
    (
        " Destaco que a demanda envolve múltiplos setores técnicos e exige cotejamento entre "
        "relatórios gerenciais trimestrais, atas de comitês temáticos e registros de execução "
        "física referentes aos três últimos ciclos anuais de planejamento institucional."
    ),
]

TEXTOS_ABSTENCAO = ["Oi", "Ver", "Info", "?", "Doc", "Dado", ""]


def _weighted_choice(rng: random.Random, choices: list[tuple[str, float]]) -> str:
    items, weights = zip(*choices)
    return rng.choices(items, weights=weights, k=1)[0]


def _make_detail(
    rng: random.Random,
    base_text: str,
    complements: list[str],
    min_extra: int,
    max_extra: int,
    target_min_len: int | None = None,
) -> str:
    extra_count = rng.randint(min_extra, max_extra)
    chosen = rng.sample(complements, k=min(extra_count, len(complements)))
    text = base_text + "".join(chosen)
    if target_min_len is not None:
        pool = [c for c in complements if c not in chosen]
        rng.shuffle(pool)
        while len(text) < target_min_len and pool:
            text += pool.pop()
    return text.strip()


def _build_dataset(
    *,
    dataset_name: str,
    prefix: str,
    start_dt: datetime,
    counts: dict[str, int],
    seed: int,
    is_production: bool,
) -> dict:
    rng = random.Random(seed)
    origens = (
        [("Internet", 0.72), ("Presencial", 0.18), ("Telefone", 0.10)]
        if not is_production
        else [
            ("Internet", 0.58),
            ("Aplicativo Móvel", 0.24),
            ("Presencial", 0.12),
            ("Telefone", 0.06),
        ]
    )
    formas = (
        [("E-mail", 0.60), ("Sistema", 0.35), ("Correspondência", 0.05)]
        if not is_production
        else [("Sistema", 0.52), ("E-mail", 0.42), ("Correspondência", 0.06)]
    )
    complements = COMPLEMENTOS_PROD if is_production else COMPLEMENTOS_REF

    raw_cases: list[dict] = []

    for i in range(counts["baixo"]):
        resumo, base = TEMPLATES_BAIXO[i % len(TEMPLATES_BAIXO)]
        orgao = rng.choice(ORGAOS_BAIXO)
        detail = _make_detail(
            rng,
            base,
            complements,
            min_extra=1 if is_production else 0,
            max_extra=3 if is_production else 2,
            target_min_len=360 if is_production else None,
        )
        raw_cases.append(
            {
                "kind": "heuristica",
                "expected_level": "BAIXO",
                "orgao": orgao,
                "resumo": resumo,
                "detalhamento": detail,
            }
        )

    for i in range(counts["medio_inss"]):
        resumo, base = TEMPLATES_MEDIO_INSS[i % len(TEMPLATES_MEDIO_INSS)]
        orgao = rng.choice(ORGAOS_MEDIO_INSS)
        detail = _make_detail(
            rng,
            base,
            complements,
            min_extra=1 if is_production else 0,
            max_extra=3 if is_production else 2,
            target_min_len=380 if is_production else None,
        )
        raw_cases.append(
            {
                "kind": "heuristica",
                "expected_level": "MEDIO",
                "orgao": orgao,
                "resumo": resumo,
                "detalhamento": detail,
            }
        )

    for i in range(counts["alto"]):
        resumo, base = TEMPLATES_ALTO[i % len(TEMPLATES_ALTO)]
        orgao = rng.choice(ORGAOS_ALTO)
        detail = _make_detail(
            rng,
            base,
            complements,
            min_extra=2 if is_production else 0,
            max_extra=4 if is_production else 2,
            target_min_len=480 if is_production else None,
        )
        raw_cases.append(
            {
                "kind": "heuristica",
                "expected_level": "ALTO",
                "orgao": orgao,
                "resumo": resumo,
                "detalhamento": detail,
            }
        )

    for i in range(counts["abstencao"]):
        orgao = ORGAOS_ABSTENCAO[i % len(ORGAOS_ABSTENCAO)]
        detail = TEXTOS_ABSTENCAO[i % len(TEXTOS_ABSTENCAO)]
        if orgao == "":
            # Órgão vazio aciona abstenção mesmo com detalhamento normal
            detail = "Solicito informações gerais sobre atendimento ao público."
        raw_cases.append(
            {
                "kind": "abstencao",
                "expected_level": "INDETERMINADO",
                "orgao": orgao,
                "resumo": "Pedido incompleto" if detail else "Sem assunto",
                "detalhamento": detail,
            }
        )

    open_templates = TEMPLATES_ABERTOS_PROD if is_production else TEMPLATES_ABERTOS_REF
    for i in range(counts["modelo_remoto"]):
        resumo, base = open_templates[i % len(open_templates)]
        orgao = ORGAOS_ABERTOS[i % len(ORGAOS_ABERTOS)]
        detail = _make_detail(
            rng,
            base,
            complements,
            min_extra=1 if is_production else 0,
            max_extra=2 if is_production else 1,
            target_min_len=460 if is_production else None,
        )
        raw_cases.append(
            {
                "kind": "modelo_remoto",
                "expected_level": None,
                "orgao": orgao,
                "resumo": resumo,
                "detalhamento": detail,
            }
        )

    rng.shuffle(raw_cases)

    cases = []
    for idx, item in enumerate(raw_cases, start=1):
        ts = start_dt + timedelta(minutes=idx * 7 + rng.randint(0, 5))
        prazo = (ts + timedelta(days=20)).date().isoformat() if rng.random() < 0.7 else None
        payload = {
            "protocolo": f"{prefix}-{idx:03d}",
            "data_registro": ts.isoformat(),
            "orgao_destinatario": item["orgao"],
            "origem_solicitacao": _weighted_choice(rng, origens),
            "forma_resposta": _weighted_choice(rng, formas),
            "resumo_solicitacao": item["resumo"],
            "detalhamento_solicitacao": item["detalhamento"],
        }
        if prazo is not None:
            payload["prazo_atendimento"] = prazo

        cases.append(
            {
                "name": f"{dataset_name}-{idx:03d}",
                "dataset": dataset_name,
                "kind": item["kind"],
                "expected_status": 200,
                "expected_level": item["expected_level"],
                "payload": payload,
            }
        )

    return {
        "dataset": dataset_name,
        "seed": seed,
        "count": len(cases),
        "description": (
            "Conjunto de produção simulada com drift realista de entrada (pedidos mais longos e "
            "maior taxa de pedidos incompletos) e de saída (maior proporção de risco ALTO e "
            "INDETERMINADO). Dados 100% fictícios e anonimizados."
            if is_production
            else "Conjunto de referência curado (baseline ideal em t0) com distribuição "
            "equilibrada de órgãos, textos concisos e baixa abstenção. Dados 100% fictícios e "
            "anonimizados."
        ),
        "planned_composition": counts,
        "cases": cases,
    }


def generate_all(
    output_dir: Path = DEFAULT_OUTPUT_DIR, seed: int = DEFAULT_SEED
) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)

    reference = _build_dataset(
        dataset_name="reference",
        prefix="AV2-REF",
        start_dt=datetime(2026, 11, 16, 8, 0, 0, tzinfo=BRT),
        counts={
            "baixo": 48,
            "medio_inss": 36,
            "alto": 20,
            "abstencao": 4,
            "modelo_remoto": 12,
        },
        seed=seed,
        is_production=False,
    )

    production = _build_dataset(
        dataset_name="production",
        prefix="AV2-PROD",
        start_dt=datetime(2026, 11, 28, 8, 0, 0, tzinfo=BRT),
        counts={
            "baixo": 20,
            "medio_inss": 26,
            "alto": 46,
            "abstencao": 16,
            "modelo_remoto": 12,
        },
        seed=seed + 1,
        is_production=True,
    )

    ref_path = output_dir / "reference.json"
    prod_path = output_dir / "production.json"

    ref_path.write_text(
        json.dumps(reference, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    prod_path.write_text(
        json.dumps(production, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return ref_path, prod_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    ref_path, prod_path = generate_all(args.output_dir, args.seed)
    print(f"Conjuntos gerados: {ref_path} e {prod_path}")


if __name__ == "__main__":
    main()
