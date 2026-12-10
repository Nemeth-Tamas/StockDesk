FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt && groupadd --gid 10001 stockdesk && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin stockdesk && install -d -o 10001 -g 10001 -m 0700 /data /backups
COPY app.py billingo.py billingo_probe.py counts.py invoices.py labels.py nav_xml.py opening.py reports.py sales.py security.py deployment_health.py db_lock.py backup.py index.html ./
USER 10001:10001
ENV STOCKDESK_HOST=0.0.0.0 STOCKDESK_PORT=18787 STOCKDESK_DB=/data/stockdesk.sqlite3 STOCKDESK_PROXY_MODE=1
EXPOSE 18787
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 CMD ["python","deployment_health.py"]
CMD ["python","app.py"]
