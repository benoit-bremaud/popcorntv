.PHONY: help lint-docker scan-docker-config scan-docker-image staging-up check-not-found staging-down staging-logs staging-reset

help: ## List targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "%-20s %s\n", $$1, $$2}'

# Hadolint runs from its official image pinned by digest — single source of truth
# for local runs and CI (the workflow calls this target). Bump tag + digest together.
HADOLINT_IMAGE := ghcr.io/hadolint/hadolint:v2.15.1@sha256:32dac94127fd60b7b7e3fbfc65e1383b9b5e25c9bfd7b8536de7a539fe68a12d
HADOLINT_FILES ?= Dockerfile deploy/local-discovery/prowlarr.Dockerfile deploy/local-discovery/radarr.Dockerfile deploy/local-discovery/ingress.Dockerfile deploy/local-retrieval/gluetun.Dockerfile deploy/local-retrieval/client.Dockerfile

# The Hadolint image has no ENTRYPOINT (only CMD ["/bin/hadolint", "-"]), so
# the `hadolint ...` arguments below replace that CMD — they are not appended.
lint-docker: ## Lint the Dockerfiles with Hadolint (policy in .hadolint.yaml)
	@for f in $(HADOLINT_FILES); do \
		echo "[hadolint] $$f"; \
		docker run --rm -v "$(CURDIR)":/repo:ro -w /repo "$(HADOLINT_IMAGE)" \
			hadolint --config .hadolint.yaml "$$f" || exit 1; \
	done

# Trivy from its official image pinned by digest (not trivy-action).
TRIVY_IMAGE := aquasec/trivy:0.76.0@sha256:2416d1f74045b57274df1a340eee6b510cacd73c66a6ccb8da092b117eb7d222
TRIVY_CACHE ?= $(HOME)/.cache/trivy
TRIVY_FORMAT ?= table
TRIVY_EXIT ?= 1
TRIVY_OUTPUT ?=
# The installed copy under /opt is read-only, so its caller names another report folder.
TRIVY_OUT ?= $(CURDIR)/.trivy
TRIVY_RUN = docker run --rm --user "$$(id -u):$$(id -g)" -v "$(CURDIR)":/repo:ro -v "$(TRIVY_CACHE)":/cache -v "$(TRIVY_OUT)":/out -w /repo

scan-docker-config: ## Trivy misconfiguration scan of the Dockerfiles
	@mkdir -p "$(TRIVY_CACHE)" "$(TRIVY_OUT)"
	$(TRIVY_RUN) -e TRIVY_MISCONFIG_SCANNERS=dockerfile "$(TRIVY_IMAGE)" \
		config --cache-dir /cache --severity HIGH,CRITICAL --exit-code 1 --ignorefile .trivyignore.yaml --skip-dirs .claude --skip-dirs .codex --skip-dirs .agents .

# No --ignore-unfixed (#110, audit SA-03): unfixed CVEs block too, unless accepted in
# .trivyignore.yaml with an expiry, so a new unfixed Critical cannot hide.
scan-docker-image: ## Trivy vulnerability scan: make scan-docker-image IMAGE=name:tag
scan-docker-image scan-discovery-prowlarr:
	@test -n "$(IMAGE)" || { echo "usage: make scan-docker-image IMAGE=name:tag"; exit 2; }
	@mkdir -p "$(TRIVY_CACHE)" "$(TRIVY_OUT)"
	$(TRIVY_RUN) --group-add "$$(stat -c %g /var/run/docker.sock)" -v /var/run/docker.sock:/var/run/docker.sock "$(TRIVY_IMAGE)" \
		image --cache-dir /cache --severity HIGH,CRITICAL --scanners vuln \
		--ignorefile $(if $(filter scan-discovery-prowlarr,$@),deploy/local-discovery/.trivyignore.yaml,.trivyignore.yaml) --exit-code "$(TRIVY_EXIT)" --format "$(TRIVY_FORMAT)" \
		$(if $(TRIVY_OUTPUT),--output "/out/$(TRIVY_OUTPUT)") "$(IMAGE)"

