# Run the whole application on a laptop (demo and UAT)

For demonstration and user acceptance testing only. The settings in `demo/demo.env` use public keys on purpose, so never put real data in this database.

## Install once
| What | Version | Notes |
|---|---|---|
| Python | 3.12 or newer | python.org |
| PostgreSQL | 16 | postgresql.org installer, or Docker (below) |
| Node.js | 20.19 or newer (22 is fine) | nodejs.org, includes npm |
| Git | any | to clone both repositories |

PostgreSQL with Docker instead of the installer:
`docker run -d --name lounge-db -p 5432:5432 -e POSTGRES_USER=lounge -e POSTGRES_PASSWORD=lounge -e POSTGRES_DB=lounge_demo postgres:16`
(then skip the "create the database" step).

## 1. Database (installer route)
Create a user and an empty database (pgAdmin, or `psql -U postgres`):
```sql
CREATE USER lounge WITH PASSWORD 'lounge' CREATEDB;
CREATE DATABASE lounge_demo OWNER lounge;
```

## 2. Backend (terminal 1)
```bash
git clone https://github.com/tahasheikh30/backend-Packages-Employees-Insurance-Lounge.git
cd backend-Packages-Employees-Insurance-Lounge
python -m venv .venv
. .venv/bin/activate                 # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt   # dev file is needed: the demo data uses the test builders
```
Load the demo settings into this terminal (every new terminal needs this again):
```bash
set -a; . ./demo/demo.env; set +a        # macOS, Linux, Git Bash
```
```powershell
# Windows PowerShell
Get-Content demo\demo.env | Where-Object { $_ -match '^[A-Za-z_]+=' } | ForEach-Object { $k,$v = $_ -split '=',2; Set-Item "env:$k" $v }
```
Create the tables, load the catalogue and the sample people, then start the server:
```bash
alembic upgrade head
python -m app.seed --illustrative    # products, plans and rates (illustrative placeholders)
python demo/demo_data.py             # two companies, employees and staff accounts (safe to run again)
uvicorn app.main:app --port 8000
```
Leave it running. Emailed sign-in codes are printed in this window (look for `Your sign-in code is ...`).
API reference: http://localhost:8000/api/docs

These steps are for a laptop only. For a real server see `GO_LIVE.md`.

## 3. Frontend (terminal 2)
```bash
git clone https://github.com/tahasheikh30/Packages-Employees-Insurance-Lounge.git
cd Packages-Employees-Insurance-Lounge
npm install
npm run dev
```
- Employee portal: http://localhost:5173/
- Staff portal: http://localhost:5173/admin/

## Sample accounts (password for all: `Sup3r-Secret-pw`)
| Account | Portal | What it can do |
|---|---|---|
| `taha` | Employee | Packages Ltd employee: browse, quote, apply, policies, claims |
| `bilal` | Employee | Packages Lanka employee |
| `uw.general` | Staff | Underwriter for IGI General: review and issue, claims |
| `uw.life` | Staff | Underwriter for IGI Life |
| `hr.alpha` | Staff | HR for Packages Ltd: employees, deductions, payroll files |
| `hr.both` | Staff | HR with different rights per company |
| `group` | Staff | Group administrator |
| `sec.desk` | Staff | IGI Securities desk: opens the three pictures and moves account requests along |
| `root` | Staff | Super admin: accounts, privileges, companies, providers, audit |

Signing in is two steps: password, then the 6 digit code shown in the backend window.

## Suggested demo path
1. As `taha`: pick Travel Sure or Family Health, get a quote, send the request, give payroll consent.
2. As `uw.general` (staff portal): open the request, start review, approve, issue the policy.
3. As `taha`: see the policy in My policies, make a claim and attach a document.
4. As `uw.general`: move the claim through its stages.
5. As `hr.alpha`: Deductions, pick next month, approve, then Payroll to generate the file.
6. As `taha`: open IGI Securities from the home page and send the three pictures. As `sec.desk`: Securities, open the pictures, start work, mark the account opened.
7. As each staff account: the Dashboard shows that person's own work, and Policies finds who bought what. The demo data brings a year of activity for 48 sample colleagues.
8. As `root`: Accounts and privileges, Audit log.
9. Settings (account menu): switch to dark mode, sign in on another browser and see it follow the account.

## Starting over
Stop the server, then:
```bash
psql -U lounge -h localhost -d postgres -c "DROP DATABASE lounge_demo" -c "CREATE DATABASE lounge_demo"
```
and repeat the four backend commands from `alembic upgrade head`.

## Not part of the demo
SAP single sign-on, the SAP employee sync and real email need credentials from Packages and IGI. In this setup employees sign in with a password and the code printed in the backend window.
