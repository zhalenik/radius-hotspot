#!/bin/sh
set -eu
while true; do
  python manage.py shell -v 0 -c 'from hotspot.access import cleanup; from hotspot.billing import renewals; cleanup(); renewals()'
  python manage.py clearsessions
  sleep 60
done
