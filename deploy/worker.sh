#!/bin/sh
set -eu
while true; do
  python manage.py shell -v 0 -c 'from hotspot.access import cleanup; cleanup()'
  python manage.py clearsessions
  sleep 60
done
