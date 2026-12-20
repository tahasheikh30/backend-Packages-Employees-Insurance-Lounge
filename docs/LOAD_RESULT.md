# Load check result

Single uvicorn worker, run on a 2-core machine that also ran the load generator, so absolute numbers are pessimistic. Sign-in is
measured with a wrong password on purpose (refused before the slow password check), so its speed here says nothing about real sign-ins
(about 6 a second per worker, see `docs/PERFORMANCE.md`).

Before the connection fix (see PERFORMANCE.md) the same machine gave `GET /api/me` 84 requests a second at 10 users and 51 at 40.

## 10 concurrent users (pilot size), bars: p95 400 ms, p99 1000 ms, no errors
| Scenario | Requests | Req/s | Errors | p50 ms | p95 ms | p99 ms | Verdict |
|---|---|---|---|---|---|---|---|
| GET /api/health | 11455 | 1430 | 0 | 6 | 14 | 20 | pass |
| GET /api/me | 3927 | 490 | 0 | 20 | 29 | 35 | pass |
| GET /api/catalogue/products | 2161 | 270 | 0 | 35 | 51 | 99 | pass |
| GET /api/companies/1727444d-e5ff-4be2-b0fb-1a6ba628b626/employments | 2695 | 336 | 0 | 29 | 40 | 45 | pass |
| GET /api/me/employments | 3529 | 440 | 0 | 22 | 31 | 36 | pass |
| POST /api/auth/login | 2446 | 305 | 0 | 32 | 49 | 54 | pass |

## 40 concurrent users (stress), bars relaxed to p95 2000 ms, p99 4000 ms, no errors
| Scenario | Requests | Req/s | Errors | p50 ms | p95 ms | p99 ms | Verdict |
|---|---|---|---|---|---|---|---|
| GET /api/health | 14298 | 1778 | 0 | 20 | 44 | 63 | pass |
| GET /api/me | 3321 | 412 | 0 | 94 | 129 | 184 | pass |
| GET /api/catalogue/products | 2116 | 261 | 0 | 147 | 212 | 246 | pass |
| GET /api/companies/5bac6713-3b88-4eb8-96ac-f3d56506c0c0/employments | 2883 | 357 | 0 | 107 | 151 | 196 | pass |
| GET /api/me/employments | 4092 | 507 | 0 | 74 | 109 | 128 | pass |
| POST /api/auth/login | 2474 | 305 | 0 | 125 | 182 | 252 | pass |
