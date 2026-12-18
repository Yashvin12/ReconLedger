.PHONY: up down logs migrate seed test eval lint

COMPOSE_FILE := infra/docker-compose.yml
COMPOSE := docker-compose -f $(COMPOSE_FILE)
PYTHON := .venv/Scripts/python.exe
PYTEST := .venv/Scripts/pytest.exe
ALEMBIC := .venv/Scripts/alembic.exe

up:
	$(COMPOSE) up -d --wait

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f

migrate:
	$(ALEMBIC) upgrade head

seed:
	$(ALEMBIC) upgrade head
	$(PYTHON) evals/seed_corpus.py --load-db

test:
	$(PYTEST) tests/unit tests/integration

test-unit:
	$(PYTEST) tests/unit

test-chaos:
	$(PYTEST) tests/chaos

eval:
	$(PYTHON) evals/run_eval.py

lint:
	.venv/Scripts/ruff.exe check apps packages evals tests
