---
name: mcp-builder
description: Build MCP (Model Context Protocol) servers that expose an API to LLMs through well-designed tools. Use when creating or extending an MCP server in Python (FastMCP) or TypeScript (MCP SDK).
---
# MCP Server Development

Goal: an MCP server that lets an LLM accomplish real tasks reliably. Tool quality matters more than endpoint count.

## Phase 1 — Research and plan
- Read the target API docs: auth, pagination, data model, rate limits. Use `web_fetch` / `web_search`.
- Study the MCP spec: start at `https://modelcontextprotocol.io/sitemap.xml`, then fetch pages with a `.md` suffix.
- Stack: **TypeScript** (recommended; strong SDK, models write it well) or **Python/FastMCP**. Transport: **Streamable HTTP** for remote servers (stateless JSON), **stdio** for local ones.
- Plan tools: prefer comprehensive API coverage, and add workflow tools only when one task needs several calls. Use consistent prefixes (`github_create_issue`, `github_list_repos`) and action-oriented names.
- Descriptions should be concise but complete; return focused data, not raw dumps.

## Phase 2 — Implement
- Shared client: authentication, error handling, response formatting, pagination.
- Input schema with Zod (TS) or Pydantic (Python); include constraints, descriptions and examples.
- Define `outputSchema` where useful; return `structuredContent` (TS SDK) plus text content.
- Annotations: `readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`.
- Error messages must tell the agent what to do next; never leak stack traces.
- Use async I/O, support pagination, and cap result sizes.

## Phase 3 — Review and test
- No duplicated code, consistent error handling, full type coverage, clear descriptions.
- TypeScript: `npm run build`. Python: `python -m py_compile server.py`.
- Test with the MCP Inspector: `npx @modelcontextprotocol/inspector`.

## Phase 4 — Evaluations
Write a small XML set (5-10) of realistic, read-only, independently verifiable questions. Solve each yourself first; answers must be stable strings.

```xml
<evaluation><qa_pair><question>...</question><answer>...</answer></qa_pair></evaluation>
```

## Reference files (mounted read-only)

Detailed guides live in the sandbox at `/app/skills/mcp-builder/reference/`:
- `mcp_best_practices.md` — naming, response format, pagination, security
- `node_mcp_server.md` — TypeScript project setup and patterns
- `python_mcp_server.md` — FastMCP patterns

Read only the part you need, e.g. `run_code(action="run_code", code="print(open('/app/skills/mcp-builder/reference/node_mcp_server.md').read())", temp=True)`.

## Checklist
- [ ] Each tool has a clear name, description, typed schema and actionable errors
- [ ] List endpoints paginate and filter
- [ ] Server survives bad input and API failure without crashing
- [ ] At least one end-to-end test per tool
