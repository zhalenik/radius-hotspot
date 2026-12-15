#!/bin/sh
set -eu
tick=0
while true; do
  if [ "$tick" -eq 0 ]; then
    python manage.py shell -v 0 -c 'from hotspot.channels import update_call_status; update_call_status()'
  fi
  tick=$(( (tick+1) % 5 ))
  python manage.py shell -v 0 -c 'from hotspot.access import cleanup; from hotspot.billing import renewals; cleanup(); renewals()'
  python manage.py clearsessions
  sleep 60
done
