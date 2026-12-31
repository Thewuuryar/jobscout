FROM mcr.microsoft.com/playwright/python:v1.66.0-noble
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
EXPOSE 8790
CMD ["uvicorn", "jobscout.app.web.app:app", "--host", "0.0.0.0", "--port", "8790"]
