FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py import_recipes.py check_gemini.py ./
COPY app ./app
COPY static ./static

RUN mkdir -p /data

ENV DB_PATH=/data/recipes.db
ENV HOST=0.0.0.0
ENV PORT=8000

EXPOSE 8000

CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
