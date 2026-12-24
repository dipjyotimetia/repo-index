# Open Source Engineering Lab

${intro}

**[Browse the catalogue](${site})** · [Portfolio](https://dipjyoti.dev/) · [JSON](docs/catalog.json) · [llms.txt](docs/llms.txt)

${tables}
Status is an editorial label, not a promise of support. Tag badges are read live from each repository. The banking system and its data are synthetic.

## How it is maintained

![Four diagrams. One: the hand-picked catalogue is refreshed weekly with public GitHub data, you merge the pull request, and the README and website update. Two: a failed dependency update goes through plan, propose, verify and publish, and you merge the fix. Three: a security alert goes through the same four jobs and ends in a new pull request that you merge. Four: a rejected fix or a failing test stops the flow and nothing is pushed.](docs/assets/architecture.png)

[Watch the animated version](docs/assets/architecture.gif) (3 MB, 24 seconds).

- **Dependencies:** Renovate opens the update pull requests, using the [shared preset](default.json) in this repository.
- **Repairs:** when an update fails its checks, Claude Code or Codex can propose a fix, using a subscription instead of a metered API key. This is off until a credential is added. Code checks every patch, tests run without credentials, and only a person merges.
- **Security alerts:** Dependabot and code scanning alerts in these repositories can be fixed the same way, as pull requests for review. This is also off by default.
- **This page:** the README and the site are generated from [`catalog/projects.json`](catalog/projects.json). Tag badges in the README are live; release and licence data on the site is refreshed weekly through a pull request.

See the [maintenance guide](docs/maintenance.md) and [CONTRIBUTING.md](CONTRIBUTING.md).
