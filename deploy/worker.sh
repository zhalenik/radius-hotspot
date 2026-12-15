#!/bin/sh
set -eu
while true; do
  python manage.py shell -v 0 -c 'from hotspot.access import cleanup; cleanup(); from django.contrib.sessions.models import Session;Session.objects.clear_expired()'
  sleep 60
done
