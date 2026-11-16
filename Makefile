UV ?= uv
EDGE_URL ?= http://localhost:8001
CAPTURES ?= 100
GRADING_CAPTURES ?= 30

.PHONY: help edge-setup edge-setup-gpio edge-check edge-check-pi edge edge-mock edge-capture edge-preview edge-capture-test edge-verify-quality edge-verify-reliability edge-verify-grading edge-verify-persistence edge-verify-students exam-template demo-images check test

help:
	@echo "make edge-setup     Install locked edge dependencies and development tools"
	@echo "make edge-setup-gpio  Also install the native GPIO driver (Pi, build prerequisites needed)"
	@echo "make edge-check     Check imports, configuration, and dependency isolation"
	@echo "make edge-check-pi  Also require installed Raspberry Pi camera tooling"
	@echo "make edge           Start the HTTP service using edge/.env"
	@echo "make edge-mock      Start the HTTP service with demo images"
	@echo "make edge-usb       Start USB camera dashboard at http://<host-ip>:8001/"
	@echo "make demo-images    Regenerate deterministic demo JPEGs on the laptop"
	@echo "make edge-capture   Save a JPEG from the configured camera"
	@echo "make edge-preview   Save an aspect-preserving preview JPEG"
	@echo "make edge-capture-test  Save ten consecutive full-resolution captures"
	@echo "make edge-verify-quality EDGE_URL=http://<pi-ip>:8001  Verify deployed mock quality checks"
	@echo "make edge-verify-reliability EDGE_URL=http://<pi-ip>:8001 CAPTURES=100  Run mock endurance/busy checks"
	@echo "make edge-verify-grading EDGE_URL=http://<pi-ip>:8001 GRADING_CAPTURES=30  Check local OMR and timing"
	@echo "make edge-verify-persistence EDGE_URL=http://<pi-ip>:8001  Save and verify synthetic offline records"
	@echo "make edge-verify-students EDGE_URL=http://<pi-ip>:8001  Verify roster/import/review/progress APIs"
	@echo "make edge-verify-papers EDGE_URL=http://<pi-ip>:8002  Verify downloaded PDFs with virtual multi-page scans"
	@echo "make edge-display-test      Run ST7789 SPI display diagnostic test"
	@echo "make edge-peripherals-test  Run buzzer, LED, lighting, and display self-test"
	@echo "make edge-seed              Seed idempotent exhibition demo data locally"
	@echo "make supabase-push          Push SQL migrations to the linked Supabase project"
	@echo "make backend-setup          Install locked backend heavy-AI dependencies"
	@echo "make backend                Start the FastAPI heavy-AI service on port 7860"
	@echo "make backend-check          Run ruff lint and format checks on backend/"
	@echo "make backend-test           Run backend pytest suite"
	@echo "make exam-template  Generate printable A4 PDF/PNG and synthetic grading fixtures"
	@echo "make training-setup  Install lightweight dataset tools in notebooks/ (no neural packages)"
	@echo "make training-data   Generate synthetic rubric answers and OCR line images"
	@echo "make training-audit  Audit generated labels, files, lineage and split separation"
	@echo "make training-test   Run dataset and metric acceptance tests"
	@echo "make training-package  Build audited dataset and Colab training ZIPs"
	@echo "make check          Run Python lint, format, and environment checks"
	@echo "make test           Run camera, HTTP, image quality, and environment checks"

edge-setup:
	cd edge && $(UV) sync --locked

edge-setup-gpio:
	cd edge && $(UV) sync --locked --extra gpio

edge-check:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.check

edge-check-pi:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.check --require-camera-tools

edge:
	cd edge && $(UV) run --locked --no-sync python -m edge_node

edge-mock:
	cd edge && MOCK_CAMERA=true $(UV) run --locked --no-sync python -m edge_node

.PHONY: edge-usb edge-display-test edge-peripherals-test
edge-usb:
	cd edge && MOCK_CAMERA=false CAMERA_BACKEND=usb $(UV) run --locked --no-sync python -m edge_node

edge-display-test:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.display_test $(DISPLAY_TEST_ARGS)

edge-peripherals-test:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.peripherals_test $(PERIPHERALS_TEST_ARGS)

demo-images:
	cd edge && $(UV) run --locked --no-sync python ../templates/generate_demo_images.py

edge-capture:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.camera

edge-preview:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.camera --preview

edge-capture-test:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.camera --count 10

edge-verify-quality:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.verify_quality --url "$(EDGE_URL)"

edge-verify-reliability:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.verify_reliability --url "$(EDGE_URL)" --captures "$(CAPTURES)"

edge-verify-grading:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.verify_grading --url "$(EDGE_URL)" --captures "$(GRADING_CAPTURES)"

edge-verify-persistence:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.verify_persistence --url "$(EDGE_URL)"

edge-verify-students:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.verify_students --url "$(EDGE_URL)"

.PHONY: edge-verify-papers
edge-verify-papers:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.verify_papers --url "$(EDGE_URL)"

exam-template:
	cd edge && $(UV) run --locked --group print python ../templates/generate_exam.py

check:
	cd edge && $(UV) run --locked --no-sync ruff check . ../templates/*.py
	cd edge && $(UV) run --locked --no-sync ruff format --check . ../templates/*.py
	$(MAKE) edge-check

test: edge-check
	cd edge && $(UV) run --locked --no-sync python -m unittest discover -s tests -v

.PHONY: test-camera-ui supabase-push backend-setup backend backend-check backend-test edge-seed frontend-install frontend-dev frontend-build frontend-test
test-camera-ui:
	node --test edge/tests/test_camera_view.mjs

edge-seed:
	cd edge && $(UV) run --locked --no-sync python -m edge_node.seed_demo

supabase-push:
	supabase db push

backend-setup:
	cd backend && $(UV) sync --locked

backend:
	cd backend && $(UV) run --locked --no-sync uvicorn app.main:app --host 0.0.0.0 --port 7860

backend-check:
	cd backend && $(UV) run --locked --no-sync ruff check .

frontend-install:
	cd frontend && npm install

frontend-dev:
	cd frontend && npm run dev

frontend-build:
	cd frontend && npm run build

frontend-test:
	cd frontend && npm test
	cd backend && $(UV) run --locked --no-sync ruff format --check .

backend-test:
	cd backend && $(UV) run --locked --no-sync pytest -v

.PHONY: training-setup training-data training-audit training-test training-package
training-setup:
	cd notebooks && $(UV) sync --locked

training-data:
	cd notebooks && $(UV) run --locked --no-sync python -m cap_training.generate

training-audit:
	cd notebooks && $(UV) run --locked --no-sync python -m cap_training.audit output/stem-synthetic-v1

training-test:
	cd notebooks && $(UV) run --locked --extra test python -m unittest discover -s tests -v

training-package:
	cd notebooks && $(UV) run --locked --no-sync python -m cap_training.build_notebooks
	cd notebooks && $(UV) run --locked --no-sync python -m cap_training.package


.PHONY: edge-test-cloud-sync
edge-test-cloud-sync:
	cd edge && $(UV) run --locked --no-sync python -m unittest discover -s tests -p test_sync.py -v
	cd edge && $(UV) run --locked --no-sync python -m unittest discover -s tests -p test_cloud_bridge.py -v
