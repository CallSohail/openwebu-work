FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY pronote_mcp ./pronote_mcp
RUN pip install --no-cache-dir . && useradd --system --uid 10001 app && mkdir /data && chown app /data
USER app
ENV DATA_DIR=/data PORT=8000
VOLUME /data
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["pronote-mcp"]
