# Demo files: laptop only

Everything made for demonstrations and user acceptance testing lives in this folder, and nowhere else:

* `demo.env`: settings with fixed, **public** encryption keys, and sign-in codes printed to the console instead of emailed.
* `demo_data.py`: sample companies, employees (with family members to buy plans for) and staff accounts, all with one well-known password.

**Before going live, delete this whole `demo/` folder.** Nothing else in the application needs it. See `docs/GO_LIVE.md`.

Run it (from the backend folder, after `alembic upgrade head` and `python -m app.seed --illustrative`):

```powershell
Get-Content demo\demo.env | Where-Object { $_ -match '^[A-Za-z_]+=' } | ForEach-Object { $k,$v = $_ -split '=',2; Set-Item "env:$k" $v }
python demo/demo_data.py
```
```bash
set -a; . ./demo/demo.env; set +a
python demo/demo_data.py
```
