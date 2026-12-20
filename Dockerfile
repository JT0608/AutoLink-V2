FROM node:22-bookworm-slim AS cockpit
WORKDIR /ui
COPY web/package*.json ./
RUN npm ci
COPY web/*.tsx web/*.css web/index.html web/tsconfig.json ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 AUTOLINK_MODE=replay AUTOLINK_DB=/data/sessions.sqlite
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock && pip check && mkdir /data && chown 10001:10001 /data
COPY autolink/*.py autolink/example.json autolink/strict.json ./autolink/
COPY --from=cockpit /ui/dist ./web/dist
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=4s --start-period=12s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready',timeout=3)"
CMD ["python","-m","uvicorn","autolink.api:app","--host","0.0.0.0","--port","8000","--no-access-log"]
