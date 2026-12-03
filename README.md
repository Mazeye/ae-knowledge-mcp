# ae-knowledge-mcp

A lightweight, **read-only** knowledge-base MCP server for ThinkingData: TE (ThinkingEngine analytics), AE (ThinkingAI Agentic Engine), every client/server SDK, LogBus2 / DataX / RESTful ingestion, A/B experiment methodology, industry tracking-plan templates and a four-language glossary.

Any MCP client (Claude Code, Claude Desktop, Cursor, custom agents on any LLM) can connect and answer product questions with citations. It does **not** operate the AE engine, so it needs no AE host, login or token. Use `ae-cli` for that.

## What is inside

| Source | Content | Languages |
|---|---|---|
| `thinkingai-docs` | Official docs: product manual (latest version) and integration / SDK guides from docs.thinkingai.cn (zh) and docs.thinkingai.io (en/ja/ko), crawled at build time | zh-CN, en-US, ja-JP, ko-KR |
| `docs-v2` | Legacy docs-v2.thinkingdata.io. **Disabled**: since 2026-10 its catalog no longer has the SDK guides; superseded by `thinkingai-docs` | zh-CN, en-US, ja-JP, ko-KR |
| `ae-cli` | Pure-knowledge parts of [ThinkingAIAgenticEngine/ae-cli](https://github.com/ThinkingAIAgenticEngine/ae-cli): SDK FAQs, LogBus2 guide, A/B design & diagnosis playbooks, tracking-plan mapping tables, 20 industry tracking-plan templates, analysis model contracts | zh / en / mixed |
| `scenario-skills` | [ThinkingAIAgenticEngine/scenario-skills](https://github.com/ThinkingAIAgenticEngine/scenario-skills) business-scenario skills (`release/6.1`) | zh / en |
| `apps-glossary` | docs.apps.thinkingai.io glossary API (600+ terms) merged with ae-cli terminology rulings and `data/glossary_overrides.yaml` | zh, en, ja, ko |
| `apps-docs-ko` | docs.apps.thinkingai.io `llms-full.txt` | ko-KR |
| `tp-mcp` | MIT third-party knowledge: `wdd817/thinkingdata-mcp` Open API endpoint catalog, `thinkingai-taxonomy-mcp` and `thinkingai-analytics-mcp` knowledge modules | ko / en |

### Chinese is the source of truth

The product is developed in China: zh-CN docs are written first, terminology is unified there, and the other
languages are translated afterwards. The knowledge base encodes that directly:

- At build time every zh-CN official-docs page records a translation-status table for en-US / ja-JP / ko-KR
  (`current`, `stale by N days`, `missing`); translated pages point back to their authoritative zh-CN page.
  The docs site publishes no per-page update time, so freshness is estimated from each Markdown file's HTTP
  `Last-Modified` (a translation more than a day older than its zh page is stale); a "translation" that is a verbatim
  copy of the zh page counts as missing.
- At query time a non-Chinese question is answered from that language's pages first; where the translation is
  missing or stale the zh-CN page is served instead (no language penalty) and the hit says so
  (`served_lang`, `requested_lang`, `reason`). A stale translation is always accompanied by its zh-CN page
  (`authoritative: true`).
- The server instructions tell the model to rely on zh-CN content in those cases, answer in the user's language and
  mention that the edition is not yet synchronised.
- Glossary entries are anchored on the Chinese term; other languages are its translations.
- `knowledge_stats().translation_coverage` reports, per language, how many zh-CN pages are translated, stale or
  missing — a direct view of the localisation backlog.

Everything is indexed into one SQLite database (`FTS5` trigram, no embeddings, no API keys) that is baked into the Docker image. Runtime is fully offline.

## Tools

| Tool | Purpose |
|---|---|
| `search_knowledge(query, lang?, source?, version?, limit)` | Ranked hits with snippets, `match_mode` (and / and+or / like) and glossary expansions |
| `read_document(doc_id, section?, max_chars)` | Full Markdown with a citation header; `doc_id` also accepts an official-docs page name such as `event_analytics` |
| `list_topics(source?, lang?, parent?)` | Browse the table of contents |
| `lookup_term(term)` | Four-language glossary with usage rulings |
| `sdk_guide(platform, topic?, lang?)` | SDK / ingestion-tool shortcut (android, ios, unity, java, logbus2, …) |
| `knowledge_stats()` | Sources, licenses, provenance, counts, build time |

Resources: `knowledge://index`, `knowledge://docs/{doc_id}`. Health: `GET /health`.

## Run with Docker

```bash
docker build -t ae-knowledge-mcp:local .          # crawls + indexes during the build (a few minutes)
docker run -d --name aek -p 8000:8000 ae-knowledge-mcp:local
curl -s localhost:8000/health
```

Connect a client:

```bash
# Claude Code
claude mcp add --transport http ae-knowledge http://localhost:8000/mcp
```

```json
// Cursor / Claude Desktop (HTTP)
{ "mcpServers": { "ae-knowledge": { "url": "http://localhost:8000/mcp" } } }

// Claude Desktop (stdio, no port)
{ "mcpServers": { "ae-knowledge": { "command": "docker",
    "args": ["run", "-i", "--rm", "ae-knowledge-mcp:local", "serve", "--transport", "stdio"] } } }
```

Environment variables: `AEK_DB_PATH`, `AEK_TRANSPORT` (`streamable-http` | `stdio`), `AEK_HOST`, `AEK_PORT`, `AEK_LOG_LEVEL`, `AEK_ALLOWED_HOSTS` (comma-separated; enables DNS-rebinding protection when set).

## Run locally

```bash
uv sync
uv run ae-knowledge-mcp build --config sources.yaml --out data/knowledge.db   # needs git, node (for tp-mcp) and network
uv run ae-knowledge-mcp stats
uv run ae-knowledge-mcp search "事件分析怎么配置指标"
uv run ae-knowledge-mcp eval --questions data/golden_questions.yaml
uv run ae-knowledge-mcp serve --transport stdio
uv run ae-knowledge-mcp serve --transport streamable-http --port 8000
```

`build` is incremental: official-docs pages use conditional GET (ETag), so only changed pages are downloaded; git sources are shallow-cloned once, npm tarballs are cached. `--only thinkingai-docs,ae-cli` builds a subset; `--offline` / `--skip-fetch` reuse the cache.

## Scheduled sync (CI)

`.github/workflows/sync-knowledge.yml` re-crawls every source daily at 18:37 UTC (02:37 Asia/Shanghai; GitHub may start scheduled runs late), on manual
dispatch, and on pushes to `main` that touch code or config. It runs the tests, builds the image with a fresh crawl
(`AEK_SYNC_STAMP` busts the layer cache), and with `AEK_STRICT=1` fails if the golden-question eval drops below 90%
or `scripts/check_manifest.py` finds a collapsed source. It then smoke-tests `/health` and pushes
`ghcr.io/<owner>/ae-knowledge-mcp:latest`, `:YYYYMMDD` and `:sha-<commit>`. Pick up a new index with
`docker pull … && docker restart`, or by recreating the container.

## Configuration

`sources.yaml` declares every source (enabled, priority, license, repo/url, include/exclude globs). For development you can point the `ae-cli` source at a local install:

```yaml
  ae-cli:
    local_path: /opt/homebrew/lib/node_modules/@thinkingai/ae-cli
    extra_skills_dir: ~/.agents/skills
```

`data/glossary_overrides.yaml` holds hand-curated terminology rulings (they win over API and SKILL.md rows) and also drives query-time synonym expansion, which is how short Chinese terms such as 留存 reach the English, Japanese and Korean editions.

## Licensing notes

The manifest (`knowledge_stats`, `data/manifest.json`) records license and provenance per source. docs.thinkingai.cn/.io and docs.apps content is ThinkingData product documentation; ae-cli declares MIT in `package.json` but the repository has no LICENSE file; scenario-skills declares no license; the three third-party sources are MIT. Review before publishing the image publicly.

## Development

```bash
uv run pytest -q
uv run ruff check src tests
```
