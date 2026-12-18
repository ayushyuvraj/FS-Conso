FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8080

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip && pip install -r /app/requirements.txt

COPY fs_conso /app/fs_conso
COPY rules /app/rules
COPY run_portal.py /app/run_portal.py
COPY Conso.xlsx /app/Conso.xlsx
COPY Cash_flow_from_BS_movements.xlsx /app/Cash_flow_from_BS_movements.xlsx
COPY inputs /app/_seed_inputs
COPY outputs /app/_seed_outputs
COPY docker_entrypoint.sh /app/docker_entrypoint.sh

RUN sed -i 's/\r$//' /app/docker_entrypoint.sh && \
    chmod +x /app/docker_entrypoint.sh && \
    ln -s /app/_seed_inputs /app/inputs && \
    ln -s /app/_seed_outputs /app/outputs

EXPOSE 8080

ENTRYPOINT ["/app/docker_entrypoint.sh"]