# scan-discovery-prowlarr is the same scan with the local discovery exception (#551). The
# controller verifies the pinned base; this check only binds the tag, the image ID and amd64.
.PHONY: scan-discovery-prowlarr check-discovery-prowlarr
scan-discovery-prowlarr: check-discovery-prowlarr
check-discovery-prowlarr:
	@case "$(DISCOVERY_TAG)" in popcorntv-prowlarr:*) ;; \
		*) echo "refused: DISCOVERY_TAG is not a local discovery Prowlarr tag"; exit 2 ;; esac
	@test "$$(docker image inspect --format '{{.Id}} {{.Architecture}}' "$(DISCOVERY_TAG)")" = "$(IMAGE) amd64" \
		|| { echo "refused: DISCOVERY_TAG is not the amd64 image given as IMAGE"; exit 2; }

.PHONY: scan-source-security gate-sbom

scan-source-security: ## Scan tracked source/dependencies with the existing pinned Trivy engine
	@mkdir -p "$(TRIVY_CACHE)" "$(TRIVY_OUT)"
	$(TRIVY_RUN) "$(TRIVY_IMAGE)" fs --cache-dir /cache --severity HIGH,CRITICAL --scanners vuln,misconfig --ignorefile .trivyignore.yaml --exit-code 1 --skip-dirs node_modules --skip-dirs .git --skip-dirs data --skip-dirs media --skip-dirs .claude --skip-dirs .codex --skip-dirs .agents .

gate-sbom: ## Emit a current-head image SBOM outside the tracked worktree
	@test -n "$(IMAGE)" || { echo "usage: make gate-sbom IMAGE=name:tag"; exit 2; }
	@mkdir -p "$(TRIVY_CACHE)" "$(TRIVY_OUT)"
	$(TRIVY_RUN) --group-add "$$(stat -c %g /var/run/docker.sock)" -v /var/run/docker.sock:/var/run/docker.sock "$(TRIVY_IMAGE)" image --cache-dir /cache --format spdx-json --output /out/gate-sbom.spdx.json "$(IMAGE)"

# Local staging (#204): the production image of HEAD run like on the Pi, on
# https://localhost:8443, for QA passes before a Pi deploy. The build context is
# `git archive HEAD`, so uncommitted changes never end up under HEAD's tag.
STAGING_TAG = popcorntv:staging-$$(git rev-parse --short HEAD)
STAGING_COMPOSE = POPCORNTV_VERSION=staging-$$(git rev-parse --short HEAD) docker compose -f deploy/staging/compose.yml

staging-up: ## Build HEAD's production image and start local staging (needs .env.staging)
	@test -f .env.staging || { echo "copy .env.staging.example to .env.staging first"; exit 2; }
	@mkdir -p media
	git archive --format=tar HEAD | docker build --label org.opencontainers.image.revision=$$(git rev-parse HEAD) \
		--build-arg APP_VERSION=$$(git describe --tags --always HEAD) \
		--build-arg APT_UPGRADE_DATE=$$(date -u +%F) -t $(STAGING_TAG) -
	$(STAGING_COMPOSE) up -d --wait

check-not-found: ## Replay the not-found matrix (#177) against local staging
	scripts/not-found-check.sh https://localhost:8443

staging-logs: ## Follow the local staging logs
	$(STAGING_COMPOSE) logs -f

staging-down: ## Stop local staging, keep its data
	$(STAGING_COMPOSE) down

staging-reset: ## Stop local staging, delete its data volumes and older staging images
	$(STAGING_COMPOSE) down -v
	@docker images --format '{{.Repository}}:{{.Tag}}' 'popcorntv:staging-*' \
		| grep -vx "$(STAGING_TAG)" | xargs -r docker rmi
