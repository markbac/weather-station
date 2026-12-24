FROM python:3.13-alpine
RUN apk add --no-cache tzdata
WORKDIR /app
COPY app/ /app/
USER 1000:1000
ENV DATA=/data PORT=8093 PYTHONDONTWRITEBYTECODE=1
HEALTHCHECK --interval=60s --timeout=5s --start-period=180s CMD wget -qO- http://127.0.0.1:$PORT/api/health || exit 1
CMD ["python", "server.py"]
