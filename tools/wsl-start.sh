#!/bin/sh
# WSL2 (no systemd): make sure DNS + the Docker daemon are up, then start the crew.
printf 'nameserver 1.1.1.1\nnameserver 8.8.8.8\n' > /etc/resolv.conf
docker info >/dev/null 2>&1 || { setsid nohup dockerd >/var/log/dockerd.log 2>&1 & }
for i in 1 2 3 4 5 6 7 8 9 10; do docker info >/dev/null 2>&1 && break; sleep 2; done
# Supervisor: if the crew process dies for any reason, start it again (it resumes from the ledger).
for attempt in $(seq 1 20); do
  "$(dirname "$0")/run-night.sh" "$@" && exit 0
  echo "crew exited with $?: restart $attempt in 60s" >&2; sleep 60
done
exit 1
