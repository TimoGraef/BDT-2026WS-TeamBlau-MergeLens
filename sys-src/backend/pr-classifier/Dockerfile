FROM python:3.12

WORKDIR /app

ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu
COPY requirements.txt .
RUN pip install --no-cache-dir --index-url "$TORCH_INDEX_URL" "$(sed -n '/^torch==/p' requirements.txt)" \
    && pip install --no-cache-dir -r requirements.txt

COPY *.py ./
COPY test/*.py ./test/

ENTRYPOINT ["python", "-u", "train.py"]
