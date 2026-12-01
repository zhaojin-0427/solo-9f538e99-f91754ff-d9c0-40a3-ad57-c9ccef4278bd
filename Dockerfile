FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv/app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY run.py ./

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request,sys; \
sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz').status==200 else 1)"

# 换人状态为进程内单例（两页共享同一局），用单 worker + 多线程保证同进程共享；
# SubSet 内部已加锁，可安全并发。多进程横向扩展需外接共享存储，当前不支持。
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", \
     "--threads", "8", "--worker-class", "gthread", "run:app"]
