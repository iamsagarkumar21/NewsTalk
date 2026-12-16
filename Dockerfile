FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 HF_HOME=/data/hf
WORKDIR /app
COPY requirements-prod.txt .
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install -r requirements-prod.txt
COPY newtalk ./newtalk
COPY scripts ./scripts
RUN useradd -m app && mkdir -p /data /app/logs && chown -R app /data /app/logs
USER app
ENV DATABASE_URL=sqlite:////data/newtalk.db
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status==200 else 1)"
CMD ["python", "-m", "newtalk.scheduler.daily_job"]
