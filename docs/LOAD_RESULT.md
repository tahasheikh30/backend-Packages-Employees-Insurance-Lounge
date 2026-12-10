# Load check result

Single uvicorn worker (as the Dockerfile ships it), bcrypt cost 12, run on a 2-core machine that also ran the load generator, so absolute numbers are pessimistic.

## 10 concurrent users (pilot size), bars: p95 400 ms, p99 1000 ms, no errors
| Scenario | Requests | Req/s | Errors | p50 ms | p95 ms | p99 ms | Verdict |
|---|---|---|---|---|---|---|---|
| GET /api/health | 10958 | 1094 | 0 | 8 | 15 | 21 | pass |
| GET /api/me | 604 | 60 | 0 | 163 | 225 | 266 | pass |
| GET /api/catalogue/products | 613 | 61 | 0 | 158 | 240 | 290 | pass |
| GET /api/companies/4f0cea38-088f-4793-bc57-73b902789b8a/employments | 544 | 54 | 0 | 189 | 240 | 262 | pass |
| GET /api/me/employments | 594 | 59 | 0 | 171 | 241 | 266 | pass |
| POST /api/auth/login | 64 | 6 | 0 | 1626 | 1857 | 1910 | pass |

## 40 concurrent users (stress, more users than database connections), bars relaxed to p95 2000 ms, p99 4000 ms, no errors
| Scenario | Requests | Req/s | Errors | p50 ms | p95 ms | p99 ms | Verdict |
|---|---|---|---|---|---|---|---|
| GET /api/health | 9512 | 944 | 0 | 39 | 64 | 117 | pass |
| GET /api/me | 532 | 51 | 0 | 745 | 1071 | 1234 | pass |
| GET /api/catalogue/products | 487 | 46 | 0 | 813 | 1031 | 1170 | pass |
| GET /api/companies/2c35d2df-3813-40d5-b061-51656caba018/employments | 519 | 49 | 0 | 784 | 942 | 1056 | pass |
| GET /api/me/employments | 519 | 49 | 0 | 789 | 1020 | 1117 | pass |
| POST /api/auth/login | 86 | 6 | 0 | 6456 | 7118 | 10380 | pass |
