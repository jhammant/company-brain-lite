FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=9030
COPY demo/ demo/
COPY apps/ apps/
COPY queries/ queries/
USER 65534:65534
EXPOSE 9030
CMD ["python", "demo/server.py"]
