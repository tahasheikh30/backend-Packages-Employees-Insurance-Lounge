FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 WEB_CONCURRENCY=2
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd --system --no-create-home lounge
USER lounge
EXPOSE 8000
# Liveness only. A check that needs the database would get healthy containers restarted during a busy spell or a database restart.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"
# The server must keep idle connections longer than nginx does (60 s), or nginx may pick one that is just closing and answer 502.
# Bound to localhost: only the reverse proxy (nginx) may reach the backend.
CMD ["uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000", "--no-server-header", \
     "--timeout-keep-alive", "75"]
