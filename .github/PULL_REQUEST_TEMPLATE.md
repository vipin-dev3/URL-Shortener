## Summary
<!-- Briefly describe what this PR changes and why. -->

## Type of Change
- [ ] `feat`: New feature
- [ ] `fix`: Bug fix
- [ ] `docs`: Documentation update
- [ ] `test`: Test additions or updates
- [ ] `ci` / `chore`: Tooling, CI, or maintenance

## Checklist
- [ ] `ruff check app tests docs` and `ruff format --check app tests docs` pass
- [ ] `mypy app` passes with zero errors
- [ ] `pytest -m unit` passes (and `pytest -m integration` if Postgres/Redis are available)
- [ ] Alembic migration added if database models changed
- [ ] Documentation updated (`README.md`, `docs/`, `CHANGELOG.md`) if applicable
