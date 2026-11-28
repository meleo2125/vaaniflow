FROM python:3.12-slim
WORKDIR /sp3
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY main.py .
USER 65532:65532
CMD ["python", "-u", "main.py"]
