# Contributing to URL Shortener

Thank you for your interest in contributing!

## Development Setup

1. Clone the repository and create a Python 3.12+ virtual environment:
   ```bash
   git clone https://github.com/vipin-dev3/URL-Shortener.git
   cd URL-Shortener
   python -m venv .venv
   source .venv/bin/activate  # Windows: .venv\Scripts\activate
   pip install -e ".[dev]"
   ```
2. Install pre-commit hooks:
   ```bash
   pre-commit install
   ```
3. Copy `.env.example` to `.env` if running services locally.

## Quality Checks

Before opening a pull request, ensure all checks pass:

```bash
ruff check app tests docs
ruff format --check app tests docs
mypy app
pytest -m unit --cov=app
```

If Docker is running, also verify the real PostgreSQL + Redis integration tests:

```bash
pytest -m integration
```

## Commit & Pull Request Guidelines

- Follow **Conventional Commits** (`feat:`, `fix:`, `docs:`, `test:`, `ci:`, `chore:`, `refactor:`).
- Keep PRs focused and small; include tests for new behaviors or bug fixes.
- Add or update Alembic migrations whenever SQLAlchemy ORM models change.
- Update documentation (`README.md`, `docs/`, `CHANGELOG.md`) when adding endpoints or configuration variables.
