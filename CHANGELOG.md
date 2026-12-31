# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.0] - 2026-12-28

Initial public release.

### Added

- Alert ingestion from Grafana webhooks, with alert grouping and an
  LLM-driven multi-agent workflow for root-cause analysis (RCA).
- Web dashboard for engineers to review alerts, alert groups, and RCA
  results, including a Triage Journey view of the agent's reasoning.
- Runbook intelligence: automatic matching against known runbooks,
  Confluence-sourced runbook ingestion, and a pending-review workflow
  for new runbook drafts.
- Code-triage agent that investigates and proposes remediations against
  a connected GitHub repository.
- Diagnostic MCP server for read-only Kafka and PostgreSQL checks used
  during root-cause analysis.
- Langfuse integration for LLM call tracing.
- Support for multiple LLM providers: Azure OpenAI, AWS Bedrock, and
  Azure Anthropic.
- Full-stack, frontend-only, and backend-only Docker Compose workflows,
  driven by a single `Makefile`.
- GitHub Actions pipelines to build and publish container images to
  GHCR, including multi-platform (amd64/arm64) builds.
- Terraform-based demo environment and demo application (fault injector
  and hotel-reservation sample app) for end-to-end evaluation.
- Project governance and contribution documentation: `README.md`,
  `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, and
  `docs/ARCHITECTURE.md`.

### Changed

- Renamed the project from AI-SRE-Ops to CloudMax across documentation,
  build files, and package metadata.
- Renamed "Incident Intelligence" to "Runbook Intelligence" and moved it
  under Remediation Steps in the UI.
- Moved runbook review into a dedicated "Pending Review" tab inside
  Runbooks.

### Fixed

- Numerous reliability fixes across the ingestion pipeline, triage
  agents, CI/CD workflows, and demo environment provisioning accumulated
  during development; see the git history prior to this tag for details.

### Security

- Removed a committed `.env` file and an internal container registry
  hostname from the repository, and switched default image publishing
  to GHCR.
- Marked default credentials in Docker Compose files as local
  development only.

[Unreleased]: https://github.com/maplelabs/CloudMax/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/maplelabs/CloudMax/releases/tag/v1.0.0
