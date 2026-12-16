.PHONY: help install run worker up down logs migrate revision test test-unit test-int coverage lint format typecheck check

PYTHON ?= python
ALEMBIC ?= alembic
PYTEST ?= pytest
RUFF ?= ruff
MYPY ?= mypy

help:
	@echo "Available targets:"
	@echo "  install     Install package and dev dependencies"
	@echo "  run         Run FastAPI dev server with reload"
	@echo "  worker      Run click ingestion worker"
	@echo "  up          Start full stack with Docker Compose"
	@echo "  down        Stop Docker Compose stack"
	@echo "  logs        Tail Docker Compose logs"
	@echo "  migrate     Apply Alembic migrations to head"
	@echo "  revision    Create a new Alembic autogenerate revision (MSG='...')"
	@echo "  test        Run full test suite"
	@echo "  test-unit   Run unit tests only"
	@echo "  test-int    Run integration tests only"
	@echo "  coverage    Run tests with coverage report"
	@echo "  lint        Run ruff lint and format checks"
	@echo "  format      Auto-format code with ruff"
	@echo "  typecheck   Run strict mypy checks"
	@echo "  check       Run lint, typecheck, and tests"

install:
	$(PYTHON) -m pip install -e ".[dev]"

run:
	uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

worker:
	$(PYTHON) -m app.workers.click_worker

up:
	docker compose up -d --build

down:
	docker compose down -v

logs:
	docker compose logs -f

migrate:
	$(ALEMBIC) upgrade head

revision:
	$(ALEMBIC) revision --autogenerate -m "$(MSG)"

test:
	$(PYTEST)

test-unit:
	$(PYTEST) -m unit

test-int:
	$(PYTEST) -m integration

coverage:
	$(PYTEST) --cov=app --cov-report=term-missing --cov-report=xml

lint:
	$(RUFF) check app tests docs
	$(RUFF) format --check app tests docs

format:
	$(RUFF) check --fix app tests docs
	$(RUFF) format app tests docs

typecheck:
	$(MYPY) app

check: lint typecheck test
