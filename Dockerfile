FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TWIGGY_DB=/state/twiggy.db PORT=8000
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --uid 10001 --create-home twiggy \
    && mkdir /state && chown twiggy:twiggy /state
COPY app ./app
COPY data/*.json ./data/
USER twiggy
VOLUME ["/state"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request,os; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/health',timeout=2)"
CMD ["sh","-c","exec uvicorn app.main:app --host 0.0.0.0 --port \"$PORT\" --workers 1"]
