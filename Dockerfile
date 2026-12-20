# Frontend
FROM node:22-alpine AS frontend
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html tsconfig.json vite.config.ts ./
COPY src ./src
RUN npm run build

# API + static UI
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY server ./server
COPY src/data/matrix.json ./src/data/matrix.json
COPY --from=frontend /src/dist ./dist
RUN mkdir -p /app/data/files /app/data/backups
EXPOSE 8080
WORKDIR /app/server
CMD ["gunicorn", "-c", "gunicorn.conf.py", "app:app"]
