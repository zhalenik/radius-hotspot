FROM python:3.13-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends freeradius freeradius-utils ca-certificates iproute2 wireguard-tools iptables && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY deploy/qr_dependency.py /tmp/qr_dependency.py
RUN python /tmp/qr_dependency.py
COPY manage.py .
COPY hotspot hotspot
COPY templates templates
COPY static static
COPY deploy deploy
ARG ASSET_VERSION=dev
ENV ASSET_VERSION=$ASSET_VERSION
RUN TESTING=1 python manage.py collectstatic --noinput && chmod 755 deploy/radius_bridge.py
CMD ["sh","deploy/web.sh"]
