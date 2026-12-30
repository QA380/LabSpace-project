# The terminal shown in the browser (xterm.js)
FROM node:22-alpine AS terminal
WORKDIR /terminal
RUN npm install --no-fund --no-audit @xterm/xterm@6.0.0 @xterm/addon-fit@0.11.0

# The website
FROM python:3.13-slim AS code
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --root-user-action=ignore -r requirements.txt
COPY *.py ./
COPY static ./static

# Only built when testing: docker build --target test web
FROM code AS test
RUN pip install --no-cache-dir --root-user-action=ignore pytest==9.2.0
COPY tests ./tests
RUN python -m pytest -q

FROM code AS site
COPY --from=terminal /terminal/node_modules/@xterm/xterm/lib/xterm.js \
                     /terminal/node_modules/@xterm/xterm/css/xterm.css \
                     /terminal/node_modules/@xterm/addon-fit/lib/addon-fit.js ./static/xterm/
USER 1000
CMD ["uvicorn", "--factory", "app:from_settings", "--host", "0.0.0.0", "--port", "8000"]
