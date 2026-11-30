default:
    @just --list

install:
    uv sync --extra dev

run:
    uv run uvicorn src.app:app --host 0.0.0.0 --port 8000

test:
    uv run python -m unittest discover -s tests -v

load:
    uv run python -m monitoring.generate_load

report:
    uv run python -m monitoring.report --load-results monitoring/generated/load_results.json

av2-datasets:
    uv run python -m monitoring.generate_datasets

av2-experiment:
    uv run python -m monitoring.run_av2_experiment

av2-stats:
    uv run --extra analytics python -m monitoring.stats_av2

dashboard:
    uv run --extra analytics streamlit run monitoring/dashboard.py

lint:
    uv run ruff check .

format:
    uv run ruff format .

docker-build:
    docker compose build

docker-up:
    docker compose up -d

docker-down:
    docker compose down
