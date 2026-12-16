FROM python:3.12

WORKDIR /app

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY data_collection.py github_api.py api_enrichment.py ./

ENTRYPOINT ["python", "data_collection.py"]
