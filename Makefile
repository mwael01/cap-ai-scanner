UV ?= uv

.PHONY: help edge-setup edge-check edge-check-pi check test

help:
	@echo "make edge-setup     Install locked edge dependencies and development tools"
	@echo "make edge-check     Check imports, configuration, and dependency isolation"
	@echo "make edge-check-pi  Also require installed Raspberry Pi camera tooling"
	@echo "make check          Run Python lint, format, and environment checks"
	@echo "make test           Run the current phase's environment smoke check"

edge-setup:
	cd edge && $(UV) sync --locked

edge-check:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.check

edge-check-pi:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.check --require-camera-tools

check:
	cd edge && $(UV) run --locked --no-sync ruff check .
	cd edge && $(UV) run --locked --no-sync ruff format --check .
	$(MAKE) edge-check

test: edge-check
