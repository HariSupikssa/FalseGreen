# Run the night crew on an AWS EC2 box (or any Ubuntu server)

Needs: Ubuntu 22.04/24.04, 2 vCPU / 4 GB RAM (t3.medium) or 2 GB (t3.small, tight), 20 GB disk,
outbound internet. No inbound ports needed.

```sh
# 1. Tools
sudo apt-get update && sudo apt-get install -y docker.io git python3-venv python3-pip curl
sudo systemctl enable --now docker && sudo usermod -aG docker $USER && newgrp docker
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash - && sudo apt-get install -y nodejs   # Node >= 22.18
curl -fsSL https://raw.githubusercontent.com/tirioncode/tirion/main/install.sh | sh                  # Tirion (needs libasound2t64)
tirion auth set meta          # paste the Meta Model API key when asked (or any provider; see TIRION_PROVIDER)

# 2. Project
git clone https://github.com/HariSupikssa/FalseGreen.git && cd FalseGreen
python3 -m venv ~/fgvenv && ~/fgvenv/bin/pip install -e ./engine
(cd omega && npm ci)
docker build -f engine/docker/Dockerfile.target -t falsegreen/target-py312:local engine/docker
git clone https://github.com/python-humanize/humanize ~/targets/humanize
git -C ~/targets/humanize checkout 064703f
echo '__version__ = "0.0.0"' > ~/targets/humanize/src/humanize/_version.py
cp .env.example .env          # set LLM_API_KEY=...  (never commit .env)

# 3. Start (restarts itself if it ever dies; same command resumes after a stop)
export FG_MIN_RUNTIME_HOURS=6.25
nohup sh -c 'for i in $(seq 20); do tools/run-night.sh night-2 && break; sleep 60; done' > ~/night-2.out 2>&1 &
tail -f runs/night-2/run.log
```

Pull-the-plug test: stop only your `omega/dist/main.js night` process by PID (the loop restarts it after 60 s), or stop the loop
too and run `tools/run-night.sh night-2` again; the report records the interruption.
Results: `runs/night-2/morning-report.md`, accepted tests in `runs/night-2/patches/`.
Keep the instance running for the whole shift (at least 6 hours) and stop it afterwards.
