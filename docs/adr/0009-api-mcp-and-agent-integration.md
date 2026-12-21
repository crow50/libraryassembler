---
status: accepted
---

# A versioned API, an MCP server and agent integration are part of v1

LibraryAssembler ships a versioned JSON API and an MCP server, and is documented for agents to use. This is the household's standard for all its apps. It reverses two earlier v1 exclusions: ADR 0005's "no JSON API is promised" and the "no API keys" decision in #41. The UI stays server-rendered (ADR 0005); the API is a second front on the same code, not a replacement for the pages. Decided after the v1 spec (#69) was written, in the round on API, MCP and agent integration.

## Decisions

- **One service layer, three thin fronts.** Business logic lives in service functions that the pages, the API and the MCP server all call (ADR 0004 already keeps the loops independent of the web layer). Routes hold no logic. The endpoints htmx uses for fragments are not part of the API and are not promised.
- **A versioned JSON API under /api/v1.** It covers everything a member can see and everything a member can do in the UI: request and un-want, interactive search and pick, review decisions, want lists, follows and suggestions, undo, and reads of activity, History and health. Admin writes (settings, connections, members, the adoption run, relocation) stay UI-only in v1. Secrets are never returned, and the write-only rule of ADR 0006 holds.
- **API conventions.** A refusal carries a reason code from the closed list, with its details. Every action checks the current state of what it changes, so a repeated call is refused with a reason and not applied twice. A long job (a preview build, a want-list match) answers "accepted" with a link to its Activity record. Lists page by cursor. An OpenAPI document is served with the API and a test keeps it in step with the code.
- **Per-member API keys.** A member creates and revokes their own keys on their account page. A key is shown once and stored hashed: the library only receives it, unlike the indexer and client credentials it must send, which ADR 0006 stores in plain text. A key goes in an Authorization header and is never accepted from the session cookie, so CSRF does not apply to the API. It has a label, a scope of read-only or read-write chosen at creation, and an optional expiry. It acts with its member's role at the moment of use, so a member's key can undo only what a member could (#41). Removing a member, or an admin resetting a password, voids that member's keys. The trusted proxy header never signs in an API call. Failed keys are slowed per client address, as failed sign-ins are. An admin can switch the API off with one household setting; it is on by default. This supersedes #41's "API keys: none in v1".
- **Provenance (ADR 0003).** The member stays the responsible agent. A software agent named by the key's label acts on behalf of that member (PROV-DM actedOnBehalfOf). The key's id is stored, never the key. Each activity also records how it was made: web, api, mcp or cli. History reads "by Sam, through key agent-laptop".
- **The MCP server runs in the same process**, as a streamable-HTTP endpoint at a fixed path, authenticated with the same API keys, using the official MCP Python SDK at a pinned version. It is a third thin front over the service layer. A stdio launcher can follow if a local-only client needs one.
- **MCP tools are a small set shaped around tasks, not one per endpoint:** search the library; get a media with its copies and History; request a title (kind first, candidates, then want); list wanted and needs attention; run an interactive search and pick a release with intent fill or add; list the review queue and resolve an item; list and accept or dismiss follow suggestions; read activity, health and a field's "where did this come from". A few read-only resources (a library summary, health). No prompts in v1.
- **MCP leaves out the destructive and admin actions in v1:** replace, remove a copy, merge, undo, adoption, settings and connections. An agent acts without a person reading each step, and nothing destructive happens unprompted (v1 spec rule 9). Those stay in the UI and, for undo, the API.
- **Agent integration beyond MCP** is a "For agents" documentation page built from the OpenAPI document and the MCP tool list, with guidance on keys and scopes; and outbound events through the notification targets that already exist, since Apprise reaches plain JSON webhooks. There are no inbound webhook subscriptions. The library does not call a language model itself in v1.
- **Definition of done.** A feature is not finished until its API endpoint and a test for it exist, so the API never lags the pages.

## Considered Options

- **Leave the API for after v1 (ADR 0005 as first written).** Rejected: it is the household's standard for every app, and adding an API later means finding logic that crept into page routes, the cost ADR 0005 itself warned about.
- **One household key.** Rejected: it breaks "every action is recorded under a person" (#41) and cannot be revoked per tool.
- **Reusing the sign-in session for the API.** Rejected: it needs cookies and CSRF handling in every script and agent.
- **A separate stdio MCP program that calls the API.** Deferred, not rejected: it works only for local clients, and the same-process endpoint also serves an agent on another machine.
- **Giving MCP every endpoint, including destructive ones.** Rejected for v1: an agent acts unattended, and the adoption acknowledgement is meant to be read by a person.
- **A language model inside the library** (to identify arrivals or parse release names). Out of v1: it would be a new external service with its own cost, privacy and provenance questions, and nothing decided needs it. It could come later as an adapter recorded as an external service.

## Consequences

- ADR 0005's "no JSON API is promised in v1" is replaced; the UI itself is unchanged. Moving to a separate frontend later gets cheaper, because the API would already exist.
- The package gains an api component and an mcp component beside the others, with a rule that neither holds logic.
- The provenance spine must carry the delegation and the "how" attribute before the first migration (ADR 0003). New reasons are needed: key revoked or expired, scope too small, API switched off.
- A read-write key gives a program everything its member can do through the API. Members should use read-only keys unless a tool needs more.
- The MCP SDK is a young dependency; its version is pinned and upgraded deliberately.
