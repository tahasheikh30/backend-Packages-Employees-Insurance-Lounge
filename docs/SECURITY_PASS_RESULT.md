# Security pass result

Run against `http://127.0.0.1:8765` on database `lounge_scratch`. 65 of 65 checks passed.

| Result | Check |
|---|---|
| pass | A. access matrix: 486 requests over 67 protected endpoints (logout is tested in C) |
| pass | B1. HR A's employee list never contains company B's people |
| pass | B2. HR A cannot list company B (403) |
| pass | B3. HR A cannot edit B's employee through A's own path (404) |
| pass | B4. HR A cannot offboard B's employee through A's path |
| pass | B5. B's employee was not changed by those attempts |
| pass | C. forged token (none algorithm) is refused |
| pass | C. forged token (wrong secret) is refused |
| pass | C. forged token (expired) is refused |
| pass | C. forged token (unknown user) is refused |
| pass | C. forged token (stale fingerprint) is refused |
| pass | C. forged token (missing claims) is refused |
| pass | C. forged token (garbage) is refused |
| pass | C. forged token (tampered) is refused |
| pass | C. forged token (oversized) is refused |
| pass | C. odd Authorization header (basic scheme) is refused |
| pass | C. odd Authorization header (bearer only) is refused |
| pass | C. odd Authorization header (empty) is refused |
| pass | C. a good token works before deactivation |
| pass | C. the same token stops working at once when the account is deactivated |
| pass | C. a token is dead after logout |
| pass | D. security headers on a health response |
| pass | D. no server banner on a health response |
| pass | D. security headers on a 401 response |
| pass | D. no server banner on a 401 response |
| pass | D. security headers on a 404 response |
| pass | D. no server banner on a 404 response |
| pass | D. security headers on a 422 response |
| pass | D. no server banner on a 422 response |
| pass | D. security headers on a 405 response |
| pass | D. no server banner on a 405 response |
| pass | E. a foreign origin gets no CORS permission |
| pass | E. the configured origin is echoed exactly, never * |
| pass | E. no credentials wildcard |
| pass | E. the 'null' origin is not trusted |
| pass | F. NUL in query: clean 4xx, never 5xx (400) |
| pass | F. NUL in query: nothing internal in the answer |
| pass | F. NUL in path: clean 4xx, never 5xx (400) |
| pass | F. NUL in path: nothing internal in the answer |
| pass | F. 2 MB body: clean 4xx, never 5xx (413) |
| pass | F. 2 MB body: nothing internal in the answer |
| pass | F. deeply nested JSON: clean 4xx, never 5xx (422) |
| pass | F. deeply nested JSON: nothing internal in the answer |
| pass | F. huge number: clean 4xx, never 5xx (422) |
| pass | F. huge number: nothing internal in the answer |
| pass | F. invalid UTF-8: clean 4xx, never 5xx (400) |
| pass | F. invalid UTF-8: nothing internal in the answer |
| pass | F. wrong content type: clean 4xx, never 5xx (422) |
| pass | F. wrong content type: nothing internal in the answer |
| pass | F. path traversal: clean 4xx, never 5xx (404) |
| pass | F. path traversal: nothing internal in the answer |
| pass | F. very long URL: clean 4xx, never 5xx (404) |
| pass | F. very long URL: nothing internal in the answer |
| pass | F. SQL in identifier: clean 4xx, never 5xx (401) |
| pass | F. SQL in identifier: nothing internal in the answer |
| pass | F. markup in identifier: clean 4xx, never 5xx (401) |
| pass | F. markup in identifier: nothing internal in the answer |
| pass | F. the 2 MB body is answered 413 |
| pass | G. SSO not configured here: its endpoints say so (503), never 500 |
| pass | H. the audit chain verifies after all of the above |
| pass | I. unknown user, wrong password and locked account answer identically |
| pass | I. locking one account does not lock another (no IP-wide lockout) |
| pass | J. the auth endpoints rate limit this address (429 with Retry-After) |
| pass | J. the 429 carries Retry-After |
| pass | J. INFO: a rotating X-Forwarded-For does not dodge the limit (only meaningful behind nginx that appends the real address) |
