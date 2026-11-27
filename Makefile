# company-brain-lite. Needs Docker (with compose) and python3. Override ports: make demo ORBITAL_PORT=9122
-include .env   # ports or a path token saved by the setup skill
ORBITAL_PORT ?= 9022
MCP_PORT ?= 9024
export ORBITAL_PORT MCP_PORT

.PHONY: demo mine check-data up smoke apps logs test down clean

demo: up smoke ## start everything, then ask one joined question

mine: ## check and start the local brain, then wait for a joined answer
	python3 scripts/check_data.py data/mine
	@site="$$($(DEMO_COMPOSE) ps --all --quiet demo)" && if [ -n "$$site" ]; then \
		echo "Run make demo-site-down before switching the feeds to personal data."; exit 1; fi
	BRAIN_DATA=./data/mine FEEDS_USER="$$(id -u):$$(id -g)" docker compose up -d
	python3 scripts/smoke.py --mine

DIR ?= data/mine
export DIR
check-data: ## validate the JSON files and check links between sources
	python3 scripts/check_data.py "$$DIR"

up:
	docker compose up -d

smoke: ## ask the joined question through the MCP bridge (waits for Orbital to finish starting)
	python3 scripts/smoke.py

apps: ## print the local URLs for the two example apps (direct mode)
	@echo "Today:        file://$(CURDIR)/apps/today.html?direct=http://localhost:$(MCP_PORT)"
	@echo "Who is this?: file://$(CURDIR)/apps/who-is-this.html?direct=http://localhost:$(MCP_PORT)&q=priya"

logs: ## watch Orbital call the three sources
	docker compose logs -f feeds

test: ## unit tests for the feeds and the MCP bridge (no Docker)
	python3 -m unittest discover -s tests

down:
	docker compose down

clean: ## stop and drop Orbital's database volume too
	docker compose down -v

DEMO_COMPOSE = BRAIN_DATA=./feeds/data docker compose -f docker-compose.yml -f demo/compose.demo.yml

.PHONY: demo-site demo-site-down
demo-site: ## start the browser demo and wait for Orbital to answer
	$(DEMO_COMPOSE) up -d --wait --wait-timeout 300
	@address="$$($(DEMO_COMPOSE) port demo 9030)" && python3 scripts/wait_demo.py "http://$$address"

demo-site-down:
	$(DEMO_COMPOSE) down
