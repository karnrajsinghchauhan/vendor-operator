# Shelf Guard web app. Run with a token; it refuses to listen publicly without one:
#   docker build -t shelfguard .
#   docker run -p 8765:8765 -e SHELFGUARD_TOKEN=change-me -v shelfguard-data:/data shelfguard
FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY vendor_operator ./vendor_operator
RUN pip install --no-cache-dir . \
 && useradd --create-home --uid 10001 shelf \
 && mkdir /data && chown shelf /data

USER shelf
VOLUME ["/data"]
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import os,urllib.request,base64;r=urllib.request.Request('http://127.0.0.1:8765/healthz');r.add_header('Authorization','Basic '+base64.b64encode(b'h:'+os.environ.get('SHELFGUARD_TOKEN','').encode()).decode());urllib.request.urlopen(r,timeout=2)"
CMD ["shelfguard", "serve", "--host", "0.0.0.0", "--port", "8765", "--data", "/data"]
