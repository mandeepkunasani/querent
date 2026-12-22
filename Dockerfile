FROM python:3.12-slim
LABEL org.opencontainers.image.title="Querent" org.opencontainers.image.authors="Mandeep Kunasani <mandeepkunasani@gmail.com>"
WORKDIR /app
COPY pyproject.toml README.md ./
COPY querent ./querent
RUN pip install --no-cache-dir ".[postgres,claude]" && useradd -m querent
USER querent
ENV QUERENT_HOME=/home/querent/.querent
EXPOSE 8040
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8040/api/health')"
CMD ["querent", "serve", "--host", "0.0.0.0", "--port", "8040"]
