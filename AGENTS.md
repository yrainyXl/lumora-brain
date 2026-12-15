# Agent handoff

Read README.md, docs/AGENTX.md and docs/EVIDENCE.md before implementation. AgentX owns independent research, validation and decision-layer development. The maintainer owns deployment. Work in a branch and return a PR or commit, experiment results and migration notes. Do not deploy, use production credentials, access live data or depend on DSH.

Keep API compatibility with the SwiftUI client. Preserve original Markdown, evidence links and local-only fallback. Keep synthetic evaluation fixtures separate from application data. Preserve historical results under research/round1 through round3. Run experiments in a fresh copy. No real user data in the public repository.

If Notion is explicitly needed, use Notion MCP only. Do not use browser automation or other APIs as fallback. None of the baseline tests require Notion.
