# Open Source Engineering Lab

Dipjyoti Metia's maintained open-source projects: AI agents, API and MCP tooling, load testing and distributed systems.

**[Browse the catalogue](https://dipjyotimetia.github.io/repo-index/)** · [Portfolio](https://dipjyoti.dev/) · [JSON](docs/catalog.json) · [llms.txt](docs/llms.txt)

## AI agents

| Project | What it does | Built with | Status | Latest tag |
| --- | --- | --- | --- | --- |
| [**agent-knowledge-factory**](https://github.com/dipjyotimetia/agent-knowledge-factory)<br>[Docs](https://dipjyotimetia.github.io/agent-knowledge-factory/) | Serves approved knowledge to coding and testing agents, and turns the gaps they report into reviewed fixes. | Go, PostgreSQL, pgvector, Temporal, MCP | research | [![Latest tag of agent-knowledge-factory](https://img.shields.io/github/v/tag/dipjyotimetia/agent-knowledge-factory?sort=semver&label=&color=1f6f5c)](https://github.com/dipjyotimetia/agent-knowledge-factory/tags) |
| [**nightporter**](https://github.com/dipjyotimetia/nightporter)<br>[Docs](https://dipjyotimetia.github.io/nightporter/) | Self-hosted personal agent that runs around the clock, with sandboxed commands and human approvals. | TypeScript, Bun, SQLite, Docker, MCP | experimental | [![Latest tag of nightporter](https://img.shields.io/github/v/tag/dipjyotimetia/nightporter?sort=semver&label=&color=1f6f5c)](https://github.com/dipjyotimetia/nightporter/tags) |
| [**deep-agent-action**](https://github.com/dipjyotimetia/deep-agent-action)<br>[Docs](https://dipjyoti.dev/projects/deep-agent-action/) | GitHub Action that takes an issue or PR comment, plans and edits the code, runs your tools and opens a pull request. | TypeScript, Bun, GitHub Actions, Deep Agents | active | [![Latest tag of deep-agent-action](https://img.shields.io/github/v/tag/dipjyotimetia/deep-agent-action?sort=semver&label=&color=1f6f5c)](https://github.com/dipjyotimetia/deep-agent-action/tags) |

## API & MCP tooling

| Project | What it does | Built with | Status | Latest tag |
| --- | --- | --- | --- | --- |
| [**kafka-avro-mcp**](https://github.com/dipjyotimetia/kafka-avro-mcp) | Generates fixed-topic MCP producer tools in Go from Avro event contracts. | Go, Kafka, Avro, MCP | active | [![Latest tag of kafka-avro-mcp](https://img.shields.io/github/v/tag/dipjyotimetia/kafka-avro-mcp?sort=semver&label=&color=1f6f5c)](https://github.com/dipjyotimetia/kafka-avro-mcp/tags) |
| [**openapi-go-mcp**](https://github.com/dipjyotimetia/openapi-go-mcp)<br>[Docs](https://dipjyoti.dev/projects/openapi-go-mcp/) | Generates a Go MCP server from an OpenAPI 3.x or Swagger 2.0 specification. | Go, OpenAPI, MCP | active | [![Latest tag of openapi-go-mcp](https://img.shields.io/github/v/tag/dipjyotimetia/openapi-go-mcp?sort=semver&label=&color=1f6f5c)](https://github.com/dipjyotimetia/openapi-go-mcp/tags) |
| [**restura**](https://github.com/dipjyotimetia/restura)<br>[Docs](https://docs.restura.dev/) | API client for REST, GraphQL, gRPC, streaming and MCP that runs on desktop, in the browser or self-hosted. | TypeScript, React, Electron, Cloudflare Workers, gRPC, MCP | active | [![Latest tag of restura](https://img.shields.io/github/v/tag/dipjyotimetia/restura?sort=semver&label=&color=1f6f5c)](https://github.com/dipjyotimetia/restura/tags) |

## Performance & reliability

| Project | What it does | Built with | Status | Latest tag |
| --- | --- | --- | --- | --- |
| [**typhon**](https://github.com/dipjyotimetia/typhon)<br>[Docs](https://dipjyotimetia.github.io/typhon/) | Load testing for multi-step journeys, with separate verdicts on the service and on the load generator. | Go, HTTP, gRPC, WebSocket, Kafka | experimental | [![Latest tag of typhon](https://img.shields.io/github/v/tag/dipjyotimetia/typhon?sort=semver&label=&color=1f6f5c)](https://github.com/dipjyotimetia/typhon/tags) |

## Distributed systems

| Project | What it does | Built with | Status | Latest tag |
| --- | --- | --- | --- | --- |
| [**distributed-systems**](https://github.com/dipjyotimetia/distributed-systems)<br>[Docs](https://dipjyotimetia.github.io/distributed-systems/) | Synthetic multi-language banking system for studying event flows, distributed failures and recovery. | Kafka, Temporal, PostgreSQL, Kubernetes, OpenTelemetry, gRPC | research | [![Latest tag of distributed-systems](https://img.shields.io/github/v/tag/dipjyotimetia/distributed-systems?sort=semver&label=&color=1f6f5c)](https://github.com/dipjyotimetia/distributed-systems/tags) |
| [**pubsub-emulator**](https://github.com/dipjyotimetia/pubsub-emulator) | Local Google Cloud Pub/Sub emulator with a web dashboard; needs no cloud credentials. | Go, Pub/Sub, Docker | maintained | [![Latest tag of pubsub-emulator](https://img.shields.io/github/v/tag/dipjyotimetia/pubsub-emulator?sort=semver&label=&color=1f6f5c)](https://github.com/dipjyotimetia/pubsub-emulator/tags) |

Status is an editorial label, not a promise of support. Tag badges are read live from each repository. The banking system and its data are synthetic.

## How it is maintained

![Four diagrams. One: the hand-picked catalogue is refreshed weekly with public GitHub data, you merge the pull request, and the README and website update. Two: a failed dependency update goes through plan, propose, verify and publish, and you merge the fix. Three: a security alert goes through the same four jobs and ends in a new pull request that you merge. Four: a rejected fix or a failing test stops the flow and nothing is pushed.](docs/assets/architecture.png)

[Watch the animated version](docs/assets/architecture.gif) (3 MB, 24 seconds).

- **Dependencies:** Renovate opens the update pull requests, using the [shared preset](default.json) in this repository.
- **Repairs:** when an update fails its checks, Claude Code or Codex can propose a fix, using a subscription instead of a metered API key. This is off until a credential is added. Code checks every patch, tests run without credentials, and only a person merges.
- **Security alerts:** Dependabot and code scanning alerts in these repositories can be fixed the same way, as pull requests for review. This is also off by default.
- **This page:** the README and the site are generated from [`catalog/projects.json`](catalog/projects.json). Tag badges in the README are live; release and licence data on the site is refreshed weekly through a pull request.

See the [maintenance guide](docs/maintenance.md) and [CONTRIBUTING.md](CONTRIBUTING.md).
