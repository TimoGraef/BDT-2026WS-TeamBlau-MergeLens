# Build context: sys-src/backend (shares the classifier code with the offline path).
FROM python:3.12-slim

WORKDIR /app

ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu
COPY inference/requirements.txt inference/requirements-model.txt ./
RUN pip install --no-cache-dir --index-url "$TORCH_INDEX_URL" "$(sed -n '/^torch==/p' requirements-model.txt)" \
    && pip install --no-cache-dir -r requirements.txt -r requirements-model.txt

COPY pr-classifier/pr_classifier.py pr-classifier/classifier_data.py ./
COPY preprocessing/text_cleaning.py preprocessing/language_detection.py preprocessing/tokenization.py ./
COPY inference/main.py inference/model_serving.py ./

RUN groupadd --gid 10001 inference \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin inference

ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HOME=/home/inference
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
