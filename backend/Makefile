run:
	uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

install:
	uv sync

test:
	uv run pytest tests/unit -v

test-integration:
	uv run pytest tests/integration -v

migrate:
	uv run alembic upgrade head

migrate-new:
	uv run alembic revision --autogenerate -m "$(msg)"

lint:
	uv run ruff check app/

format:
	uv run ruff format app/
