UV ?= uv

.PHONY: help edge-setup edge-check edge-check-pi edge-capture edge-preview edge-capture-test check test

help:
	@echo "make edge-setup     Install locked edge dependencies and development tools"
	@echo "make edge-check     Check imports, configuration, and dependency isolation"
	@echo "make edge-check-pi  Also require installed Raspberry Pi camera tooling"
	@echo "make edge-capture   Save one 2592x1944 JPEG on the Pi"
	@echo "make edge-preview   Save one 640x480 preview JPEG on the Pi"
	@echo "make edge-capture-test  Save ten consecutive full-resolution captures"
	@echo "make check          Run Python lint, format, and environment checks"
	@echo "make test           Run camera boundary tests and the environment smoke check"

edge-setup:
	cd edge && $(UV) sync --locked

edge-check:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.check

edge-check-pi:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.check --require-camera-tools

edge-capture:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.camera

edge-preview:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.camera --preview

edge-capture-test:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.camera --count 10

check:
	cd edge && $(UV) run --locked --no-sync ruff check .
	cd edge && $(UV) run --locked --no-sync ruff format --check .
	$(MAKE) edge-check

test: edge-check
	cd edge && $(UV) run --locked --no-sync python -m unittest discover -s tests -v
