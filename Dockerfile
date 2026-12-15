FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 WEB_CONCURRENCY=2
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd --system --no-create-home lounge
USER lounge
EXPOSE 8000
# Bound to localhost: only the reverse proxy (nginx) may reach the backend.
CMD ["uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000", "--no-server-header"]
