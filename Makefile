.PHONY: build up down web test nuke clean

PROJECT=shorts-sandbox

build:
	docker compose -p $(PROJECT) build

up:
	docker compose -p $(PROJECT) up -d

down:
	docker compose -p $(PROJECT) down

web:
	python -m src.web

test:
	pytest tests/

nuke:
	@if [ "$$(uname -s)" = "Linux" ] || [ "$$(uname -s)" = "Darwin" ]; then \
		bash ./nuke.sh; \
	else \
		powershell -ExecutionPolicy Bypass -File ./nuke.ps1; \
	fi
