# TrustSentinel AI

A GenLayer Intelligent Contract that checks security claims made by Web3 projects
("audit published", "ownership renounced", ...) against evidence on an allow-listed web page and
records an auditable verdict. A React frontend reads and submits claims.

> **Status**
> * Deployed and tested on **GenLayer Studio Dev** (`studio-dev.genlayer.com`, v0.123.0-rc.13, GenVM v0.4).
>   Contract: `0x335b8A8795B310B7b8aD8A34Ce38eEC2Aa0a6eBF`.
> * Live checks done there: `set_domain`, `submit_claim`, `verify_claim`.
>   A page where the audit quote sits next to a different address (`docs/evidence-mismatch.md`) returned
>   `UNVERIFIED` (`bound: false`). A page naming the claim's address and Ethereum (`docs/evidence-example.md`)
>   returned `VERIFIED` (`bound: true`).
> * **Not yet tested live:** `submit_attested_evidence`, `mark_expired`, owner/collector/pause functions.
> * **Not deployed to Bradbury or any other testnet.** The contract is about 23.7 KB, which may be too large there.
> * 115 Python unit tests pass, but only against a **mock** SDK (`tests/mock_genlayer.py`), which mirrors the
>   real SDK layout. The mock cannot prove behaviour on a real network.

## Frontend
`frontend/` (React + Vite) is live at https://trust-sentinel-ai.vercel.app and points at the contract above
through `frontend/.env` (`VITE_CONTRACT_ADDRESS`, `VITE_GENLAYER_NETWORK=studioDev`).
It needs `genlayer-js@2.0.0-rc.2`: version 1.1.8 could not read from the Studio Dev server.
Run locally: `cd frontend && npm install && npm run dev`.

## Contract header and SDK notes (GenVM v0.4, Studio rc.13)
* Line 1 is `# { "Depends": "py-genlayer:kzybg95x1gn21dw72m7hyg0maaap04n4nx55j9yt6fkdqxtz6bz0" }`.
  Older Studio versions (GenVM v0.3) used `py-genlayer:test`; pinned hashes copied from other places did not load.
* Storage decorator: `gl.storage.allow` (there is no `allow_storage`). `TreeMap` and `DynArray` come from `genlayer.storage`.
* Non-deterministic block: `gl.vm.run_nondet(leader_fn, validator_fn)`.
* Errors: `gl.vm.UserError`. Base class: `gl.contract.Contract`.
* Web fetch: `gl.nondet.web.get(url)`; the code accepts either `.status` or `.status_code`.
* Bradbury (Phase 2) may need a different header and SDK; see genlayerlabs/genlayer-cli issue 433.

## Rules the contract follows
1. The LLM never decides a verdict. It extracts one fact plus a verbatim quote from a page.
2. Code checks that the quote really appears in the page, then applies a fixed rule.
3. Code checks that the evidence is about the claim's exact chain and subject (see "Asset binding").
4. Missing, unreachable, ungrounded or unbound evidence = `UNVERIFIED`, never `FLAGGED`.
5. Every state change is appended to an audit trail.

The contract looks for the fact that belongs to the **claim type** (for example `audit_report_found`).
The free-text `claim_text` is stored but is not used to extract evidence.

| Verdict | Meaning |
|---|---|
| `VERIFIED` | Grounded, asset-bound evidence satisfies the rule. |
| `FLAGGED` | Grounded, asset-bound evidence contradicts the claim (not proof of fraud). |
| `UNVERIFIED` | No evidence yet, or evidence missing / unreachable / ungrounded / not bound to the asset / invalid. |
| `EXPIRED` | VERIFIED or FLAGGED older than 30 days (derived; `mark_expired` persists it). |

A failed fetch (404, 5xx, network) never overwrites an earlier verdict; it is logged as `check_failed`.

## Asset binding
Evidence from a page can set `VERIFIED` or `FLAGGED` only if all of this holds, checked in code by every validator:
* every copy of the quote on the page is within 600 characters of the claim's exact address
  (EVM addresses compare case-insensitively, Solana addresses exactly);
* **no other address** is within 600 characters of the quote: not an EVM address, not a Solana-style address,
  and not an abbreviated one such as `0x1234...abcd`;
* the claim's chain, and no other chain, is named in that region or in the evidence URL.

