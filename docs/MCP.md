# Use your shelves from other AI apps (MCP)

The API is also a [Model Context Protocol](https://modelcontextprotocol.io) server.
Claude, ChatGPT, Gemini, Claude Code, Cursor or any MCP client can search a user's
shelves and ask questions over them. Answers go through the same pipeline as
the web chat: guard, relevance gate, review and citations.

This is also how a Claude, ChatGPT or Gemini subscription works with this app.
Those plans come with no API key to paste into "Your model key". Instead, the
user adds this server to their AI app, and that app's own model does the
talking while calling these tools.

```
https://<your-site>/api/mcp
```

The account page shows this address, with copy-paste setup steps, under
**Connect AI apps**. Connected apps are listed there too, each with a
Disconnect button.

It works the other way too: the agent can call other MCP servers' tools, such
as a web search, on shelves whose owners allow it. See
[Outside tools for the agent](#outside-tools-for-the-agent).

## Tools

| Tool | What it does | Notes |
| --- | --- | --- |
| `list_shelves` | The user's shelves, default first | |
| `search` | Passages matching a query → `{results: [{id, title, url, text}]}` | ChatGPT's search shape |
| `fetch` | One passage in full, with its neighbours | ChatGPT's fetch shape |
| `ask` | A cited answer from the documents, or a plain "not covered" | Counts as one message |
| `study` | Study material written by this server: quiz, solve, test, flashcards, summary, explain, plan, and for past exam papers exam, predict, mock | Counts as one message |
| `list_documents` | Documents on a shelf and their status | |
| `ingest_status` | Progress of an import | |
| `usage` | Allowances and what has been used | |
| `add_text` | Save text as a new document | Needs write access |
| `add_url` | Fetch a public page or file into a shelf | Needs write access |

Every tool takes an optional `shelf`, either a name or an id. Without it, the
tool uses the default shelf. Read tools are marked `readOnlyHint`, so clients
don't ask for confirmation on every search.

## Study prompts

Prompts are ready-made requests the *person* picks by name in their AI app;
the model never calls them on its own. In Claude Code they are slash commands
(`/mcp__rag__quiz` when the server was added as `rag`). Each one tells the
app's model to read the shelf through `search` and `fetch`, cite the document
behind every fact, and say what the documents don't cover instead of filling
it in.

| Prompt | Title | Arguments (all optional unless marked) |
| --- | --- | --- |
| `quiz` | Quiz me | `topic`, `questions` (8, up to 30), `difficulty`, `format`, `shelf` |
| `flashcards` | Make flashcards | `topic`, `count` (15, up to 50), `shelf` |
| `summary` | Summarize for study | `document`, `length` (short, medium, long), `shelf` |
| `study_plan` | Study plan | `days` (7), `goal`, `minutes` (30), `shelf` |
| `explain` | Explain a concept | `concept` (required), `level` (eli5, student, expert), `shelf` |

Arguments are listed in order. Claude Code takes them by position, so
`/mcp__rag__quiz photosynthesis 5 hard` asks five hard questions on the default
shelf. Without a `shelf`, the default shelf is used.

The quiz asks one question at a time and scores you at the end. Its `format` is
one of mcq, truefalse, fill, matching, ordering, short, long, calc, case or
mistake; without one the questions mix formats. Flashcards come as a table and
as `front;back` lines for Anki or Quizlet. A summary can be saved back to the
shelf with `add_text` when the connection may add documents.

The `study` tool is the other way round: this server writes the material, with
the same instructions the web chat's "/" commands use, and the app shows it.
It is the one to use for exams. On a shelf in exam mode, `exam` reports each
lecturer's pattern, `predict` gives the likely questions with reasons and a
confidence, and `mock` writes a complete new paper in a lecturer's style. `test`
writes one on the course itself, and `solve` sets problems on one topic. Their
questions are meant to be worked out on paper, with circuits, graphs and tables,
unless `style` says otherwise (`classical`, `past`, `mixed` or `mcq`). Every
solution is worked out twice before it is sent, which takes about ten seconds a
question, so a paper has four questions when `count` is left out: apps give up
on a tool that takes much longer. Marking answers needs the questions and the
answers in one conversation, so it is only in the web chat (`/mark`).

Getting a prompt does no work on the server: no search, no model call. The
app's model does the searching and writing, so a quiz written by someone's own
Claude or ChatGPT costs this server retrieval only, not a generated answer.

## Connecting

All three sign in the same way: the app registers itself (dynamic client
registration), sends you to this app's consent page, where you choose what it
may do, and gets you back. Each calls the server from its own cloud, so the
address must be reachable from the internet, and it must be pasted exactly as
the account page shows it: the app checks that the server names that same
address.

### Claude (claude.ai, Claude Desktop)

Go to **Customize → Connectors**, choose **Add → Add custom connector** and
paste the address. If Claude asks how to sign in, choose **Automatic
registration (DCR)**. This server doesn't offer Claude's own client (CIMD) yet,
and sign-in settings can't be changed once the connector is added.

Free plans can add one custom connector; Pro, Max, Team and Enterprise more. On
Team and Enterprise an owner adds it under **Organization settings →
Connectors**, then each member connects with their own account. Claude's return
address is `https://claude.ai/api/mcp/auth_callback`.

### ChatGPT

Go to **Plugins**, choose **+**, then **Add custom MCP server**. Name it, paste
the address under **Connection**, choose **OAuth**, and create it. Developer
mode is no longer needed. OpenAI offers custom MCP servers to **Business** and
**Enterprise/Edu** workspaces, on the web; on Business, only admins and owners
can add one. Deep research and company knowledge use the `search` and `fetch`
tools, which follow ChatGPT's shapes.

Creating the plugin only connects it: **install** it as well, then start a
**new chat** and turn it on there. A chat that was open before the install does
not see it, and ChatGPT answers that the plugin is not active or its runtime has
not started. On the server side the connection looks complete either way
(registration, consent, token, `tools/list`), so check these two steps first.
Every tool advertises `_meta.securitySchemes` (OAuth, with the scopes it needs)
and plain JSON schemas, which is what ChatGPT reads.

### Gemini

On **gemini.google.com**, go to **Settings → Connected Apps** (on some accounts
**Personal Intelligence → Connected Apps**) and choose **Add a custom app**
under *Custom apps*. Paste the address, choose **Next**, and sign in. Custom
apps are added on the web only; once added they work in the mobile app too.
Google requires a personal Google account (not work or school), age 18 or
over, the US, English, and **History** turned on.

### Claude Code

```bash
claude mcp add --transport http rag https://<your-site>/api/mcp
# then, in a session: /mcp → rag → sign in in the browser
```

Or skip the browser with an API key from the account page:

```bash
claude mcp add --transport http rag https://<your-site>/api/mcp \
  --header "Authorization: Bearer grk_..."
```

### Cursor and other clients

Any client that can send a header can use an API key:

```json
{
  "mcpServers": {
    "rag": {
      "url": "https://<your-site>/api/mcp",
      "headers": { "Authorization": "Bearer grk_..." }
    }
  }
}
```

Clients that support MCP's OAuth flow can omit the header and sign in.

### By hand

The endpoint is stateless and answers each POST with plain JSON:

```bash
curl -s https://<your-site>/api/mcp \
  -H "Authorization: Bearer grk_..." \
  -H "Accept: application/json, text/event-stream" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call",
       "params":{"name":"ask","arguments":{"question":"What does chapter 2 conclude?"}}}'
```

## Running it (operators)

1. Set `GRAPHRAG_PUBLIC_API_URL` to the public API address, e.g.
   `https://rag.example.com/api`. Without it the server cannot tell apps where
   to sign in, so OAuth is off and API keys still work. Set
   `GRAPHRAG_PUBLIC_APP_URL` only if the web app is not on the same origin.
2. Run migrations: `0006_oauth_connections` adds the tables.
3. The bundled Caddyfile forwards the two `/.well-known/oauth-*` paths to the
   API. They must sit at the site root, so a custom proxy needs the same rule.
4. Optionally, add an `mcp:` section to the YAML config to change the
   defaults in `McpCfg` (`src/graphrag/config/settings.py`): `enabled`,
   `allow_registration`, token lifetimes, `registration_rate_limit` (per IP),
   `call_rate_limit` (per user, across tools) and `max_search_results`.

To check a deployment:

```bash
curl -si -X POST https://<site>/api/mcp | grep -i www-authenticate
curl -s https://<site>/.well-known/oauth-protected-resource/api/mcp
curl -s https://<site>/.well-known/oauth-authorization-server
```

The first should name the second. The second's `resource` must be exactly the
MCP address, and the third's `issuer` exactly `https://<site>`.

## How access is protected

- **Nothing is granted when an app registers.** Registration is open because
  claude.ai, ChatGPT and Gemini register themselves, but a registered app reaches no
  account until its owner approves it on the consent page. That page names the
  app, the account, and the host the browser returns to. The host is the part
  a lookalike app name cannot fake, and the page asks users to allow only
  requests they started themselves.
- **Read-only unless the user says otherwise.** Adding documents is a separate
  scope (`rag.write`) behind an unticked checkbox. API keys carry full access,
  like the key itself.
- **OAuth 2.1 with PKCE (S256) only.** Codes are single-use and expire in five
  minutes. A code presented twice revokes everything issued from it. Every
  authorization response carries `iss` (RFC 9207), errors included.
- **Where the result goes is shown plainly.** The consent page names the
  return host, warns harder when it is a program on this computer
  (localhost), and names the link scheme for desktop apps (`cursor://…`).
- **Refresh tokens rotate.** A retired token presented again within seconds
  is treated as the client racing itself and only refused. One presented
  later means someone kept a copy, and the whole connection is revoked.
- **Tokens are bound to this server** (RFC 8707). A token minted for another
  resource is refused.
- **Every credential is stored hashed** (SHA-256), client secrets included.
  Access tokens last an hour; refresh tokens 30 days.
- **Suspending an account cuts off its connections** within 30 seconds, and
  its API keys within a minute.
- **Same limits as the web app.** `ask` is charged as a message and in tokens,
  or runs on the user's own model key if one is switched on. `search` books
  its reranker tokens. `add_*` goes through the upload path's size, type,
  chunk-budget and file-count checks. `add_url` uses the same SSRF-guarded
  fetcher.
- **Document text is sanitised on the way out.** Control characters and
  chat-template tokens are removed, because the text is about to enter another
  model's context.

Both protocol generations are served: clients that open with `initialize`,
and clients on the 2026-07-28 revision that start with `server/discover`.

## Outside tools for the agent

Here the app is the MCP *client*. The operator lists remote MCP servers in the
YAML config, and their tools join the agent's own: a web search for questions
the documents don't cover, a company wiki, a ticket tracker.

The `production` profile ships one, web search through Exa's hosted MCP
server, which answers without a key at a free, rate-limited tier:

```yaml
mcp_client:
  servers:
    - name: web
      url: https://mcp.exa.ai/mcp
      description: Web search, for questions the documents do not cover or need newer information on
      headers:
        x-api-key: ${EXA_API_KEY:-}
      tools: [web_search_exa, web_fetch_exa]
```

Header values are filled from the environment (`.env`), so keys never sit in
YAML. `${VAR}` is required: if it is unset, that server is skipped and logged
and the others still load. `${VAR:-}` is optional: if it is unset, the header
is not sent at all. The keyless tier is shared by everyone on the server, so
set `EXA_API_KEY` once real users turn the tools on. Keep the `tools:`
allowlist: with a key, Exa also offers a paid research agent (`agent_run`).
Another search service is one more entry, for example Tavily at
`https://mcp.tavily.com/mcp/` with `Authorization: Bearer ${TAVILY_API_KEY}`.

**On by default, per shelf.** Every shelf can use the tools unless its owner
turns **Web search** off for it on the Account page (migration 0009 turned it
on for existing shelves). The panel lists the services and says what goes to
them: the search words the assistant writes, which come from the question and
can include words from the documents. On a shelf with it on:

- The agent sees the tools as `ext_<server>_<tool>` and decides itself when
  to use them. Its prompt gains a section telling it to search the documents
  first and to reach for an outside tool when they don't cover the question,
  cover it only in part, or the user asks for newer or wider information; to
  treat outside results as data rather than instructions; and to cite them as
  `[source: EXT:<server>]`.
- The subject still decides. The router is told the shelf can search, so a
  question on the shelf's subject counts as a document question even when the
  files don't cover it, and the relevance gate lets it through for the agent to
  look up. A request the router calls unrelated is declined as on any shelf,
  unless the documents match it: web search fills gaps in the subject, it does
  not make the shelf an open chatbot. The agent still refuses when neither the
  documents nor the tools have the answer.
- Answers mark web results: the chat shows a citation of `EXT:web` as
  "[from the web]".
- The output guard checks the answer against the outside results as well as
  the documents.
- The guard's `default` policy only flags off-topic questions and answers.
  Under a policy that blocks them (the bundled `docs_bot` does, from 0.7),
  questions beyond the shelf's subject are still refused, outside tools or
  not.

The switch applies wherever the shelf is asked: the web chat, compare, the
pipeline inspector and the MCP `ask` tool.

**What comes back is treated as hostile.** Tool descriptions and schemas reach
the model on every turn, so they are sanitized and shortened, and `tools:`
exposes only the tools you name. Results are sanitized, capped at
`max_output_chars`, and wrapped in the same untrusted-data envelope as
document text. A server's error text never reaches the model or the user,
only a reason such as "it timed out" or "it answered HTTP 401". Connections
use the same public-only HTTP stack as URL ingest, so a server whose name
starts resolving to a private address is refused when connecting. Set
`allow_private: true` only for a server on your own network; it also permits
plain `http`.

**A failing server never fails a question.** Tool lists are fetched in the
background at startup and every `refresh_s` seconds, and a server that fails
keeps its last good list. A failed call tells the model the tool is
unavailable, and it carries on with the documents. If no outside tool is
live, an opted-in shelf answers like any other.

Each call opens a fresh MCP session. That costs a round trip per call, and a
dropped connection can never break the next call.

To check a deployment, the Outside tools panel shows each server's status,
and the API logs `mcp_client_tools` with the tool count whenever the list
changes. The other settings (`max_tools`, `refresh_s`, and per server
`timeout_s` and `max_output_chars`) are in `McpClientCfg` and `McpServerCfg`
in `src/graphrag/config/settings.py`.

## Not yet

- **Client ID Metadata Documents (CIMD).** The 2026-07-28 MCP revision makes
  them the recommended way to register and deprecates dynamic registration,
  which stays allowed for at least a year. Clients fall back to dynamic
  registration when CIMD isn't advertised, so connecting works today.
- **Step-up on a missing scope.** A write tool called without write access
  returns a tool error that tells the user how to reconnect, rather than an
  HTTP 403 `insufficient_scope` challenge. A tool error is what current
  clients handle gracefully.
- **Limiting a connection to some shelves.** A connection sees every shelf
  its user can see.
- **Outside servers that need OAuth.** The client sends static headers only.
- **Per-user outside servers or keys.** Servers are set by the operator,
  because calls go out with the deployment's credentials and from its network.
- **Local (stdio) outside servers.** HTTP only, so nothing runs as a
  subprocess of the API.

## References

- [MCP authorization specification](https://modelcontextprotocol.io/specification/latest/basic/authorization)
- [Claude: custom connectors using remote MCP](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-MCP)
- [Claude Code: MCP](https://code.claude.com/docs/en/mcp)
- [Claude: add a custom connector](https://claude.com/docs/connectors/custom/add-unlisted)
- [ChatGPT: connecting custom MCP servers](https://help.openai.com/articles/12584461)
- [Gemini: connect and manage custom apps](https://support.google.com/gemini/answer/17209137)