Otherwise the verdict is `UNVERIFIED` with the indicator `asset_not_bound`, and the unbound quote is not stored.
A leader that reports `bound: true` for a page that is not bound is rejected by the validators.

Known limits of the binding: a page that shows an owner or deployer address right beside the fact stays
`UNVERIFIED` (the contract cannot tell that address from another asset); assets named only by name or symbol are not
recognised; the binding does not prove who wrote the page.

## Claim types
`ownership_renounced`, `mint_disabled`, `liquidity_locked` (>= 30 days), `contract_verified`,
`audit_published`, `not_upgradeable`, `multisig_owner`, `sell_tax_max_10pct` (<= 1000 bps).
Add a type by adding one line to `RULES`. Free-text claims outside these types are rejected.

## Evidence channels
* **`verify_claim(id)`**: validators fetch the allow-listed URL, extract with the LLM, and each validator
  re-derives the result (including the asset binding) and checks the leader's quote exists in its own copy of the page.
* **`submit_attested_evidence(id, facts_json, source_url, observed_at)`**: an owner-approved collector submits
  structured facts gathered off-chain. Attestations are **not authenticated per claim**, so they can never set or
  change `VERIFIED` or `FLAGGED`. They must carry `chain` and `subject` fields equal to the claim's exact chain and
  subject (otherwise `asset_mismatch`), and are only recorded in the audit trail as `attested_evidence_noted`.
  The call returns the claim's unchanged verdict. Live collection code is not included.

Re-checks log `evidence_recorded`, `evidence_reconfirmed` or `evidence_changed`. Cooldown: 1 hour per claim.

## Demo pages
* `docs/evidence-example.md`: names the address `0x...dEaD`, Ethereum, and an audit line; verifies.
* `docs/evidence-mismatch.md`: the audit line sits next to a different address (`0x...bEEF`); stays `UNVERIFIED`.

These are served from github.com, which is user-controlled content. Allow-listing it is for demos only.

## Security summary
* Evidence domains must be allow-listed by the owner (`set_domain`). Never allow-list user-generated-content
  hosts (gist, pastebin, github.io, medium) or a project's own site in production.
* URLs: https only, port 443, DNS names only (no IPs, localhost, punycode, userinfo), 512 chars max.
* Prompt injection: page is delimited and declared untrusted, claim text never enters the prompt,
  scripts/styles stripped, page truncated, strict JSON parsing, quote must literally occur in the page.
* Claim text rejects control/zero-width/bidi characters. Duplicates blocked by (chain, subject, type, URL).
* Replay: per-sender sequential nonce for `submit_claim` (a rejected call does not use up the nonce);
  attestations need strictly increasing `observed_at` within 7 days and no more than 5 minutes in the future.
* Access: `owner` (two-step transfer), `collectors`, `paused`. Per-sender cap of 200 claims.
* `risk_score` (0-100) is a sum of indicator weights, not a probability of fraud.

## API
Writes: `submit_claim(chain, subject, claim_type, claim_text, evidence_url, nonce) -> id`, `verify_claim(id)`,
`submit_attested_evidence(...)` (log only), `mark_expired(id)`; owner: `set_domain(domain, allow_subdomains, allowed)`,
`set_collector(addr, enabled)`, `set_paused(bool)`, `transfer_ownership(addr)` / `accept_ownership()`.
Views: `get_claim(id, at_unix)` (0 = now), `get_history(id, limit)`, `find_claim(chain, subject, type, url)`, `get_nonce(addr)`.
Chains: ethereum, bsc, polygon, arbitrum, optimism, base, avalanche (0x + 40 hex) and solana.

## Tests
```
python3 -m unittest discover -s tests -v     # Python 3.10+, no packages needed
cd frontend && node --test src/lib/lib.test.js   # frontend helpers
```
115 Python tests. `tests/test_asset_binding.py` shows that evidence about another chain or address, evidence with
another address beside the quote, forged leaders and attestations for the wrong asset never set `VERIFIED` or
`FLAGGED`. The tests use a mock SDK that mirrors the real SDK layout listed above; they cannot prove the contract
behaves the same on real GenVM. The live checks above covered the tested methods.

## Limits
Only eight claim types; reads what allow-listed pages/collectors say, not chain state; redirects are not inspected;
history grows without bound; not audited. A VERIFIED result is not a safety guarantee.
